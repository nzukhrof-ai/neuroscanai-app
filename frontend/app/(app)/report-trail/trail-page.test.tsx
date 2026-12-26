import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { madeUpHistory } from "@/e2e/support/fake-api";
import { trailOf } from "@/e2e/support/synthetic-report";
import type { ScanListItem } from "@/lib/api/scans";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, type Handler } from "@/lib/testing/fake-client";

import ReportTrailPage from "./page";

const replace = vi.fn();
let query = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/report-trail",
  useRouter: () => ({ replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(query),
}));

const LIST = "GET /scans?limit=50";
const zone = new URLSearchParams({ tz: Intl.DateTimeFormat().resolvedOptions().timeZone });

function WhenSignedIn({ children }: { children: React.ReactNode }) {
  return useSession().user ? children : null;
}

function open(handlers: Record<string, Handler>, role = "clinician") {
  const me = { id: "00000000-0000-4000-8000-000000000001", email: "a@example.com", role };
  const { client, calls } = fakeApi({ "GET /auth/me": () => me, ...handlers });
  render(
    <SessionProvider client={client}>
      <WhenSignedIn>
        <ReportTrailPage />
      </WhenSignedIn>
    </SessionProvider>,
  );
  return calls;
}

const listOf = (scans: ScanListItem[]) => () => ({ scans, total: scans.length, next: null });
const FACTS = {
  tumor_present: true,
  tumor_type: { label: "glioma", confidence: 0.9, uncertain: false },
  mask_file: "masks/a.nii.gz",
};
/** GET /scans/{id} for a row of the list. */
const scanOf = (row: ScanListItem, change: object = {}) => ({
  [`GET /scans/${row.id}`]: () => ({ ...row, facts: row.status === "done" ? FACTS : null, step: null, ...change }),
});
const steps = async () =>
  within(await screen.findByRole("list", { name: "Steps" })).getAllByRole("listitem").map((item) => item.textContent);

afterEach(() => {
  cleanup();
  replace.mockReset();
  query = "";
});

describe("Report trail page", () => {
  it("without an analysis: one line and the way to start one", async () => {
    open({ [LIST]: listOf([]) });
    expect(await screen.findByText("No reports yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Start a new analysis" }).getAttribute("href")).toBe("/analyses/new");
  });

  it("opens on the running analysis, not on the newest one", async () => {
    const [running, ...others] = madeUpHistory(5);
    const rows = [others[0]!, others[1]!, running!];
    open({ [LIST]: listOf(rows), ...scanOf(running!, { step: "classifying" }) });
    expect(await steps()).toEqual([
      "1. MRI checkDone",
      "2. OutlineDone",
      "3. Tumor typeRunning",
      "4. FactsWaiting",
      "5. Writing reportWaiting",
      "6. Checking claimsWaiting",
    ]);
    expect((screen.getByLabelText("Analysis") as HTMLSelectElement).value).toBe(running!.id);
  });

  it("opens on the newest when nothing runs, and shows the whole trail of a finished report", async () => {
    const rows = madeUpHistory(5).slice(2);
    const newest = rows[0]!; // its report is done
    open({
      [LIST]: listOf(rows),
      ...scanOf(newest),
      [`GET /scans/${newest.id}/report?${zone}`]: () => ({ status: "done" }),
      [`GET /scans/${newest.id}/report/trail?${zone}`]: () => trailOf(),
    });
    const trail = within(await screen.findByRole("region", { name: "Report trail" }));
    expect(trail.getAllByRole("heading", { level: 2 })).toHaveLength(6);
    expect(screen.queryByRole("list", { name: "Steps" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open the report" }).getAttribute("href")).toBe(`/analyses/${newest.id}/report`);
  });

  it("asks for the report here, and then follows its steps", async () => {
    const row = madeUpHistory(4)[3]!; // analysed, no report yet
    let asked = false;
    open({
      [LIST]: listOf([row]),
      ...scanOf(row),
      [`POST /scans/${row.id}/report`]: () => {
        asked = true;
        return { status: "queued" };
      },
      [`GET /scans/${row.id}/report?${zone}`]: () => ({ status: "processing", step: asked ? "checking" : null }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Write report" }));
    expect(await screen.findByText("Now: Checking claims")).toBeTruthy();
    expect((await steps()).slice(4)).toEqual(["5. Writing reportDone", "6. Checking claimsRunning"]);
    expect(screen.queryByRole("button", { name: "Write report" })).toBeNull();
  });

  it("another analysis is chosen through the address", async () => {
    const [, first, second] = madeUpHistory(5);
    query = `analysis=${second!.id}`;
    const calls = open({ [LIST]: listOf([first!, second!]), ...scanOf({ ...second!, report: null }) });
    const picker = (await screen.findByLabelText("Analysis")) as HTMLSelectElement;
    expect(picker.value).toBe(second!.id);
    fireEvent.change(picker, { target: { value: first!.id } });
    expect(replace).toHaveBeenCalledWith(`/report-trail?analysis=${first!.id}`, { scroll: false });
    expect(calls.some(({ call }) => call === `GET /scans/${first!.id}`)).toBe(false);
  });

  it("is for clinicians only", async () => {
    const calls = open({}, "researcher");
    expect(await screen.findByText("This page is for clinicians.")).toBeTruthy();
    expect(calls.filter(({ call }) => call.includes("/scans"))).toEqual([]);
  });
});
