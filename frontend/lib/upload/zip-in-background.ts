import { SelectionError } from "./selection";
import type { ZipReply } from "./zip.worker";

export const FILES_UNREADABLE =
  "The files could not be read. Check that they are still in place, then choose them again.";

export interface ZipOptions {
  onProgress: (bytesDone: number) => void;
  /** Cancelling stops the thread at once. */
  signal: AbortSignal;
}

/** Zips a series in a background thread. Rejects with the signal's reason when cancelled. */
export function zipInBackground(files: readonly File[], { onProgress, signal }: ZipOptions): Promise<Blob> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const worker = new Worker(new URL("./zip.worker.ts", import.meta.url), { type: "module" });
    const finish = (settle: () => void) => {
      worker.terminate();
      signal.removeEventListener("abort", cancel);
      settle();
    };
    const cancel = () => finish(() => reject(signal.reason));
    signal.addEventListener("abort", cancel);

    worker.onmessage = (event: MessageEvent<ZipReply>) => {
      const message = event.data;
      if (message.type === "progress") onProgress(message.bytesDone);
      else if (message.type === "done") finish(() => resolve(message.zip));
      else finish(() => reject(new SelectionError(FILES_UNREADABLE)));
    };
    worker.onerror = () => finish(() => reject(new SelectionError(FILES_UNREADABLE)));
    worker.postMessage(files);
  });
}

/** Tests replace the background thread, which jsdom does not have. */
export type Zipper = typeof zipInBackground;
