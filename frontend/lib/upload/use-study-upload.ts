"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

import { checkForStudy, inspectFiles, type Selection } from "./selection";
import { problemText, type Zipper } from "./use-upload";
import { zipInBackground } from "./zip-in-background";

// A 3D study from choice to answer (D177): the T1C and the T2 of one examination, each chosen on
// its own, then sent one after the other. The T1C starts the study on the server, the T2 completes
// it. If the T2 fails after the T1C has arrived, the study waits on the server, and sending again
// sends only the T2. When the user says there is no T2, the study is started with the T1C alone (D181).
// Everything after a choice runs under one AbortController, as in use-upload.

export type Sequence = "t1c" | "t2";

export interface Slot {
  selection: Selection | null;
  checking: boolean;
  problem: string | null;
}

export type StudyRun =
  | { step: "idle"; problem: string | null; cancelled: boolean }
  | { step: "preparing" | "sending"; which: Sequence; done: number; total: number }
  /** Every byte of this file is sent; waiting for the server's answer. */
  | { step: "finishing"; which: Sequence }
  | { step: "done"; scanId: string };

const EMPTY: Slot = { selection: null, checking: false, problem: null };

/** The server no longer has the waiting study (deleted, timed out, or already complete). */
function studyGone(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 409);
}

export function useStudyUpload(client: ApiClient, zipper: Zipper = zipInBackground) {
  const scans = useMemo(() => scansApi(client), [client]);
  const [slots, setSlots] = useState<Record<Sequence, Slot>>({ t1c: EMPTY, t2: EMPTY });
  const [run, setRun] = useState<StudyRun>({ step: "idle", problem: null, cancelled: false });
  /** The study on the server whose T1C has arrived; only its T2 is still to send. */
  const [waitingId, setWaitingId] = useState<string | null>(null);
  /** The user has said that this examination has no T2. */
  const [noT2, setNoT2] = useState(false);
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

  const choose = useCallback(
    async (which: Sequence, files: readonly File[] | Promise<readonly File[]>) => {
      const signal = restart();
      setRun({ step: "idle", problem: null, cancelled: false });
      if (which === "t1c") abandon();
      setSlots((current) => ({ ...current, [which]: { selection: null, checking: true, problem: null } }));
      let next: Slot;
      try {
        next = { selection: checkForStudy(await inspectFiles(await files, signal)), checking: false, problem: null };
      } catch (error) {
        next = { selection: null, checking: false, problem: problemText(error) };
      }
      if (!signal.aborted) setSlots((current) => ({ ...current, [which]: next }));
    },
    [abandon, restart],
  );

  const send = useCallback(async () => {
    const t1c = slots.t1c.selection;
    const t2 = slots.t2.selection;
    if (!t1c || (!t2 && !noT2)) return;
    const signal = restart();
    const show = (next: StudyRun) => {
      if (!signal.aborted) setRun(next);
    };

    async function body(which: Sequence, selection: Selection): Promise<Blob> {
      if (selection.kind !== "series") return selection.file;
      const total = selection.bytes;
      show({ step: "preparing", which, done: 0, total });
      return zipper(selection.files, {
        signal,
        onProgress: (done) => show({ step: "preparing", which, done, total }),
      });
    }

    function progress(which: Sequence) {
      return {
        signal,
        onProgress: (done: number, total: number) => show({ step: "sending", which, done, total }),
        onSent: () => show({ step: "finishing", which }),
      };
    }

    let scanId = waitingId;
    try {
      if (scanId === null) {
        const first = await body("t1c", t1c);
        signal.throwIfAborted();
        show({ step: "sending", which: "t1c", done: 0, total: first.size });
        scanId = (await scans.startStudy(first, progress("t1c"))).scan_id;
        if (!signal.aborted) setWaitingId(scanId);
      }
      if (noT2 || !t2) {
        signal.throwIfAborted();
        show({ step: "finishing", which: "t1c" });
        await scans.startWithoutT2(scanId);
        show({ step: "done", scanId });
        return;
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
  }, [noT2, restart, scans, slots, waitingId, zipper]);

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

  /** Keeps a T2 that was chosen: unticking brings it back. */
  const declareNoT2 = useCallback(
    (none: boolean) => {
      restart();
      setNoT2(none);
      setRun({ step: "idle", problem: null, cancelled: false });
    },
    [restart],
  );

  return { slots, run, waitingId, noT2, declareNoT2, choose, send, cancel, clear };
}
