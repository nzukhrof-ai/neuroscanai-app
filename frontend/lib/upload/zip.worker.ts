// The background thread that zips a series, so the page stays responsive. Started by
// zip-in-background.ts. It loads from this site's own address, which the CSP already allows
// (worker-src 'self', D76). It gets the files and sends back numbers and the finished zip.

import { zipSeries } from "./zip-series";

export type ZipReply =
  | { type: "progress"; bytesDone: number }
  | { type: "done"; zip: Blob }
  | { type: "failed" };

const reply = (message: ZipReply) => self.postMessage(message);

self.onmessage = (event: MessageEvent<File[]>) => {
  zipSeries(event.data, (bytesDone) => reply({ type: "progress", bytesDone })).then(
    (zip) => reply({ type: "done", zip }),
    () => reply({ type: "failed" }), // a file was moved, changed or is on a removed disc
  );
};
