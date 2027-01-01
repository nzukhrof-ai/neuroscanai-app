import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { niftiGz } from "@/e2e/support/synthetic-images";
import { olderReport, reportOf, reviewOf, TEST_DETAILS, withPatient } from "@/e2e/support/synthetic-report";
import { ApiError } from "@/lib/api/errors";
import { DETAILS_UNREADABLE, NO_REPORT_DETAIL, type FactsCard, type PatientDetails, type Scan, type ScanReport } from "@/lib/api/scans";
import * as files from "@/lib/download";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { ReportView } from "./report-view";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn() }) }));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a>,
}));

const ID = "00000000-0000-4000-8000-0000000000aa";
// The dates in a report are written in this computer's time zone (D190).
const TZ = `?tz=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone)}`;
const CALL = `GET /scans/${ID}/report${TZ}`;
const WRITE = `POST /scans/${ID}/report`;
const PDF = `GET /scans/${ID}/report/pdf${TZ}`;

function open(handlers: Record<string, Handler>, id = ID) {
  const api = fakeApi(handlers);
  render(
    <SessionProvider client={api.client}>
      <ReportView id={id} />
    </SessionProvider>,
  );
  return api;
}

const theReport = () => screen.findByRole("article", { name: "Report" });
const row = (sentence: string) => within(screen.getByText(sentence).closest("li")!);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("a finished report", () => {
  it("gives every sentence its label, and the doubtful ones a reason", async () => {
    open({ [CALL]: () => reportOf() });
    await theReport();
    const wrong = row("A tumor is outlined in the right hemisphere.");
    expect(wrong.getByText("Location contradicted")).toBeDefined();
    expect(wrong.getByText("The outline is mostly in the left hemisphere (97%).")).toBeDefined();
    const unsure = row("There is no extension into the insula.");
    expect(unsure.getByText("Cannot verify")).toBeDefined();
    expect(unsure.getByText(/^The outline lies at the edge of the insula/)).toBeDefined();
    expect(row("The outlined volume is 24.1 ml.").getByText("Matches the measured volume")).toBeDefined();
  });

  it("keeps verified sentences plain, with a mark, and highlights only the doubtful ones", async () => {
    open({ [CALL]: () => reportOf() });
    await theReport();
    const item = (sentence: string) => screen.getByText(sentence).closest("li")!;
    const verified = item("It involves the frontal lobe.");
    expect(verified.querySelectorAll("p")).toHaveLength(2); // the sentence and its label
    expect(verified.querySelector("svg")).not.toBeNull();
    expect(verified.className).not.toContain("bg-");
    expect(item("A tumor is outlined in the right hemisphere.").className).toContain("bg-error-bg");
    expect(item("There is no extension into the insula.").className).toContain("bg-unverifiable-bg");
  });

  it("lists the claims of a doubtful sentence that holds several", async () => {
    const data = reportOf();
    const line = '"cerebellum": location cerebellum, hedged. Location contradicted.';
    data.document!.findings[0]!.check!.claims = ['"left frontal lobe": location left, frontal lobe. Location verified.', line];
    open({ [CALL]: () => data });
    await theReport();
    const claims = screen.getAllByRole("list", { name: "Claims in this sentence" });
    expect(claims).toHaveLength(1);
    expect(within(claims[0]!).getByText(`Claim: ${line}`)).toBeDefined();
  });

  it("shows a dash and nothing else when there is no claim", async () => {
    open({ [CALL]: () => reportOf() });
    await theReport();
    const plain = row("The result suggests a glioma.");
    expect(plain.getByText("–")).toBeDefined();
    expect(plain.getByText("No location claim")).toBeDefined(); // for screen readers
    expect(plain.getAllByRole("paragraph")).toHaveLength(2);
  });

  it("shows every notice before the text, and the disclaimer in the report itself", async () => {
    const data = reportOf({ t2_warning: "The T2 is missing.", uncertain_reason: "The two checks disagree." });
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    for (const notice of [data.uncertain, data.contradicted, data.test_fault, data.uncertain_reason, data.test_model, data.t2_warning]) {
      expect(text).toContain(notice!);
      expect(text.indexOf(notice!)).toBeLessThan(text.indexOf("Examination"));
    }
    expect(text).toContain(data.disclaimer);
    // What the marks mean is a card of its own beside the report (D234), with every word of the note.
    const marks = screen.getByRole("region", { name: "What the marks mean" }).textContent!;
    const at = data.verified_note.indexOf("A dash marks");
    expect(at).toBeGreaterThan(0);
    expect(marks).toContain(data.verified_note.slice(0, at).trim());
    expect(marks).toContain(data.verified_note.slice(at));
    expect(marks).toContain("Location contradictedThe outline shows something else.");
    expect(marks).toContain("Cannot verifyThe outline cannot decide it.");
  });

  it("a note in other words is shown whole", async () => {
    const note = "Green means that it matches.";
    open({ [CALL]: () => reportOf({ verified_note: note }) });
    await theReport();
    expect(screen.getByRole("region", { name: "What the marks mean" }).textContent).toContain(note);
  });

  it("checks that disagree: the headline first, then what the outline resembles (D191)", async () => {
    const headline = "Checks disagree: possible abnormal area. Specialist review required.";
    const data = reportOf({ checks_disagree: { headline, resembles: "Outline resembles: pituitary" } });
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    expect(text.indexOf(headline)).toBeLessThan(text.indexOf("Outline resembles: pituitary"));
    expect(text.indexOf("Outline resembles: pituitary")).toBeLessThan(text.indexOf(data.uncertain!));
    expect(text.indexOf(data.uncertain!)).toBeLessThan(text.indexOf("Findings"));
  });

  it("has the sections of a radiology report, in their order (D205)", async () => {
    open({ [CALL]: () => reportOf() });
    const article = await theReport();
    const titles = within(article).getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(titles).toEqual([
      "Examination",
      "Technique",
      "Clinical indication",
      "Findings",
      "Impression",
      "Limitations",
      "Disclaimer",
    ]);
    const labels = within(article).getAllByRole("term").map((term) => term.textContent);
    expect(labels).toEqual(["Patient name", "Patient ID", "Age", "Sex", "Referring doctor", "Exam date", "Report date"]);
    expect(article.textContent!.indexOf("Report date")).toBeLessThan(article.textContent!.indexOf("Examination"));
  });

  it("does not show background, sources or a comparison, although the answer holds them (D205)", async () => {
    const data = reportOf();
    data.report!.sources = ["chunk_0001", "other#1"];
    data.report!.background = [{ text: "Typically, gliomas show heterogeneous enhancement.", source: "chunk_0001" }];
    data.report!.source_details = [{ id: "chunk_0001", title: "Glioma imaging review", year: 2023, page: 4 }];
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    for (const hidden of ["Background", "Sources", "Comparison", "Typically", "Glioma imaging review", "other#1"]) {
      expect(text).not.toContain(hidden);
    }
  });

  it("ends the impression with the app's own line, which has no status (D206)", async () => {
    open({ [CALL]: () => reportOf() });
    const impression = within(await theReport()).getByRole("region", { name: "Impression" });
    const items = within(impression).getAllByRole("listitem");
    const last = items[items.length - 1]!;
    expect(last.textContent).toBe("Specialist review recommended.");
    expect(last.hasAttribute("data-status")).toBe(false);
    expect(within(impression).queryByText("Review by a qualified specialist is required.")).toBeNull();
  });

  it("keeps the banner and names the earlier checker only for an older report (D203)", async () => {
    const notice = "Checked by the earlier test checker.";
    open({ [CALL]: () => olderReport() });
    await theReport();
    expect(screen.getByTestId("test-banner").textContent).toBe("Test version \u2014 report checking is simulated");
    expect(screen.getByText(notice)).toBeDefined();
    cleanup();
    open({ [CALL]: () => reportOf() });
    await theReport();
    expect(screen.queryByTestId("test-banner")).toBeNull();
    expect(screen.queryByText(notice)).toBeNull();
  });

  it("says when the report was written without the language model", async () => {
    const fallback =
      "The local language model could not write this report, so it was written with fixed sentences from the scan result.";
    open({ [CALL]: () => reportOf({ uncertain: null, contradicted: null, test_fault: null, test_model: null, fallback }) });
    await theReport();
    const note = within(screen.getByText(fallback).closest("[role=note]") as HTMLElement);
    expect(note.getByText("Written without the language model")).toBeDefined();
  });

  it("shows no notice that does not apply", async () => {
    open({ [CALL]: () => reportOf({ uncertain: null, contradicted: null, test_fault: null, test_model: null, test_banner: null }) });
    await theReport();
    expect(screen.queryByRole("alert")).toBeNull();
    // Only the draft banner, until it is approved (D246).
    expect(screen.getAllByRole("note").map((note) => note.textContent)).toEqual([
      "AI draft, not reviewed or approved. Not for clinical use.",
    ]);
  });

  it("prints markup as text", async () => {
    const data = reportOf();
    const markup = "<img src=x onerror=alert(1)> & <b>bold</b>";
    data.document!.findings[0]!.text = markup;
    data.document!.indication = `${markup} too`;
    open({ [CALL]: () => data });
    expect(await screen.findByText(markup)).toBeDefined();
    expect(screen.getByText(`${markup} too`)).toBeDefined();
    expect(document.querySelector("article img, article b")).toBeNull();
  });

  it("never shows a sentence without a check as verified", async () => {
    const data = reportOf();
    data.document!.impression[1]!.check = null;
    open({ [CALL]: () => data });
    await theReport();
    const plain = row("The tumor is in the left hemisphere.");
    expect(plain.getAllByRole("paragraph")).toHaveLength(1); // the sentence alone: no mark, no label
  });
});

describe("the draft banner (D246)", () => {
  const banner = "AI draft, not reviewed or approved. Not for clinical use.";

  it("stands above the report until it is approved", async () => {
    open({ [CALL]: () => reportOf() });
    await theReport();
    expect(screen.getByText(banner)).toBeDefined();
  });

  it("is gone once it is approved", async () => {
    open({ [CALL]: () => reportOf({ review: reviewOf({ approved: true, status: "Reviewed and approved by Dr. Example" }) }) });
    await theReport();
    expect(screen.queryByText(banner)).toBeNull();
  });
});

describe("approving an edit that contradicts the analysis (D247)", () => {
  const APPROVAL = `POST /scans/${ID}/report/approval`;
  const BACK = `${APPROVAL}/went-back`;
  const warning = "Your edit names meningioma; the analysis found glioma (93%).";
  const ready = () => reportOf({ review: reviewOf({ needs_patient_details: false, suggested_name: "Dr. Example" }) });

  async function ask(answers: Record<string, unknown>[]) {
    const api = open({ [CALL]: ready, [APPROVAL]: () => answers.shift(), [BACK]: () => undefined });
    await theReport();
    fireEvent.click(screen.getByRole("button", { name: "Approve report" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Approve" }));
    await screen.findByText(`${warning} Approve anyway?`);
    return api;
  }
  const confirms = (api: Awaited<ReturnType<typeof ask>>) =>
    api.sent(APPROVAL).map(({ body }) => (body as { confirm: boolean }).confirm);

  it("asks once more, and 'Approve anyway' approves", async () => {
    const api = await ask([{ approved: false, warnings: [warning] }, { approved: true, warnings: [] }]);
    fireEvent.click(screen.getByRole("button", { name: "Approve anyway" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(confirms(api)).toEqual([false, true]);
    expect(api.sent(BACK)).toHaveLength(0);
  });

  it.each(["button", "Escape"])("'Go back' approves nothing and is recorded: %s", async (how) => {
    const api = await ask([{ approved: false, warnings: [warning] }]);
    if (how === "button") fireEvent.click(screen.getByRole("button", { name: "Go back" }));
    else fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(confirms(api)).toEqual([false]);
    expect(api.sent(BACK).map(({ body }) => body)).toEqual([{ version: "0.0" }]);
  });
});

describe("the PDF", () => {
  it("is saved under a name that holds only part of the scan's id", async () => {
    const save = vi.spyOn(files, "saveFile").mockImplementation(() => undefined);
    const bytes = new ArrayBuffer(4);
    open({ [CALL]: () => reportOf(), [PDF]: () => bytes });
    fireEvent.click(await screen.findByRole("button", { name: "Download PDF" }));
    const name = "neuroscanai-report-00000000.pdf";
    await waitFor(() => expect(save).toHaveBeenCalledWith(name, bytes, "application/pdf"));
  });

  it("says why when it fails, with the wait, and can be tried again", async () => {
    const save = vi.spyOn(files, "saveFile").mockImplementation(() => undefined);
    const limited = () => {
      throw new ApiError(429, "Too many requests.", { retryAfter: 120 });
    };
    open({ [CALL]: () => reportOf(), [PDF]: limited });
    fireEvent.click(await screen.findByRole("button", { name: "Download PDF" }));
    expect(await screen.findByText("Too many requests. Try again in 2 minutes.")).toBeDefined();
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Download PDF" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("before there is a report", () => {
  it("offers to write one, waits and then shows it", async () => {
    const unfinished = (status: "queued" | "processing") => () => reportOf({ status, report: null, checks: null });
    const answers: (() => ScanReport)[] = [
      refuse(404, NO_REPORT_DETAIL) as () => ScanReport,
      unfinished("queued"),
      unfinished("processing"),
    ];
    const { sent } = open({
      [CALL]: () => (answers.shift() ?? reportOf)(),
      [WRITE]: () => ({ status: 202, data: { status: "queued" } }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Write report" }));
    expect(await screen.findByRole("heading", { name: "Report in progress" })).toBeDefined();
    await screen.findByRole("article", { name: "Report" }, { timeout: 5000 });
    expect(sent(WRITE)).toHaveLength(1);
    expect(sent(CALL)).toHaveLength(4);
  }, 10_000);

  it("says why a report failed, and asks for it again", async () => {
    const error = "The report could not be written. Try again.";
    const failed = reportOf({ status: "failed", error, report: null, checks: null });
    const refused = "There is no result to write a report about.";
    const { sent } = open({ [CALL]: () => failed, [WRITE]: refuse(409, refused) });
    expect(await screen.findByText(error)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(refused)).toBeDefined();
    expect(sent(WRITE)).toHaveLength(1);
  });

  it("treats another account's scan as missing, without a button to write", async () => {
    open({ [CALL]: refuse(404, "Scan not found.") });
    expect(await screen.findByRole("heading", { name: "Scan not found" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Write report" })).toBeNull();
  });

  it("asks nothing for an address that holds no scan id", async () => {
    const { calls } = open({}, "../auth/me");
    expect(await screen.findByRole("heading", { name: "Scan not found" })).toBeDefined();
    expect(calls.filter(({ call }) => call !== "GET /auth/me")).toEqual([]);
  });

  it("shows a damaged report as an error, with a way back", async () => {
    open({ [CALL]: refuse(500, "The stored report could not be read.") });
    expect(await screen.findByText("The stored report could not be read.")).toBeDefined();
    const back = screen.getByRole("link", { name: "Back to the result" });
    expect(back.getAttribute("href")).toBe(`/analyses/${ID}`);
  });
});

describe("the key image (D234)", () => {
  const SCAN = `GET /scans/${ID}`;
  const file = (bytes: Buffer) => new Uint8Array(bytes).buffer;
  const DIMS = [3, 2, 4] as const;
  const greys = file(niftiGz(Float32Array.from({ length: 24 }, (_, i) => i * 10), DIMS));
  // One tumor voxel on the second slice, three on the third.
  const outline = file(niftiGz(Uint8Array.from({ length: 24 }, (_, i) => (i === 7 || (i >= 12 && i < 15) ? 1 : 0)), DIMS));
  const scan = (changes: Partial<Scan> = {}, facts: Partial<FactsCard> = {}) => ({
    id: ID,
    status: "done",
    upload_format: "nifti_gz",
    input_type: "3d_volume",
    orientation_warning: null,
    analyzer: { name: "made-up", mock: false },
    facts: {
      input_type: "3d_volume",
      is_brain_mri: true,
      tumor_present: true,
      tumor_type: { label: "glioma", confidence: 0.93, uncertain: false },
      hemisphere: "left",
      regions: ["frontal lobe"],
      volume_ml: 24.1,
      mask_file: "masks/made-up.nii.gz",
      ...facts,
    },
    ...changes,
  });
  const FILES = { [`${SCAN}/image`]: () => greys, [`${SCAN}/mask`]: () => outline };
  const card = async () => within(await screen.findByRole("region", { name: "Key image" }));

  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null); // jsdom has no canvas
  });

  it("shows the slice with the largest outline and the measured values, and never asks for the trail", async () => {
    const api = open({ [CALL]: () => reportOf(), [SCAN]: () => scan(), ...FILES });
    const key = await card();
    expect(await key.findByRole("img", { name: "Key image: Axial slice 3 of 4, with the tumor outline" })).toBeDefined();
    expect(screen.getByRole("article", { name: "Report" }).querySelectorAll("canvas")).toHaveLength(1);
    expect(key.getByText("Axial slice 3 of 4. Cyan line: measured tumor.")).toBeDefined();
    expect(key.queryByText(/blue area/i)).toBeNull();
    for (const text of ["Left", "Frontal lobe", "24.1 ml", "R", "L"]) expect(key.getByText(text)).toBeDefined();
    // A trail or a region map would be a second "report viewed" entry in the audit log.
    expect(api.calls.filter(({ call }) => /trail|atlas/.test(call))).toEqual([]);
    expect(api.sent(CALL)).toHaveLength(1);
  });

  it("marks no side when the file does not record its orientation", async () => {
    const unknown = { hemisphere: "cannot_verify", regions: [] } as const;
    open({ [CALL]: () => reportOf(), [SCAN]: () => scan({ orientation_warning: "Unknown." }, { ...unknown, regions: [] }), ...FILES });
    const key = await card();
    await key.findByRole("img");
    expect(key.queryByText("R")).toBeNull();
    expect(key.queryByText("L")).toBeNull();
    expect(key.getAllByText("Cannot verify")).toHaveLength(2);
  });

  it("without a tumor: the middle slice, no outline, no values, and no mask is asked for", async () => {
    const none = { tumor_present: false, hemisphere: null, regions: [], volume_ml: null, mask_file: null };
    const api = open({ [CALL]: () => reportOf(), [SCAN]: () => scan({}, none), ...FILES });
    const key = await card();
    expect(await key.findByText("No tumor outline")).toBeDefined();
    expect(key.queryByRole("term")).toBeNull();
    expect(api.sent(`${SCAN}/mask`)).toHaveLength(0);
  });

  it("when it fails, the report, its marks and every button stay, and it can be loaded again", async () => {
    let broken = true;
    const image = () => {
      if (broken) throw new ApiError(500, "The stored file could not be read.");
      return greys;
    };
    open({ [CALL]: () => reportOf(), [SCAN]: () => scan(), ...FILES, [`${SCAN}/image`]: image });
    const key = await card();
    expect(await key.findByText("The image could not be shown. The stored file could not be read.")).toBeDefined();
    expect((await theReport()).textContent).toContain("Location verified");
    for (const name of ["Approve report", "Download PDF", "Edit patient details", "Review and edit"]) {
      expect(screen.getByRole<HTMLButtonElement>("button", { name }).disabled).toBe(false);
    }
    broken = false;
    fireEvent.click(key.getByRole("button", { name: "Try again" }));
    expect(await key.findByRole("img")).toBeDefined();
  });

  it("shows the scan and a neutral caption for an unoutlined finding", async () => {
    const api = open({ [CALL]: () => reportOf(), [SCAN]: () => scan({}, { mask_file: null }), ...FILES });
    const key = await card();
    expect(await key.findByText("Outline not available")).toBeDefined();
    expect(key.getByRole("img", { name: "Key image: Axial slice 3 of 4" })).toBeDefined();
    expect(api.sent(`${SCAN}/mask`)).toHaveLength(0);
  });

  it("a missing outline is said, not hidden", async () => {
    open({ [CALL]: () => reportOf(), [SCAN]: () => scan(), ...FILES, [`${SCAN}/mask`]: refuse(500, "Damaged.") });
    const key = await card();
    expect(await key.findByText("The tumor outline is missing from this image. Damaged.")).toBeDefined();
    expect(key.getByRole("img", { name: "Key image: Axial slice 3 of 4" })).toBeDefined();
  });
});

describe("edit patient details", () => {
  const LOAD = `GET /scans/${ID}/patient-details`;
  const SAVE = `PUT /scans/${ID}/patient-details`;
  const NOTHING = Object.fromEntries(Object.keys(TEST_DETAILS).map((key) => [key, null]));
  const openDialog = async () => {
    await theReport();
    fireEvent.click(screen.getByRole("button", { name: "Edit patient details" }));
    return within(await screen.findByRole("dialog", { name: "Edit patient details" }));
  };

  it("loads them only when asked, saves the change and shows it in the report", async () => {
    let stored: PatientDetails = TEST_DETAILS;
    const api = open({
      [CALL]: () => withPatient(reportOf(), stored),
      [LOAD]: () => stored,
      [SAVE]: (body) => (stored = body as PatientDetails),
    });
    expect((await theReport()).textContent).toContain("Test Patient 001");
    expect(api.sent(LOAD)).toHaveLength(0); // each load is a "viewed" entry in the audit log
    const dialog = await openDialog();
    const name = await dialog.findByLabelText<HTMLInputElement>("Patient name");
    expect(name.value).toBe("Test Patient 001");
    fireEvent.change(name, { target: { value: "Test Patient 002" } });
    fireEvent.change(dialog.getByLabelText("Age in years"), { target: { value: "" } });
    fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.sent(SAVE)[0]!.body).toEqual({ ...TEST_DETAILS, name: "Test Patient 002", age: null });
    expect((await theReport()).textContent).toContain("Test Patient 002");
    expect(api.sent(WRITE)).toHaveLength(0); // the report is not written again
  });

  it("a wrong field is not sent, and a refusal keeps what was typed", async () => {
    const api = open({ [CALL]: () => reportOf(), [LOAD]: () => NOTHING, [SAVE]: refuse(429, "Too many changes.") });
    const dialog = await openDialog();
    const age = await dialog.findByLabelText<HTMLInputElement>("Age in years");
    fireEvent.change(age, { target: { value: "x" } });
    fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(dialog.getByText("Enter whole years from 0 to 130.")).toBeDefined();
    expect(api.sent(SAVE)).toHaveLength(0);
    fireEvent.change(age, { target: { value: "7" } });
    fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect((await dialog.findByRole("alert")).textContent).toBe("The patient details were not saved. Too many changes.");
    expect(age.value).toBe("7");
  });

  it("damaged details can be typed again; after another failure no empty form is offered", async () => {
    let answer = refuse(500, DETAILS_UNREADABLE);
    open({ [CALL]: () => reportOf(), [LOAD]: () => answer(undefined) });
    let dialog = await openDialog();
    expect((await dialog.findByRole("alert")).textContent).toBe(DETAILS_UNREADABLE);
    expect(dialog.getByLabelText<HTMLInputElement>("Patient name").value).toBe("");
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));

    answer = refuse(0, "Cannot reach the server.");
    dialog = await openDialog();
    expect((await dialog.findByRole("alert")).textContent).toBe("Cannot reach the server.");
    expect(dialog.queryByLabelText("Patient name")).toBeNull(); // saving it would wipe what is stored
    expect(dialog.queryByRole("button", { name: "Save" })).toBeNull();
    answer = () => TEST_DETAILS;
    fireEvent.click(dialog.getByRole("button", { name: "Try again" }));
    expect((await dialog.findByLabelText<HTMLInputElement>("Patient name")).value).toBe("Test Patient 001");
  });
});

describe("approval needs to know who the patient is (D224)", () => {
  const NO_PATIENT = "Add the patient's name and ID before approving.";
  const APPROVE = `POST /scans/${ID}/report/approval`;
  const approveDialog = async () => {
    await theReport();
    fireEvent.click(screen.getByRole("button", { name: "Approve report" }));
    return within(await screen.findByRole("dialog", { name: "Approve report" }));
  };

  it("shows every row of the header, a missing value in grey", async () => {
    open({ [CALL]: () => withPatient(reportOf(), { ...TEST_DETAILS, age: null, sex: null }) });
    await theReport();
    const value = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling!;
    for (const label of ["Age", "Sex"]) {
      expect(value(label).textContent).toBe("Not provided");
      expect(value(label).className).toContain("text-subtle");
    }
    expect(value("Patient name").textContent).toBe("Test Patient 001");
    expect(value("Patient name").className).not.toContain("text-subtle");
  });

  it("says what is missing, sends nothing and opens the patient details", async () => {
    const api = open({ [CALL]: () => reportOf(), [`GET /scans/${ID}/patient-details`]: () => TEST_DETAILS });
    const dialog = await approveDialog();
    expect(dialog.getByRole("alert").textContent).toBe(NO_PATIENT);
    expect(dialog.queryByLabelText("Your name")).toBeNull();
    fireEvent.click(dialog.getByRole("button", { name: "Edit patient details" }));
    expect(await screen.findByRole("dialog", { name: "Edit patient details" })).toBeDefined();
    expect(api.sent(APPROVE)).toHaveLength(0);
  });

  it("says the same when only the server knows, because they were removed in another window", async () => {
    open({ [CALL]: () => withPatient(reportOf(), TEST_DETAILS), [APPROVE]: refuse(409, NO_PATIENT) });
    const dialog = await approveDialog();
    fireEvent.change(dialog.getByLabelText("Your name"), { target: { value: "Dr. Example Reviewer" } });
    fireEvent.click(dialog.getByRole("button", { name: "Approve" }));
    expect(await dialog.findByText(NO_PATIENT)).toBeDefined();
    expect(dialog.getByRole("button", { name: "Edit patient details" })).toBeDefined();
  });
});
