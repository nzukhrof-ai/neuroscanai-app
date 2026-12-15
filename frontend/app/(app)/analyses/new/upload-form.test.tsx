import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import Link from "next/link";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PostFileOptions } from "@/lib/api/post-file";
import { ApiError } from "@/lib/api/errors";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi } from "@/lib/testing/fake-client";
import type { ZipOptions } from "@/lib/upload/zip-in-background";

import { UploadForm } from "./upload-form";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push }),
  usePathname: () => "/analyses/new",
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

const bytes = new Uint8Array(400);
bytes.set([0x44, 0x49, 0x43, 0x4d], 128);
const slice = (name: string) => new File([bytes], name);

/** An upload the test finishes by hand. */
function setup() {
  const uploads: {
    file: Blob;
    options: PostFileOptions;
    resolve: (value: unknown) => void;
    reject: (error: unknown) => void;
  }[] = [];
  const zips: { files: readonly File[]; options: ZipOptions; resolve: (zip: Blob) => void }[] = [];
  const api = fakeApi({});
  api.client.upload = ((_path: string, file: Blob, options: PostFileOptions) =>
    new Promise((resolve, reject) => uploads.push({ file, options, resolve, reject }))) as never;
  const zipper = (files: readonly File[], options: ZipOptions) =>
    new Promise<Blob>((resolve) => zips.push({ files, options, resolve }));
  const view = render(
    <SessionProvider client={api.client}>
      <Link href="/history">History</Link>
      <UploadForm zipper={zipper} />
    </SessionProvider>,
  );
  return { uploads, zips, view };
}

async function choose(files: File[]) {
  fireEvent.change(screen.getByLabelText("Scan files"), { target: { files } });
  await screen.findByRole("button", { name: "Upload scan" });
}
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const bar = () => screen.getByRole("progressbar").getAttribute("aria-valuenow");

/** Whether the browser would ask before closing the tab. */
function closingAsks(): boolean {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

afterEach(() => {
  cleanup();
  push.mockReset();
});

describe("upload page", () => {
  it("sends one file as it is, with progress, then opens its page", async () => {
    const { uploads, zips } = setup();
    const file = slice("scan.dcm");
    await choose([file]);
    expect(screen.getByText("scan.dcm")).toBeDefined();
    expect(closingAsks()).toBe(false);

    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(zips).toHaveLength(0);
    expect(uploads[0]!.file).toBe(file);
    act(() => uploads[0]!.options.onProgress?.(100, 400));
    expect(bar()).toBe("25");
    expect(closingAsks()).toBe(true);

    act(() => uploads[0]!.options.onSent?.());
    expect(screen.getByText(/Waiting for the server/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Cancel upload" })).toBeNull();

    await act(async () => uploads[0]!.resolve({ status: 202, data: { scan_id: "s1", status: "queued" } }));
    expect(push).toHaveBeenCalledExactlyOnceWith("/analyses/s1");
    expect(closingAsks()).toBe(false);
  });

  it("zips a series first and sends the zip", async () => {
    const { uploads, zips } = setup();
    await choose([slice("a"), slice("b")]);
    expect(screen.getByText("DICOM series")).toBeDefined();
    click("Upload scan");
    await waitFor(() => expect(zips).toHaveLength(1));
    act(() => zips[0]!.options.onProgress(400));
    expect(bar()).toBe("50");
    const zip = new Blob(["zip"]);
    await act(async () => zips[0]!.resolve(zip));
    expect(uploads[0]!.file).toBe(zip);
  });

  it("cancel stops the upload, keeps the choice and can send again", async () => {
    const { uploads } = setup();
    await choose([slice("scan.dcm")]);
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    click("Cancel upload");
    expect(uploads[0]!.options.signal?.aborted).toBe(true);
    expect(screen.getByText("Upload cancelled.")).toBeDefined();
    // A late answer from the cancelled upload changes nothing.
    await act(async () => uploads[0]!.resolve({ status: 202, data: { scan_id: "s1", status: "queued" } }));
    expect(push).not.toHaveBeenCalled();
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(2));
  });

  it("shows the API's refusal and keeps the choice", async () => {
    const { uploads } = setup();
    await choose([slice("scan.dcm")]);
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.reject(new ApiError(429, "Too many uploads.", { retryAfter: 120 })));
    expect(screen.getByRole("alert").textContent).toBe("Too many uploads. Try again in 2 minutes.");
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(2));
    const down = "The service is temporarily unavailable. Try again in a minute."; // says the wait itself
    await act(async () => uploads[1]!.reject(new ApiError(503, down, { retryAfter: 60 })));
    expect(screen.getByRole("alert").textContent).toBe(down);
    expect(screen.getByRole("button", { name: "Upload scan" })).toBeDefined();
  });

  it("refuses a wrong file before sending anything", async () => {
    const { uploads } = setup();
    fireEvent.change(screen.getByLabelText("Scan files"), { target: { files: [new File(["text"], "scan.dcm")] } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/not supported/);
    expect(uploads).toHaveLength(0);
  });

  it("asks before a link leaves a running upload; staying keeps it going", async () => {
    const { uploads } = setup();
    await choose([slice("scan.dcm")]);
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    fireEvent.click(screen.getByRole("link", { name: "History" }));
    expect(screen.getByRole("dialog", { name: "Leave and stop the upload?" })).toBeDefined();
    click("Stay on this page");
    expect(push).not.toHaveBeenCalled();
    expect(uploads[0]!.options.signal?.aborted).toBe(false);

    fireEvent.click(screen.getByText("History"));
    click("Leave");
    expect(push).toHaveBeenCalledWith("/history");
  });

  it("stops the upload when the page goes away", async () => {
    const { uploads, view } = setup();
    await choose([slice("scan.dcm")]);
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    view.unmount();
    expect(uploads[0]!.options.signal?.aborted).toBe(true);
  });
});
