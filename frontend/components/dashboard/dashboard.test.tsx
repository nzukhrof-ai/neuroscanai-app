import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FakeApi, madeUpHistory } from "@/e2e/support/fake-api";
import type { User } from "@/lib/api/auth";
import type { ApiClient } from "@/lib/api/client";
import type { DashboardData, PatientShown, Scan, ScanSummary } from "@/lib/api/scans";
import type { DashboardState } from "@/lib/results/use-dashboard";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi } from "@/lib/testing/fake-client";

import { AccountCard } from "./account-card";
import { DoctorCard } from "./doctor-card";
import { LatestScan } from "./latest-scan";
import { RecentAnalyses } from "./recent-analyses";
import { TwoFactorTip } from "./two-factor-tip";
import { FRAME_MS, FRAMES } from "@/components/illustration/turning-brain";

const PATIENT: PatientShown = { name: "Test Patient 0027", patient_id: "TEST-0027", unreadable: false };
const EMPTY: PatientShown = { name: null, patient_id: null, unreadable: false };
const DAMAGED: PatientShown = { ...EMPTY, unreadable: true };
const NOTE = "Illustration, not this patient's scan";

let downloads: string[] = [];
const client = {
  downloadBlob: (path: string) => {
    downloads.push(path);
    return new Promise(() => undefined);
  },
  download: (path: string) => {
    downloads.push(path);
    return new Promise(() => undefined);
  },
} as unknown as ApiClient;

const ready = (data: Partial<DashboardData>): DashboardState => ({ state: "ready", data: { recent: [], latest_3d: null, ...data } });

function scan3d(change: Partial<Scan> = {}, facts: object = {}): Scan {
  const scan = structuredClone(new FakeApi().use3dStudy({ dims: [8, 8, 8], spacing: [20, 20, 20] }).scan) as unknown as Scan;
  Object.assign(scan.facts!, facts);
  return Object.assign(scan, change);
}

const showLatest = (scan: Scan, patient = PATIENT) =>
  render(<LatestScan dashboard={ready({ latest_3d: { scan, patient } as DashboardData["latest_3d"] })} client={client} />);

let reduced = false;
beforeEach(() => {
  downloads = [];
  reduced = false;
  vi.stubGlobal("matchMedia", () => ({ matches: reduced, addEventListener() {}, removeEventListener() {} }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("latest 3D scan", () => {
  it("shows the patient, the result, the volume and the way to the result", () => {
    const scan = scan3d();
    showLatest(scan);
    const card = screen.getByRole("region", { name: "Latest 3D scan" });
    expect(card.textContent).toContain("Test Patient 0027, ID TEST-0027");
    expect(screen.getByTestId("latest-result").textContent).toBe("Glioma");
    expect(card.textContent).toMatch(/Model confidence \d+%, whole tumor [\d.]+ ml/);
    expect(screen.getByRole("link", { name: "Open result" }).getAttribute("href")).toBe(`/analyses/${scan.id}`);
    expect(screen.getByText(NOTE)).toBeDefined();
  });

  it("marks the model's confidence between high and low, by that name", () => {
    showLatest(scan3d({}, { tumor_type: { label: "glioma", confidence: 0.75, uncertain: false } }));
    const meter = screen.getByRole("meter", { name: "Model confidence" });
    expect(meter.getAttribute("aria-valuenow")).toBe("75");
    expect(screen.getByTestId("confidence-mark").style.top).toBe("25%");
    expect(document.body.textContent).not.toMatch(/attention/i);
  });

  it("says that details are damaged, and that none were given, in different words", () => {
    showLatest(scan3d(), DAMAGED);
    expect(document.body.textContent).toContain("could not be read");
    expect(document.body.textContent).not.toContain("not provided");
    cleanup();
    showLatest(scan3d(), EMPTY);
    expect(document.body.textContent).toContain("Patient: not provided");
  });

  it("keeps the uncertain words exactly as the API sends them", () => {
    const uncertain = "Uncertain — specialist review recommended";
    showLatest(scan3d({ uncertain, uncertain_reason: "The T2 is empty." }, { tumor_type: { label: "glioma", confidence: 0.6, uncertain: true } }));
    expect(screen.getByText(uncertain)).toBeDefined();
    expect(screen.getByText("The T2 is empty.")).toBeDefined();
    expect(screen.getByRole("meter").getAttribute("aria-valuetext")).toBe("60%, uncertain");
  });

  it("shows neither a type nor a confidence when the checks disagree (D191)", () => {
    const headline = "Checks disagree: possible abnormal area. Specialist review required.";
    showLatest(scan3d({ checks_disagree: { headline, resembles: "Outline resembles: pituitary" } }));
    expect(screen.getByTestId("latest-result").textContent).toBe(headline);
    expect(screen.queryByRole("meter")).toBeNull();
    expect(document.body.textContent).not.toMatch(/\d%/);
  });

  it("says that the model can miss a tumor when it found none, and gives no volume", () => {
    showLatest(
      scan3d({}, { tumor_present: false, volume_ml: null, mask_file: null, tumor_type: { label: "no_tumor", confidence: 0.9, uncertain: false } }),
    );
    expect(screen.getByTestId("latest-result").textContent).toBe("No tumor found");
    expect(screen.getByText("The model can miss a tumor.")).toBeDefined();
    expect(document.body.textContent).not.toMatch(/ ml/);
  });

  it("draws no bar without a confidence value", () => {
    showLatest(scan3d({}, { tumor_type: { label: "cannot_determine", confidence: null, uncertain: true } }));
    expect(screen.queryByTestId("confidence-mark")).toBeNull();
    expect(screen.getByText("No confidence value for this result")).toBeDefined();
  });

  it("says when there is none yet, when it loads and when it could not be loaded", () => {
    const reload = vi.fn();
    const { rerender } = render(<LatestScan dashboard={ready({})} client={client} />);
    expect(screen.getByText("No finished 3D scan yet.")).toBeDefined();
    expect(screen.queryByText(NOTE)).toBeNull();
    rerender(<LatestScan dashboard={{ state: "loading" }} client={client} />);
    expect(screen.getByRole("status").textContent).toBe("Loading your latest 3D scan");
    rerender(<LatestScan dashboard={{ state: "problem", problem: "Cannot reach the server.", reload }} client={client} />);
    expect(document.body.textContent).toContain("Cannot reach the server.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledOnce();
  });

  it("asks for the patient's scan only after a click, and once for both slices", () => {
    showLatest(scan3d());
    expect(downloads).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Show the axial slice of this scan" }));
    const asked = downloads.length;
    expect(asked).toBeGreaterThan(0);
    expect(screen.queryByText(NOTE)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show the sagittal slice of this scan" }));
    fireEvent.click(screen.getByRole("button", { name: "Show the brain illustration" }));
    expect(screen.getByText(NOTE)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Show the axial slice of this scan" }));
    expect(downloads).toHaveLength(asked);
  });
});

describe("the turning brain", () => {
  const brain = () => screen.getByRole("slider", { name: "Turn the brain illustration" });
  const frame = () => Number(brain().getAttribute("data-frame"));
  const wait = (frames: number) => act(() => void vi.advanceTimersByTime(FRAME_MS * frames));

  it("turns until it is paused", () => {
    vi.useFakeTimers();
    showLatest(scan3d());
    wait(3);
    expect(frame()).toBe(3);
    fireEvent.click(screen.getByRole("button", { name: "Pause the turning brain" }));
    wait(5);
    expect(frame()).toBe(3);
    fireEvent.click(screen.getByRole("button", { name: "Turn the brain" }));
    wait(FRAMES);
    expect(frame()).toBe(3); // once around
  });

  it("stands still for people who asked for reduced motion, until they start it", () => {
    vi.useFakeTimers();
    reduced = true;
    showLatest(scan3d());
    wait(10);
    expect(frame()).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Turn the brain" }));
    wait(2);
    expect(frame()).toBe(2);
  });

  it("turns with the arrow keys and by dragging", () => {
    vi.useFakeTimers();
    reduced = true;
    showLatest(scan3d());
    fireEvent.keyDown(brain(), { key: "ArrowLeft" });
    expect(frame()).toBe(FRAMES - 1);
    fireEvent.keyDown(brain(), { key: "ArrowRight" });
    expect(brain().getAttribute("aria-valuetext")).toBe("0 degrees");

    const pointer = (type: string, clientX: number) => fireEvent(brain(), new MouseEvent(type, { bubbles: true, clientX }));
    pointer("pointerdown", 100);
    pointer("pointermove", 130);
    expect(frame()).toBe(5);
    pointer("pointerup", 130);
    pointer("pointermove", 190);
    expect(frame()).toBe(5);
  });
});

describe("recent analyses", () => {
  const rows = (patients: PatientShown[]) => madeUpHistory(patients.length).map((scan, i) => ({ scan, patient: patients[i]! }));

  it("has the patient first; damaged details do not break the other rows", () => {
    render(<RecentAnalyses dashboard={ready({ recent: rows([PATIENT, DAMAGED, EMPTY, { ...EMPTY, patient_id: "TEST-0099" }]) })} />);
    const table = screen.getByRole("table", { name: "Recent analyses" });
    expect(within(table).getAllByRole("columnheader")[0]!.textContent).toBe("Patient");
    expect(within(table).getAllByRole("rowheader").map((cell) => cell.textContent)).toEqual([
      "Test Patient 0027TEST-0027", "Could not be read", "Not provided", "Not providedTEST-0099",
    ]);
    expect(within(table).getAllByRole("link", { name: /^Open/ })).toHaveLength(4);
  });

  it("shows every state of a scan", () => {
    const [first] = rows([PATIENT]);
    const result = { label: "glioma", confidence: null, uncertain: true, checks_disagree: true } as const;
    const recent = (["queued", "processing", "failed", "rejected", "choosing_series", "awaiting_files", "done"] as const).map((status, i) => ({
      patient: PATIENT,
      scan: { ...first!.scan, id: String(i), status, result: status === "done" ? result : null },
    }));
    render(<RecentAnalyses dashboard={ready({ recent })} />);
    const cells = screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell"));
    for (const row of cells) expect(row[1]!.textContent).not.toBe("");
    expect(new Set(cells.map((row) => row[1]!.textContent)).size).toBeGreaterThanOrEqual(6);
    expect(cells.at(-1)![1]!.textContent).toContain("Checks disagree: possible abnormal area");
    expect(cells.at(-1)![2]!.textContent).toBe("Uncertain"); // and no number
  });

  it("offers to try again when the list could not be loaded", () => {
    const reload = vi.fn();
    render(<RecentAnalyses dashboard={{ state: "problem", problem: "Cannot reach the server.", reload }} />);
    expect(screen.getByRole("alert").textContent).toContain("Cannot reach the server.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledOnce();
  });
});

describe("the user's card", () => {
  const USER: User = {
    id: "u1", email: "clinician@example.com", full_name: "Dr. Example", role: "clinician", two_factor_enabled: false, has_password: true,
    photo_changed_at: null, suggest_two_factor: false,
  };
  const SUMMARY: ScanSummary = { analysed_since: 5, active: 0, uncertain: 1, to_review: 1, approved: 3 };
  // The photo on the card is the signed-in user's (D248).
  const showCard = (user: User, summary: ScanSummary | null) =>
    render(
      <SessionProvider client={fakeApi({ "GET /auth/me": () => user }).client}>
        <DoctorCard user={user} summary={summary} />
      </SessionProvider>,
    );

  it("shows the name, the role and the counts of a clinician", () => {
    showCard(USER, SUMMARY);
    const card = screen.getByRole("region", { name: "Dr. Example" });
    expect(card.textContent).toContain("RoleClinician");
    expect(card.textContent).toContain("Analyses5 this month");
    expect(card.textContent).toContain("To review1 report");
    expect(card.textContent).toContain("Approved3 reports");
    expect(card.textContent).not.toMatch(/radiologist/i);
  });

  it("offers to add a missing name, and says when the counts are not known", () => {
    showCard({ ...USER, full_name: null }, null);
    expect(screen.getByRole("heading", { name: "clinician@example.com" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Add your full name" }).getAttribute("href")).toBe("/settings/profile");
    expect(screen.getAllByText("Not available")).toHaveLength(3);
  });

  it("has no review counts for roles that cannot approve a report (D212)", () => {
    for (const role of ["researcher", "admin"] as const) {
      showCard({ ...USER, role }, SUMMARY);
      expect(screen.queryByText("To review")).toBeNull();
      expect(screen.queryByText("Approved")).toBeNull();
      cleanup();
    }
  });

  it("names no referring doctor: that stays in the report (D243)", () => {
    showCard(USER, SUMMARY);
    expect(screen.queryByText(/Referred by/)).toBeNull();
  });

  it("the account card has the email, role and two-factor, and no password (D243)", () => {
    render(<AccountCard user={USER} />);
    const card = screen.getByRole("region", { name: "Account" });
    expect(within(card).getAllByRole("listitem").map((item) => item.querySelector("p")!.textContent)).toEqual([
      "Email", "Role", "Two-factor authentication",
    ]);
  });
});

describe("the two-factor tip (D250)", () => {
  const user = (suggest_two_factor: boolean) => ({ id: "u1", email: "clinician@example.com", role: "clinician", suggest_two_factor });
  const show = (handlers: Parameters<typeof fakeApi>[0]) => {
    const api = fakeApi(handlers);
    render(
      <SessionProvider client={api.client}>
        <TwoFactorTip />
      </SessionProvider>,
    );
    return api;
  };

  it("links to Settings, and closing it is saved with the account", async () => {
    let suggest = true;
    const { sent } = show({
      "GET /auth/me": () => user(suggest),
      "POST /auth/me/dismiss-two-factor-tip": () => user((suggest = false)),
    });
    const link = await screen.findByRole("link", { name: "Turn on two-factor (recommended)" });
    expect(link.getAttribute("href")).toBe("/settings/security");
    fireEvent.click(screen.getByRole("button", { name: "Do not show this again" }));
    expect(screen.queryByRole("link")).toBeNull();
    await act(async () => undefined);
    expect(sent("POST /auth/me/dismiss-two-factor-tip")).toHaveLength(1);
  });

  it("is not there when the API does not suggest it (Google, two-factor on, closed before)", async () => {
    const { sent } = show({ "GET /auth/me": () => user(false) });
    await act(async () => undefined);
    expect(sent("GET /auth/me")).toHaveLength(1);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
