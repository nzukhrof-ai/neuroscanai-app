// Sends one file as the request body, with upload progress. fetch cannot report progress, so
// this uses XMLHttpRequest; the answer comes back as a Response, like fetch's.

import { ApiError, NETWORK_ERROR } from "./errors";

export interface PostFileOptions {
  onProgress?: (sent: number, total: number) => void;
  /** Every byte has left; only the server's answer is still missing. */
  onSent?: () => void;
  signal?: AbortSignal;
  /** PUT adds a file to an existing 3D study (D177). Default: POST. */
  method?: "POST" | "PUT";
}

export function postFile(
  xhr: XMLHttpRequest,
  path: string,
  headers: Readonly<Record<string, string>>,
  file: Blob,
  { onProgress, onSent, signal, method = "POST" }: PostFileOptions = {},
): Promise<Response> {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const cancel = () => xhr.abort();
    const finish = (settle: () => void) => {
      signal?.removeEventListener("abort", cancel);
      settle();
    };
    signal?.addEventListener("abort", cancel);

    xhr.open(method, path);
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    xhr.upload.onprogress = (event) => onProgress?.(event.loaded, file.size);
    xhr.upload.onload = () => onSent?.();
    xhr.onload = () => {
      const answer = new Headers();
      for (const name of ["Content-Type", "Retry-After"]) {
        const value = xhr.getResponseHeader(name);
        if (value !== null) answer.set(name, value);
      }
      const body = xhr.status === 204 ? null : xhr.responseText;
      finish(() => resolve(new Response(body, { status: xhr.status, headers: answer })));
    };
    xhr.onerror = () => finish(() => reject(new ApiError(0, NETWORK_ERROR)));
    xhr.onabort = () =>
      finish(() => reject(signal?.reason ?? new DOMException("Upload cancelled.", "AbortError")));
    xhr.send(file);
  });
}
