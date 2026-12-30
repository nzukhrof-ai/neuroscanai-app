"use client";

import { useEffect, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { scansApi } from "@/lib/api/scans";
import { imageProblem } from "@/lib/results/use-scan-image";

type State = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; url: string };

/** A 2D image as it was given to the models, after it was brought into the form they were trained on (D258). */
export function SeenImage({ client, id, note }: { client: ApiClient; id: string; note: string }) {
  const [state, setState] = useState<State>({ state: "loading" });

  useEffect(() => {
    const leaving = new AbortController();
    let url: string | null = null;
    scansApi(client)
      .canonicalImage(id, leaving.signal)
      .then(
        (file) => {
          if (leaving.signal.aborted) return;
          url = URL.createObjectURL(new Blob([file], { type: "image/png" }));
          setState({ state: "ready", url });
        },
        (error: unknown) => {
          if (!leaving.signal.aborted) setState({ state: "failed", message: imageProblem(error) });
        },
      );
    return () => {
      leaving.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [client, id]);

  return (
    <figure className="grid max-w-75 gap-2.5">
      <figcaption className="grid gap-1.5">
        <h3 className="text-13 font-medium text-text">Image as the models saw it</h3>
        <p className="text-13 text-muted">{note}</p>
      </figcaption>
      {state.state === "loading" ? (
        <p role="status" className="text-13 text-muted">
          Loading the image
        </p>
      ) : null}
      {state.state === "failed" ? (
        <p className="text-13 text-error">The image could not be shown. {state.message}</p>
      ) : null}
      {state.state === "ready" ? (
        <div className="overflow-hidden rounded-xl bg-viewer">
          {/* A decrypted file held in memory: next/image has nothing to optimise here. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={state.url} alt="The uploaded scan as the models saw it" className="block w-full" />
        </div>
      ) : null}
    </figure>
  );
}
