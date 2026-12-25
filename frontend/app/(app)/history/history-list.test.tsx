import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { madeUpHistory } from "@/e2e/support/fake-api";
import { ApiError } from "@/lib/api/errors";
import type { ScanPage } from "@/lib/api/scans";
import { filterQuery, filtersFrom } from "@/lib/results/scan-filters";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { HistoryList } from "./history-list";

let address = "";
const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(address),
}));

const ROWS = madeUpHistory(4); // running, uncertain meningioma, no tumor, pituitary
const page = (scans = ROWS, total = scans.length, next: string | null = null): ScanPage => ({ scans, total, next });

function open(handlers: Record<string, Handler>) {
  const api = fakeApi(handlers);
  render(
    <SessionProvider client={api.client}>
      <HistoryList />
    </SessionProvider>,
  );
  return api;
}

beforeEach(() => {
  address = "";
  replace.mockReset();
});
afterEach(cleanup);

describe("history", () => {
  it("shows each scan's state, result and report, and says when a test model made them", async () => {
    open({ "GET /scans?limit=25&patient_ids=true": () => page() });
    const table = await screen.findByRole("table", { name: "Your analyses" });
    const [, running, uncertain, healthy] = within(table).getAllByRole("row");
    expect(running!.textContent).toContain("Being analysed");
    expect(uncertain!.textContent).toContain("MeningiomaUncertain61%");
    expect(within(uncertain!).getByRole("link", { name: /^Write report ?about the scan of/ }).getAttribute("href")).toBe(
      `/analyses/${ROWS[1]!.id}/report`,
    );
    expect(running!.textContent).not.toContain("report");
    expect(healthy!.textContent).toContain("No tumor found88%3D scan, DICOM seriesOpen");
    expect(within(healthy!).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
      `/analyses/${ROWS[2]!.id}`,
      `/analyses/${ROWS[2]!.id}/report`,
    ]);
    expect(screen.getByText(/made by a test model\./)).toBeDefined();
    expect(screen.getByText("Showing 4 of 4")).toBeDefined();
  });

  it("shows the patient ID of each scan, and never a name (D208)", async () => {
    open({ "GET /scans?limit=25&patient_ids=true": () => page() });
    const table = await screen.findByRole("table", { name: "Your analyses" });
    const column = within(table).getAllByRole("columnheader").findIndex((head) => head.textContent === "Patient ID");
    const shown = within(table).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[column]!.textContent);
    expect(shown).toEqual(["TEST-0004", "TEST-0003", "TEST-0002", ""]);
    expect(screen.queryByText("Patient name")).toBeNull();
  });

  it("adds the next page below, and keeps the list when that fails", async () => {
    let fail = true;
    const next = () => {
      if (fail) throw new ApiError(0, "Cannot reach the server.");
      return page(ROWS.slice(2), 4);
    };
    open({ "GET /scans?limit=25&patient_ids=true": () => page(ROWS.slice(0, 2), 4, "c1"), "GET /scans?limit=25&after=c1&patient_ids=true": next });
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Cannot reach the server.");
    expect(screen.getAllByRole("row")).toHaveLength(3);
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    await waitFor(() => expect(screen.getAllByRole("row")).toHaveLength(5));
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("reads the filters from the address and writes them there", async () => {
    address = "uncertain=true";
    const api = open({ "GET /scans?limit=25&uncertain=true&patient_ids=true": () => page([]) });
    expect(await screen.findByText("No analyses match these filters.")).toBeDefined();
    expect(api.sent("GET /scans?limit=25&uncertain=true&patient_ids=true")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Result"), { target: { value: "glioma" } });
    expect(replace).toHaveBeenLastCalledWith("/history?result=glioma&uncertain=true", { scroll: false });
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(replace).toHaveBeenLastCalledWith("/history", { scroll: false });
  });

  it("says that the checks disagree instead of the type, without a confidence (D191)", async () => {
    const result = { label: "pituitary" as const, confidence: null, uncertain: true, checks_disagree: true };
    open({ "GET /scans?limit=25&patient_ids=true": () => page([{ ...ROWS[2]!, status: "done", result }]) });
    const row = (await screen.findAllByRole("row"))[1]!;
    expect(within(row).getByText("Checks disagree: possible abnormal area")).toBeDefined();
    expect(within(row).getByText("Uncertain")).toBeDefined();
    expect(row.textContent).not.toMatch(/Pituitary|%/);
  });

  it("drops filter values the API does not know", () => {
    const made = new URLSearchParams("status=<script>&result=x&uncertain=maybe&other=1");
    expect(filterQuery(filtersFrom(made))).toBe("");
  });

  it("offers a first analysis when there is none, and another try when the list fails", async () => {
    let answer: Handler = refuse(503, "The service is temporarily unavailable.");
    open({ "GET /scans?limit=25&patient_ids=true": () => answer(undefined) });
    expect((await screen.findByRole("alert")).textContent).toContain("The service is temporarily unavailable.");
    answer = () => page([]);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No analyses yet.")).toBeDefined();
  });
});

describe("deleting a scan", () => {
  const call = `DELETE /scans/${ROWS[2]!.id}`;

  async function ask(handler: Handler) {
    const api = open({ "GET /scans?limit=25&patient_ids=true": () => page(), [call]: handler });
    const row = (await screen.findAllByRole("row"))[3]!;
    fireEvent.click(within(row).getByRole("button", { name: /^Delete the scan of/ }));
    return { api, dialog: await screen.findByRole("dialog", { name: "Delete this scan?" }) };
  }
  const confirm = (dialog: HTMLElement) =>
    act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Delete scan" }));
    });

  it("asks first, then takes the row away", async () => {
    const { api, dialog } = await ask(() => undefined);
    expect(api.sent(call)).toHaveLength(0);
    await confirm(dialog);
    expect(api.sent(call)).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getAllByRole("row")).toHaveLength(4);
    expect(screen.getByText("Scan deleted. Showing 3 of 3")).toBeDefined();
  });

  it("does nothing on Cancel", async () => {
    const { api, dialog } = await ask(() => undefined);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(api.sent(call)).toHaveLength(0);
    expect(screen.getAllByRole("row")).toHaveLength(5);
  });

  it("keeps the row and says so when it fails; a scan that is already gone counts as deleted", async () => {
    let answer: Handler = refuse(0, "Cannot reach the server.");
    const { dialog } = await ask(() => answer(undefined));
    await confirm(dialog);
    expect(within(dialog).getByRole("alert").textContent).toContain("The scan was not deleted.");
    answer = refuse(404, "Scan not found.");
    await confirm(dialog);
    expect(screen.getAllByRole("row")).toHaveLength(4);
  });
});
