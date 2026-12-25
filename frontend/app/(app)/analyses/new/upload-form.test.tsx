import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

/** The first bytes of a NIfTI-1 file: its header size, and "n+1" at 344. */
const niftiBytes = new Uint8Array(400);
new DataView(niftiBytes.buffer).setInt32(0, 348, true);
niftiBytes.set([0x6e, 0x2b, 0x31, 0x00], 344);
const nifti = (name: string) => new File([niftiBytes], name);
const png = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0])], "picture.png");

const STUDY = "00000000-0000-4000-8000-0000000000c1";
const accepted = (status: string) => ({ status: 202, data: { scan_id: STUDY, status } });

function studyMode() {
  fireEvent.click(screen.getByRole("radio", { name: "3D study (T1C + T2)" }));
}

async function chooseFor(which: "T1C" | "T2", files: File[]) {
  fireEvent.change(screen.getByLabelText(`${which} files`), { target: { files } });
  await screen.findByRole("button", { name: `Choose another ${which}` });
}

/** An upload the test finishes by hand. */
function setup() {
  const uploads: {
    path: string;
    file: Blob;
    options: PostFileOptions;
    resolve: (value: unknown) => void;
    reject: (error: unknown) => void;
  }[] = [];
  const zips: { files: readonly File[]; options: ZipOptions; resolve: (zip: Blob) => void }[] = [];
  const api = fakeApi({ [`DELETE /scans/${STUDY}`]: () => ({ status: 204, data: undefined }) });
  api.client.upload = ((path: string, file: Blob, options: PostFileOptions) =>
    new Promise((resolve, reject) => uploads.push({ path, file, options, resolve, reject }))) as never;
  const zipper = (files: readonly File[], options: ZipOptions) =>
    new Promise<Blob>((resolve) => zips.push({ files, options, resolve }));
  const view = render(
    <SessionProvider client={api.client}>
      <Link href="/history">History</Link>
      <UploadForm zipper={zipper} />
    </SessionProvider>,
  );
  return { uploads, zips, view, api };
}

async function choose(files: File[]) {
  fireEvent.change(screen.getByLabelText("Scan file"), { target: { files } });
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
    const file = png;
    await choose([file]);
    expect(screen.getByText("picture.png")).toBeDefined();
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

  it("takes one PNG or JPEG: no folder, and only what 2D accepts in its texts (D192)", () => {
    setup();
    const input = screen.getByLabelText<HTMLInputElement>("Scan file");
    expect(input.multiple).toBe(false);
    expect(input.accept).toBe("image/png,image/jpeg,.png,.jpg,.jpeg");
    expect(screen.getByText("Drag one image here")).toBeDefined();
    expect(screen.getByRole("button", { name: "Choose file" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Choose folder" })).toBeNull();
    expect(screen.queryByLabelText("Scan folder")).toBeNull();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "One PNG or JPEG image, up to 20 MB.",
      "Files are encrypted on arrival.",
    ]);
  });

  it.each([
    ["a DICOM file", [slice("a.dcm")], "For 2D, upload a PNG or JPEG. DICOM scans go under 3D study."],
    ["a NIfTI file", [nifti("t1c.nii")], "For 2D, upload a PNG or JPEG. NIfTI scans go under 3D study."],
    ["several files", [slice("a"), slice("b")], "Choose one PNG or JPEG image. A series of files goes under 3D study."],
  ])("points %s to the 3D study, before sending anything", async (_, files, message) => {
    const { uploads, zips } = setup();
    fireEvent.change(screen.getByLabelText("Scan file"), { target: { files } });
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    expect(uploads).toHaveLength(0);
    expect(zips).toHaveLength(0);
  });

  it("cancel stops the upload, keeps the choice and can send again", async () => {
    const { uploads } = setup();
    await choose([png]);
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
    await choose([png]);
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
    fireEvent.change(screen.getByLabelText("Scan file"), { target: { files: [new File(["text"], "scan.dcm")] } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/not supported/);
    expect(uploads).toHaveLength(0);
  });

  it("asks before a link leaves a running upload; staying keeps it going", async () => {
    const { uploads } = setup();
    await choose([png]);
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
    await choose([png]);
    click("Upload scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    view.unmount();
    expect(uploads[0]!.options.signal?.aborted).toBe(true);
  });
});

describe("3D study upload", () => {
  it("offers files and a folder for each series, and its own size limit", () => {
    setup();
    studyMode();
    expect(screen.getAllByText("Drag files or a folder here")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Choose files" })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Choose folder" })).toHaveLength(2);
    expect(screen.getByLabelText<HTMLInputElement>("T1C files").multiple).toBe(true);
    expect(screen.getByLabelText("T1C folder")).toBeDefined();
    expect(screen.getByRole("button", { name: "Choose case folder" })).toBeDefined();
  });

  it("states what to upload, and no limitations; the T2 is required (D193)", async () => {
    setup();
    studyMode();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Upload the T1C and T2 of the same examination, preprocessed (BraTS-style NIfTI or DICOM series).",
      "You can drop one case folder: the T1C and T2 files are found by name.",
      "DICOM series: choose the files, the folder or a .zip (up to 500 MB per file).",
      "Files are encrypted on arrival, and patient details are removed before analysis.",
    ]);
    expect(screen.queryByRole("checkbox")).toBeNull();
    const upload = () => screen.getByRole("button", { name: "Upload study" }).hasAttribute("disabled");
    await chooseFor("T1C", [nifti("t1c.nii")]);
    expect(upload()).toBe(true);
    await chooseFor("T2", [nifti("t2.nii")]);
    expect(upload()).toBe(false);
  });

  it("zips the T1C series, starts the study, adds the T2 to it, then opens its page", async () => {
    const { uploads, zips } = setup();
    studyMode();
    expect(screen.getByRole("button", { name: "Upload study" }).hasAttribute("disabled")).toBe(true);
    await chooseFor("T1C", [slice("a"), slice("b")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    expect(screen.getByText("DICOM series")).toBeDefined();
    expect(screen.getByText("t2.nii")).toBeDefined();

    click("Upload study");
    await waitFor(() => expect(zips).toHaveLength(1));
    expect(screen.getByText("Step 1 of 2: preparing the T1C files on this computer")).toBeDefined();
    act(() => zips[0]!.options.onProgress(400));
    expect(bar()).toBe("50");
    const zip = new Blob(["zip"]);
    await act(async () => zips[0]!.resolve(zip));
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(uploads[0]!.path).toBe("/scans/studies");
    expect(uploads[0]!.file).toBe(zip);
    expect(closingAsks()).toBe(true);
    // Switching to a 2D upload now would stop this one.
    expect(screen.getByRole("radio", { name: "2D image" }).hasAttribute("disabled")).toBe(true);

    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    expect(uploads[1]!.path).toBe(`/scans/${STUDY}/sequences/t2`);
    expect(uploads[1]!.options.method).toBe("PUT");
    expect(screen.getByText("Step 2 of 2: uploading the T2")).toBeDefined();

    await act(async () => uploads[1]!.resolve(accepted("queued")));
    expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`);
    expect(closingAsks()).toBe(false);
  });

  const box = (name: string) => within(screen.getByRole("region", { name }));
  const t1cBox = () => box("T1C (T1 with contrast)");
  const chooseCase = (files: File[]) => fireEvent.change(screen.getByLabelText("Case folder"), { target: { files } });

  it("a case folder fills both boxes and shows which file went where, before anything is sent (D194)", async () => {
    const { uploads } = setup();
    studyMode();
    chooseCase([nifti("a-seg.nii"), nifti("a-t1c.nii"), nifti("a-t2f.nii"), nifti("a-t2w.nii")]);
    expect(await t1cBox().findByText("a-t1c.nii")).toBeDefined();
    expect(box("T2").getByText("a-t2w.nii")).toBeDefined();
    expect(uploads).toHaveLength(0);
    click("Upload study");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect((uploads[0]!.file as File).name).toBe("a-t1c.nii");
  });

  it("a case folder without a T2 says so, and leaves nothing of another case", async () => {
    setup();
    studyMode();
    await chooseFor("T2", [nifti("old-t2.nii")]);
    chooseCase([nifti("a-t1c.nii"), nifti("a-t2f.nii")]);
    expect((await box("T2").findByRole("alert")).textContent).toBe(
      "This folder has no T2 file. Choose the T2 file yourself.",
    );
    expect(t1cBox().getByText("a-t1c.nii")).toBeDefined();
    expect(screen.queryByText("old-t2.nii")).toBeNull();
    expect(screen.getByRole("button", { name: "Upload study" }).hasAttribute("disabled")).toBe(true);
    await chooseFor("T2", [nifti("mine.nii")]);
    expect(screen.getByRole("button", { name: "Upload study" }).hasAttribute("disabled")).toBe(false);
  });

  it("a folder whose names do not say it gives a list to pick from", async () => {
    setup();
    studyMode();
    fireEvent.change(screen.getByLabelText("T1C folder"), { target: { files: [nifti("one.nii"), nifti("two.nii")] } });
    expect(await screen.findByText("No file name here says T1C. Pick the T1C file.")).toBeDefined();
    fireEvent.click(within(screen.getByRole("list", { name: "Files to pick the T1C from" })).getByRole("button", { name: /two\.nii/ }));
    expect(await screen.findByRole("button", { name: "Choose another T1C" })).toBeDefined();
    expect(t1cBox().getByText("two.nii")).toBeDefined();
  });

  it("a folder dropped beside the boxes is a case folder; on a filled box, or a loose file, it is not", async () => {
    setup();
    studyMode();
    const entry = (file: File) => ({ isFile: true, fullPath: `/case/${file.name}`, file: (ok: (f: File) => void) => ok(file) });
    const transfer = (names: string[], isDirectory = true) => {
      const parts = [names.map((name) => entry(nifti(name))), []];
      const top = { isFile: !isDirectory, isDirectory, createReader: () => ({ readEntries: (ok: (e: unknown[]) => void) => ok(parts.shift() ?? []) }) };
      return { items: [{ kind: "file", webkitGetAsEntry: () => top }], files: [] };
    };
    const heading = () => screen.getByRole("heading", { name: "New analysis" });
    fireEvent.drop(heading(), { dataTransfer: transfer(["x_t1c.nii"], false) });
    expect(screen.queryByText("x_t1c.nii")).toBeNull();
    fireEvent.drop(heading(), { dataTransfer: transfer(["a_t1c.nii", "a_t2.nii"]) });
    expect(await screen.findByText("a_t1c.nii")).toBeDefined();
    expect(screen.getByText("a_t2.nii")).toBeDefined();
    fireEvent.drop(screen.getByText("a_t1c.nii"), { dataTransfer: transfer(["b_t1c.nii"]) });
    await act(async () => {});
    expect(screen.getByText("a_t1c.nii")).toBeDefined();
    expect(screen.getByText("a_t2.nii")).toBeDefined();
  });

  it("refuses an image or a single slice for either file", async () => {
    const { uploads } = setup();
    studyMode();
    for (const [which, file] of [
      ["T1C", png],
      ["T2", slice("one.dcm")],
    ] as const) {
      fireEvent.change(screen.getByLabelText(`${which} files`), { target: { files: [file] } });
      expect((await screen.findByRole("alert")).textContent).toMatch(/A 3D study takes a DICOM series/);
      cleanupAlerts();
    }
    expect(uploads).toHaveLength(0);
  });

  it("after a failed T2, sending again sends only the T2 into the waiting study", async () => {
    const { uploads } = setup();
    studyMode();
    await chooseFor("T1C", [nifti("t1c.nii")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    click("Upload study");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    await act(async () => uploads[1]!.reject(new ApiError(0, "The connection was lost.")));
    expect(screen.getByRole("alert").textContent).toBe("The connection was lost.");
    expect(screen.getByText(/The T1C has arrived/)).toBeDefined();

    click("Upload T2 again");
    await waitFor(() => expect(uploads).toHaveLength(3));
    expect(uploads[2]!.path).toBe(`/scans/${STUDY}/sequences/t2`);
  });

  it("starts anew with the T1C when the waiting study is gone", async () => {
    const { uploads } = setup();
    studyMode();
    await chooseFor("T1C", [nifti("t1c.nii")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    click("Upload study");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    const gone = "This 3D study is not waiting for files any more. Start a new 3D study.";
    await act(async () => uploads[1]!.reject(new ApiError(409, gone)));
    expect(screen.getByRole("alert").textContent).toBe(gone);
    click("Upload study");
    await waitFor(() => expect(uploads).toHaveLength(3));
    expect(uploads[2]!.path).toBe("/scans/studies");
  });

  it("choosing another T1C deletes the study that waits with the old one", async () => {
    const { uploads, api } = setup();
    studyMode();
    await chooseFor("T1C", [nifti("t1c.nii")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    click("Upload study");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    await act(async () => uploads[1]!.reject(new ApiError(0, "The connection was lost.")));

    click("Choose another T1C");
    await waitFor(() => expect(api.sent(`DELETE /scans/${STUDY}`)).toHaveLength(1));
    expect(screen.queryByText(/The T1C has arrived/)).toBeNull();
  });
});

/** Alerts stay until the next choice replaces them; this test checks one at a time. */
function cleanupAlerts() {
  for (const alert of screen.queryAllByRole("alert")) alert.remove();
}
