import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { olderReport, reportOf } from "@/e2e/support/synthetic-report";
import { ApiError } from "@/lib/api/errors";
import { NO_REPORT_DETAIL, type ScanReport } from "@/lib/api/scans";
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
    data.shown!.findings[0]!.claims = ['"left frontal lobe": location left, frontal lobe. Location verified.', line];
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
    const data = reportOf({ location_warning: "Why there is no side.", t2_warning: "The T2 is missing.", uncertain_reason: "The two checks disagree." });
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    for (const notice of [data.uncertain, data.contradicted, data.test_fault, data.uncertain_reason, data.test_model, data.location_warning, data.t2_warning]) {
      expect(text).toContain(notice!);
      expect(text.indexOf(notice!)).toBeLessThan(text.indexOf("Findings"));
    }
    expect(text).toContain(data.disclaimer);
    expect(text).toContain(data.verified_note);
  });

  it("checks that disagree: the headline first, then what the outline resembles (D191)", async () => {
    const headline = "Checks disagree: possible abnormal area. Specialist review required.";
    const data = reportOf({ checks_disagree: { headline, resembles: "Outline resembles: pituitary" } });
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    expect(text.startsWith(headline)).toBe(true);
    expect(text.indexOf("Outline resembles: pituitary")).toBeLessThan(text.indexOf(data.uncertain!));
    expect(text.indexOf(data.uncertain!)).toBeLessThan(text.indexOf("Findings"));
  });

  it("shows the background under the impression with its note and each source (D165)", async () => {
    const data = reportOf();
    data.report!.sources = ["chunk_0001", "other#1"];
    data.report!.background = [{ text: "Typically, gliomas show heterogeneous enhancement.", source: "chunk_0001" }];
    data.report!.source_details = [{ id: "chunk_0001", title: "Glioma imaging review", year: 2023, page: 4 }];
    open({ [CALL]: () => data });
    const text = (await theReport()).textContent!;
    const background = screen.getByRole("region", { name: data.background_title });
    expect(within(background).getByText(data.background_note)).toBeDefined();
    expect(within(background).getByText("Typically, gliomas show heterogeneous enhancement.")).toBeDefined();
    expect(within(background).getByText("Source: Glioma imaging review, 2023, page 4.")).toBeDefined();
    expect(text.indexOf("Impression")).toBeLessThan(text.indexOf(data.background_title));
    expect(text.indexOf(data.background_title)).toBeLessThan(text.indexOf(data.disclaimer));
    const sources = screen.getByRole("region", { name: "Sources" });
    expect(within(sources).getByText("other#1")).toBeDefined();
    expect(within(sources).queryByText("chunk_0001")).toBeNull();
  });

  it("shows no background part when there is none", async () => {
    const data = reportOf();
    open({ [CALL]: () => data });
    await theReport();
    expect(screen.queryByRole("region", { name: data.background_title })).toBeNull();
    expect(screen.queryByText(data.background_note)).toBeNull();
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
      "The local language model could not write this report, so it was written with fixed sentences from the scan result. It has no background from the reference library.";
    open({ [CALL]: () => reportOf({ uncertain: null, contradicted: null, test_fault: null, test_model: null, fallback }) });
    await theReport();
    const note = within(screen.getByText(fallback).closest("[role=note]") as HTMLElement);
    expect(note.getByText("Written without the language model")).toBeDefined();
  });

  it("shows no notice that does not apply", async () => {
    open({ [CALL]: () => reportOf({ uncertain: null, contradicted: null, test_fault: null, test_model: null, test_banner: null }) });
    await theReport();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("prints markup as text", async () => {
    const data = reportOf();
    const markup = "<img src=x onerror=alert(1)> & <b>bold</b>";
    data.report!.findings[0] = markup;
    open({ [CALL]: () => data });
    expect(await screen.findByText(markup)).toBeDefined();
    expect(document.querySelector("article img, article b")).toBeNull();
  });

  it("never shows a sentence without a check as verified", async () => {
    const data = reportOf();
    data.shown!.impression = [];
    open({ [CALL]: () => data });
    await theReport();
    expect(row("The tumor is in the left hemisphere.").getByText("Cannot verify")).toBeDefined();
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
