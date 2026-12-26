"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

import type { Sequence } from "./case-files";
import { inspectExamination, inspectFiles, inspectOne, type Found, type Selection } from "./selection";
import { problemText } from "./use-upload";
import { zipInBackground, type Zipper } from "./zip-in-background";

// A 3D study from choice to answer (D177): the T1C and the T2 of one examination, each chosen on
// its own or both found in one case folder (D194), then sent one after the other. The T1C starts the study on the server, the T2 completes
// it. If the T2 fails after the T1C has arrived, the study waits on the server, and sending again
// sends only the T2. Both are required here (D193).
// A whole examination (D227) is one upload; its T1C and T2 are chosen on the page of the scan.
// Everything after a choice runs under one AbortController, as in use-upload.

export type { Sequence };

export interface Slot extends Found {
  checking: boolean;
}

/** The file being sent: one of the two, or both in a whole examination. */
export type Part = Sequence | "whole";

export type StudyRun =
  | { step: "idle"; problem: string | null; cancelled: boolean }
  | { step: "preparing" | "sending"; which: Part; done: number; total: number }
  /** Every byte of this file is sent; waiting for the server's answer. */
  | { step: "finishing"; which: Part }
  | { step: "done"; scanId: string };

const EMPTY: Slot = { selection: null, choice: null, problem: null, checking: false };
const CHECKING: Slot = { ...EMPTY, checking: true };

/** The server no longer has the waiting study (deleted, timed out, or already complete). */
function studyGone(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 409);
}

export function useStudyUpload(client: ApiClient, zipper: Zipper = zipInBackground) {
  const scans = useMemo(() => scansApi(client), [client]);
  const [slots, setSlots] = useState<Record<Sequence, Slot>>({ t1c: EMPTY, t2: EMPTY });
  /** Set instead of the two slots. */
  const [whole, setWhole] = useState<Selection | null>(null);
  const [run, setRun] = useState<StudyRun>({ step: "idle", problem: null, cancelled: false });
  /** The study on the server whose T1C has arrived; only its T2 is still to send. */
  const [waitingId, setWaitingId] = useState<string | null>(null);
  const running = useRef<AbortController | null>(null);

  const restart = useCallback(() => {
    running.current?.abort();
    running.current = new AbortController();
    return running.current.signal;
  }, []);

  useEffect(() => () => running.current?.abort(), []); // leaving the page stops the upload

  /** Another T1C is another study. A study left waiting would hold one of the user's two upload
   * slots until it times out, so it is deleted (it has only the old T1C; nothing is lost). */
  const abandon = useCallback(() => {
    if (waitingId === null) return;
    setWaitingId(null);
    scans.remove(waitingId).catch(() => undefined); // if this fails, the server deletes it later
  }, [scans, waitingId]);

  /** Fills one box with what `inspect` finds. */
  const fill = useCallback(
    async (which: Sequence, inspect: (signal: AbortSignal) => Promise<Found>) => {
      const signal = restart();
      setRun({ step: "idle", problem: null, cancelled: false });
      if (which === "t1c") abandon();
      // A check that was still running was stopped just now; its box is empty again.
      setSlots(({ t1c, t2 }) => ({
        t1c: t1c.checking ? EMPTY : t1c,
        t2: t2.checking ? EMPTY : t2,
        [which]: CHECKING,
      }));
      let next: Slot;
      try {
        next = { ...(await inspect(signal)), checking: false };
      } catch (error) {
        next = { ...EMPTY, problem: problemText(error) };
      }
      if (!signal.aborted) setSlots((current) => ({ ...current, [which]: next }));
    },
    [abandon, restart],
  );

  const choose = useCallback(
    (which: Sequence, files: readonly File[] | Promise<readonly File[]>) =>
      fill(which, async (signal) => inspectFiles(which, await files, signal)),
    [fill],
  );

  /** One file from the list of a folder's files. */
  const pick = useCallback(
    (which: Sequence, file: File) =>
      fill(which, async (signal) => ({ ...EMPTY, selection: await inspectOne(file, signal) })),
    [fill],
  );

  /** A case folder is one examination, so it replaces both boxes: nothing of another case stays. */
  const chooseCase = useCallback(
    async (files: readonly File[] | Promise<readonly File[]>) => {
      const signal = restart();
      setRun({ step: "idle", problem: null, cancelled: false });
      abandon();
      setWhole(null);
      setSlots({ t1c: CHECKING, t2: CHECKING });
      try {
        const found = await inspectExamination(await files, signal);
        if (signal.aborted) return;
        if ("whole" in found) {
          setSlots({ t1c: EMPTY, t2: EMPTY });
          setWhole(found.whole);
          return;
        }
        setSlots({ t1c: { ...found.t1c, checking: false }, t2: { ...found.t2, checking: false } });
      } catch (error) {
        if (signal.aborted) return;
        setSlots({ t1c: EMPTY, t2: EMPTY });
        setRun({ step: "idle", problem: problemText(error), cancelled: false });
      }
    },
    [abandon, restart],
  );

  const send = useCallback(async () => {
    const t1c = slots.t1c.selection;
    const t2 = slots.t2.selection;
    if (!whole && (!t1c || !t2)) return;
    const signal = restart();
    const show = (next: StudyRun) => {
      if (!signal.aborted) setRun(next);
    };

    async function body(which: Part, selection: Selection): Promise<Blob> {
      if (selection.kind !== "series") return selection.file;
      const total = selection.bytes;
      show({ step: "preparing", which, done: 0, total });
      return zipper(selection.files, {
        signal,
        onProgress: (done) => show({ step: "preparing", which, done, total }),
      });
    }

    function progress(which: Part) {
      return {
        signal,
        onProgress: (done: number, total: number) => show({ step: "sending", which, done, total }),
        onSent: () => show({ step: "finishing", which }),
      };
    }

    let scanId = waitingId;
    try {
      if (whole) {
        const file = await body("whole", whole);
        signal.throwIfAborted();
        show({ step: "sending", which: "whole", done: 0, total: file.size });
        const { scan_id } = await scans.startExamination(file, progress("whole"));
        show({ step: "done", scanId: scan_id });
        return;
      }
      if (!t1c || !t2) return;
      if (scanId === null) {
        const first = await body("t1c", t1c);
        signal.throwIfAborted();
        show({ step: "sending", which: "t1c", done: 0, total: first.size });
        scanId = (await scans.startStudy(first, progress("t1c"))).scan_id;
        if (!signal.aborted) setWaitingId(scanId);
      }
      const second = await body("t2", t2);
      signal.throwIfAborted();
      show({ step: "sending", which: "t2", done: 0, total: second.size });
      await scans.addT2(scanId, second, progress("t2"));
      show({ step: "done", scanId });
    } catch (error) {
      if (signal.aborted) return;
      if (scanId !== null && studyGone(error)) setWaitingId(null); // sending again starts anew
      setRun({ step: "idle", problem: problemText(error), cancelled: false });
    }
  }, [restart, scans, slots, waitingId, whole, zipper]);

  /** Stops the upload and keeps both choices. A study whose T1C has arrived keeps waiting. */
  const cancel = useCallback(() => {
    restart();
    setRun({ step: "idle", problem: null, cancelled: true });
  }, [restart]);

  const clear = useCallback(
    (which: Sequence) => {
      restart();
      if (which === "t1c") abandon();
      setSlots((current) => ({ ...current, [which]: EMPTY }));
      setRun({ step: "idle", problem: null, cancelled: false });
    },
    [abandon, restart],
  );

  const clearWhole = useCallback(() => {
    restart();
    setWhole(null);
    setRun({ step: "idle", problem: null, cancelled: false });
  }, [restart]);

  return { slots, whole, run, waitingId, choose, pick, chooseCase, send, cancel, clear, clearWhole };
}
