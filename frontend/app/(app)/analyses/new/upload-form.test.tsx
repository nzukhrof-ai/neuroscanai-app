import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import Link from "next/link";
import { afterEach, describe, expect, it, vi } from "vitest";

import { dicomSlice, TEST_PATIENT } from "@/e2e/support/synthetic-dicom";
import type { PostFileOptions } from "@/lib/api/post-file";
import { ApiError } from "@/lib/api/errors";
import { isReportWanted } from "@/lib/results/auto-report";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, type Handler } from "@/lib/testing/fake-client";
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
  await screen.findByRole("button", { name: `Change file: ${which}` });
}

/** An upload the test finishes by hand. */
function setup(handlers: Record<string, Handler> = {}) {
  const uploads: {
    path: string;
    file: Blob;
    options: PostFileOptions;
    resolve: (value: unknown) => void;
    reject: (error: unknown) => void;
  }[] = [];
  const zips: { files: readonly File[]; options: ZipOptions; resolve: (zip: Blob) => void }[] = [];
  const api = fakeApi({ [`DELETE /scans/${STUDY}`]: () => ({ status: 204, data: undefined }), ...handlers });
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
  await screen.findByRole("button", { name: "Change file" });
}
/** The rules beside the drop zone; the step bar is a list too. */
const whatToUpload = () => within(screen.getByRole("list", { name: "What to upload" })).getAllByRole("listitem");
const NOTHING_YET = "Nothing is uploaded until you press “Analyse scan”.";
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

    click("Analyse scan");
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
    expect(whatToUpload().map((item) => item.textContent)).toEqual([
      "One PNG or JPEG image, up to 20 MB.",
      "Files are encrypted on arrival.",
      NOTHING_YET,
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
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    click("Cancel upload");
    expect(uploads[0]!.options.signal?.aborted).toBe(true);
    expect(screen.getByText("Upload cancelled.")).toBeDefined();
    // A late answer from the cancelled upload changes nothing.
    await act(async () => uploads[0]!.resolve({ status: 202, data: { scan_id: "s1", status: "queued" } }));
    expect(push).not.toHaveBeenCalled();
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(2));
  });

  it("shows the API's refusal and keeps the choice", async () => {
    const { uploads } = setup();
    await choose([png]);
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.reject(new ApiError(429, "Too many uploads.", { retryAfter: 120 })));
    expect(screen.getByRole("alert").textContent).toBe("Too many uploads. Try again in 2 minutes.");
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(2));
    const down = "The service is temporarily unavailable. Try again in a minute."; // says the wait itself
    await act(async () => uploads[1]!.reject(new ApiError(503, down, { retryAfter: 60 })));
    expect(screen.getByRole("alert").textContent).toBe(down);
    expect(screen.getByRole("button", { name: "Analyse scan" })).toBeDefined();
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
    click("Analyse scan");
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
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    view.unmount();
    expect(uploads[0]!.options.signal?.aborted).toBe(true);
  });
});

describe("the steps and the pinned bar (D228)", () => {
  const step = () => within(screen.getByRole("list", { name: "Steps of a new analysis" })).getAllByRole("listitem").find((item) => item.getAttribute("aria-current") === "step")?.textContent;
  const analyse = () => screen.getByRole<HTMLButtonElement>("button", { name: "Analyse scan" });

  it("nothing is sent before Analyse scan; the bar shows the file, and Change file starts over", async () => {
    const { uploads, zips, api } = setup();
    expect(step()).toContain("Upload");
    expect(analyse().disabled).toBe(true);
    expect(screen.getByTestId("chosen").textContent).toBe("No file chosen yet");
    const changing = () => screen.queryAllByRole("button", { name: /^Change file/ });
    expect(changing()).toHaveLength(0); // there is nothing to change yet (D236)

    await choose([png]);
    expect(changing()).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Patient name"), { target: { value: "Test Patient" } });
    expect(step()).toContain("Patient details");
    expect(screen.getByTestId("chosen").textContent).toContain("picture.png");
    expect(analyse().disabled).toBe(false);
    expect([uploads, zips]).toEqual([[], []]);
    expect(api.calls.every(({ call }) => call === "GET /auth/me")).toBe(true);

    click("Change file");
    expect(changing()).toHaveLength(0);
    expect(analyse().disabled).toBe(true);
    expect(screen.getByTestId("chosen").textContent).toBe("No file chosen yet");
    await choose([png]);
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(step()).toContain("Analyse");
  });

  it("asks for the report of this scan to follow by itself (D229)", async () => {
    sessionStorage.clear();
    const { uploads } = setup();
    await choose([png]);
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(isReportWanted(STUDY)).toBe(false);
    await act(async () => uploads[0]!.resolve(accepted("queued")));
    expect(isReportWanted(STUDY)).toBe(true);
    expect(isReportWanted("another")).toBe(false);
  });

  it("a wrong patient field gets the focus, because the button may be far from it", async () => {
    setup();
    await choose([png]);
    fireEvent.change(screen.getByLabelText("Age in years"), { target: { value: "200" } });
    click("Analyse scan");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Age in years")));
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
    expect(whatToUpload().map((item) => item.textContent)).toEqual([
      "Upload the T1C and T2 of the same examination, preprocessed (BraTS-style NIfTI or DICOM series).",
      "You can drop one case folder: the T1C and T2 files are found by name.",
      "Several DICOM series in one folder or .zip: after the upload you pick the T1C and the T2 from a list. The others are deleted.",
      "DICOM series: choose the files, the folder or a .zip (up to 500 MB per file).",
      "Files are encrypted on arrival, and patient details are removed from them before analysis.",
      NOTHING_YET,
    ]);
    expect(screen.queryByRole("checkbox")).toBeNull();
    const upload = () => screen.getByRole("button", { name: "Analyse scan" }).hasAttribute("disabled");
    await chooseFor("T1C", [nifti("t1c.nii")]);
    expect(upload()).toBe(true);
    await chooseFor("T2", [nifti("t2.nii")]);
    expect(upload()).toBe(false);
  });

  it("zips the T1C series, starts the study, adds the T2 to it, then opens its page", async () => {
    const { uploads, zips } = setup();
    studyMode();
    expect(screen.getByRole("button", { name: "Analyse scan" }).hasAttribute("disabled")).toBe(true);
    await chooseFor("T1C", [slice("a"), slice("b")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    expect(screen.getByText("DICOM series")).toBeDefined();
    expect(screen.getByText("t2.nii")).toBeDefined();

    click("Analyse scan");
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
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect((uploads[0]!.file as File).name).toBe("a-t1c.nii");
  });

  it("a whole examination is sent as one zip; its series are chosen later (D227)", async () => {
    const { uploads, zips } = setup();
    studyMode();
    chooseCase([slice("SE1/a"), slice("SE1/b"), slice("SE2/a"), slice("SE2/b")]);
    const whole = await screen.findByRole("region", { name: "Whole examination" });
    expect(within(whole).getByText(/^4 files, /)).toBeDefined();
    expect(screen.queryByRole("region", { name: "T2" })).toBeNull();
    click("Analyse scan");
    await waitFor(() => expect(zips).toHaveLength(1));
    expect(screen.getByText("Preparing the files on this computer")).toBeDefined();
    const zip = new Blob(["zip"]);
    await act(async () => zips[0]!.resolve(zip));
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect([uploads[0]!.path, uploads[0]!.file]).toEqual(["/scans/studies/examination", zip]);
    expect(screen.getByText("Uploading the examination")).toBeDefined();
    await act(async () => uploads[0]!.resolve(accepted("queued")));
    expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`);
    expect(uploads).toHaveLength(1);
  });

  it("choosing something else brings the two boxes back", async () => {
    setup();
    studyMode();
    chooseCase([slice("SE1/a"), slice("SE1/b")]);
    await screen.findByRole("region", { name: "Whole examination" });
    click("Change file");
    expect(screen.queryByRole("region", { name: "Whole examination" })).toBeNull();
    expect(box("T2").getByRole("button", { name: "Choose files" })).toBeDefined();
    expect(screen.getByRole("button", { name: "Analyse scan" }).hasAttribute("disabled")).toBe(true);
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
    expect(screen.getByRole("button", { name: "Analyse scan" }).hasAttribute("disabled")).toBe(true);
    await chooseFor("T2", [nifti("mine.nii")]);
    expect(screen.getByRole("button", { name: "Analyse scan" }).hasAttribute("disabled")).toBe(false);
  });

  it("a folder whose names do not say it gives a list to pick from", async () => {
    setup();
    studyMode();
    fireEvent.change(screen.getByLabelText("T1C folder"), { target: { files: [nifti("one.nii"), nifti("two.nii")] } });
    expect(await screen.findByText("No file name here says T1C. Pick the T1C file.")).toBeDefined();
    fireEvent.click(within(screen.getByRole("list", { name: "Files to pick the T1C from" })).getByRole("button", { name: /two\.nii/ }));
    expect(await screen.findByRole("button", { name: "Change file: T1C" })).toBeDefined();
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
    click("Analyse scan");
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
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    const gone = "This 3D study is not waiting for files any more. Start a new 3D study.";
    await act(async () => uploads[1]!.reject(new ApiError(409, gone)));
    expect(screen.getByRole("alert").textContent).toBe(gone);
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(3));
    expect(uploads[2]!.path).toBe("/scans/studies");
  });

  it("choosing another T1C deletes the study that waits with the old one", async () => {
    const { uploads, api } = setup();
    studyMode();
    await chooseFor("T1C", [nifti("t1c.nii")]);
    await chooseFor("T2", [nifti("t2.nii")]);
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("awaiting_files")));
    await waitFor(() => expect(uploads).toHaveLength(2));
    await act(async () => uploads[1]!.reject(new ApiError(0, "The connection was lost.")));

    click("Change file: T1C");
    await waitFor(() => expect(api.sent(`DELETE /scans/${STUDY}`)).toHaveLength(1));
    expect(screen.queryByText(/The T1C has arrived/)).toBeNull();
  });
});

describe("patient details (D207)", () => {
  const SAVE = `PUT /scans/${STUDY}/patient-details`;
  const box = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
  const type = (label: string, value: string) => fireEvent.change(box(label), { target: { value } });
  const ofPatient = (patient = TEST_PATIENT) => [1, 2].map((n) => new File([new Uint8Array(dicomSlice(n, 16, "T1C", patient))], `im${n}`));
  const finishUpload = async (uploads: ReturnType<typeof setup>["uploads"]) => {
    await waitFor(() => expect(uploads).toHaveLength(1));
    await act(async () => uploads[0]!.resolve(accepted("queued")));
  };

  it("starts empty, and an empty form sends nothing", async () => {
    const { uploads, api } = setup();
    for (const label of ["Patient name", "Patient ID", "Age in years", "Sex", "Referring doctor", "Exam date", "Clinical indication"]) {
      expect(box(label).value).toBe("");
      expect(box(label).required).toBe(false);
    }
    await choose([png]);
    click("Analyse scan");
    await finishUpload(uploads);
    expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`);
    expect(api.calls.some(({ call }) => call.includes("patient-details"))).toBe(false);
  });

  it("are sent on their own after the scan was accepted, then its page opens", async () => {
    let answer: (value: unknown) => void = () => undefined;
    const { uploads, api } = setup({ [SAVE]: () => ({}) });
    const request = api.client.request.bind(api.client);
    api.client.request = (async (method: never, path: string, options: never) => {
      const reply = await request(method, path, options);
      if (path.endsWith("patient-details")) await new Promise((resolve) => (answer = resolve));
      return reply;
    }) as never;
    await choose([png]);
    type("Patient name", " Test  Patient 001 ");
    type("Age in years", "45");
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
    expect(uploads[0]!.file).toBe(png); // nothing beside the file itself
    expect(api.sent(SAVE)).toHaveLength(0);
    await finishUpload(uploads);
    expect(api.sent(SAVE)[0]!.body).toEqual({
      name: "Test Patient 001",
      patient_id: null,
      age: 45,
      sex: null,
      referring_doctor: null,
      indication: null,
      exam_date: null,
    });
    expect(screen.getByText("Scan uploaded. Saving the patient details.")).toBeDefined();
    expect(push).not.toHaveBeenCalled();
    expect(closingAsks()).toBe(true);
    await act(async () => answer(undefined));
    expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`);
  });

  it("a wrong field stops the upload before anything is sent", async () => {
    const { uploads } = setup();
    await choose([png]);
    type("Age in years", "200");
    click("Analyse scan");
    expect(screen.getByText("Enter whole years from 0 to 130.")).toBeDefined();
    expect(box("Age in years").getAttribute("aria-invalid")).toBe("true");
    expect(uploads).toHaveLength(0);
    type("Age in years", "20");
    expect(screen.queryByText("Enter whole years from 0 to 130.")).toBeNull();
    click("Analyse scan");
    await waitFor(() => expect(uploads).toHaveLength(1));
  });

  it("when they are not saved: correct and try again, or continue without", async () => {
    let refused = true;
    const { uploads, api } = setup({
      [SAVE]: () => {
        if (refused) throw new ApiError(422, "Use other letters.", { fieldErrors: { name: "Use other letters." } });
        return {};
      },
    });
    await choose([png]);
    type("Patient name", "Test \u2603");
    click("Analyse scan");
    await finishUpload(uploads);
    expect(screen.getByRole("alert").textContent).toBe(
      "The scan was uploaded, but the patient details were not saved. Use other letters.",
    );
    expect(box("Patient name").getAttribute("aria-invalid")).toBe("true");
    expect(push).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Analyse scan" })).toBeNull(); // never a second upload
    refused = false;
    type("Patient name", "Test");
    click("Try again");
    await waitFor(() => expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`));
    expect(api.sent(SAVE)).toHaveLength(2);
    expect(uploads).toHaveLength(1);
  });

  it("continue without opens the scan", async () => {
    const { uploads } = setup({
      [SAVE]: () => {
        throw new ApiError(0, "Cannot reach the server.");
      },
    });
    await choose([png]);
    type("Patient ID", "TEST-1");
    click("Analyse scan");
    await finishUpload(uploads);
    click("Continue without");
    expect(push).toHaveBeenCalledExactlyOnceWith(`/analyses/${STUDY}`);
  });

  it("a DICOM T1C fills in the empty fields, for the clinician to check; nothing is sent", async () => {
    const { uploads, api } = setup();
    studyMode();
    type("Referring doctor", "Dr. Typed");
    await chooseFor("T1C", ofPatient());
    await waitFor(() => expect(box("Patient name").value).toBe("Test Patient 001"));
    expect(box("Patient ID").value).toBe("TEST-0001");
    expect(box("Age in years").value).toBe("45");
    expect(box("Sex").value).toBe("female");
    expect(box("Exam date").value).toBe("2026-12-20");
    expect(box("Referring doctor").value).toBe("Dr. Typed");
    expect(
      screen.getByText(/^Filled in from the DICOM file: Patient name, Patient ID, Age in years, Sex, Exam date\./),
    ).toBeDefined();
    expect(uploads).toHaveLength(0);
    expect(api.calls.every(({ call }) => call === "GET /auth/me")).toBe(true);
  });

  it("another T1C takes the old patient's details away; what was typed stays, with a warning", async () => {
    setup();
    studyMode();
    await chooseFor("T1C", ofPatient());
    await waitFor(() => expect(box("Patient name").value).toBe("Test Patient 001"));
    type("Patient ID", "TYPED-7");
    click("Change file: T1C");
    expect(box("Patient name").value).toBe("");
    expect(box("Exam date").value).toBe("");
    expect(box("Patient ID").value).toBe("TYPED-7");
    expect(screen.getByText(/You changed the scan\. Check that these patient details belong to it\./)).toBeDefined();

    await chooseFor("T1C", ofPatient({ name: "002^Test Patient", id: "TEST-0002" }));
    await waitFor(() => expect(box("Patient name").value).toBe("Test Patient 002"));
    expect(box("Patient ID").value).toBe("TYPED-7");
    expect(box("Exam date").value).toBe("");
  });

  it("another T2 changes nothing; switching to 2D takes the filled in details away", async () => {
    setup();
    studyMode();
    await chooseFor("T1C", ofPatient());
    await chooseFor("T2", ofPatient());
    await waitFor(() => expect(box("Patient name").value).toBe("Test Patient 001"));
    click("Change file: T2");
    expect(box("Patient name").value).toBe("Test Patient 001");
    fireEvent.click(screen.getByRole("radio", { name: "2D image" }));
    expect(box("Patient name").value).toBe("");
    expect(screen.queryByText(/You changed the scan/)).toBeNull(); // nothing is left to check
  });
});

/** Alerts stay until the next choice replaces them; this test checks one at a time. */
function cleanupAlerts() {
  for (const alert of screen.queryAllByRole("alert")) alert.remove();
}
