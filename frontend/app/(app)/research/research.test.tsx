import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { madeUpEvaluations, NO_EVALUATIONS } from "@/e2e/support/synthetic-evaluations";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import ResearchPage from "./page";
import { dayText, metricText } from "./research-view";

vi.mock("next/navigation", () => ({
  usePathname: () => "/research",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const GET = "GET /evaluations";
const DATA = madeUpEvaluations();

function WhenSignedIn({ children }: { children: React.ReactNode }) {
  return useSession().user ? children : null;
}

function open(handler: Handler, role = "researcher") {
  const me = { id: "00000000-0000-4000-8000-000000000001", email: "a@example.com", role };
  const { client, sent } = fakeApi({ "GET /auth/me": () => me, [GET]: handler });
  render(
    <SessionProvider client={client}>
      <WhenSignedIn>
        <ResearchPage />
      </WhenSignedIn>
    </SessionProvider>,
  );
  return sent;
}

afterEach(cleanup);

describe("Research page", () => {
  it("shows a block for each model with what it does, its training data, its use and its figures", async () => {
    open(() => DATA);
    const card = within(await screen.findByRole("region", { name: "Tumor type" }));
    for (const text of ["Made-up model A", "Names the type.", "Made-up data, 100 images", "2D images", "Temperature 0.8"]) {
      expect(card.getByText(text)).toBeTruthy();
    }
    expect(card.getByText("made-up/model.pt")).toBeTruthy();
    expect(card.getByText("0".repeat(64))).toBeTruthy();
    const [row] = card.getAllByRole("row").slice(1);
    const cells = within(row!);
    for (const text of ["400 images", "91.2%", "5.0% (20 of 400)", "15 Dec 2026", "Source: made-up/results.json"]) {
      expect(cells.getByText(text)).toBeTruthy();
    }
    expect(cells.getByText("Measured on: Made-up test set")).toBeTruthy();
    // A model without files (rules), and a run that did not record its date.
    const rules = within(screen.getByRole("region", { name: "Report check" }));
    expect(rules.queryByText("Model files (SHA-256)")).toBeNull();
    expect(rules.getByText("Date not recorded")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "What the figures mean" })).getByText("Balanced accuracy")).toBeTruthy();
  });

  it("asks the API for nothing when a clinician opens the address", async () => {
    const sent = open(() => DATA, "clinician");
    expect(await screen.findByText("This page is for researchers and administrators.")).toBeTruthy();
    expect(sent(GET)).toHaveLength(0);
  });

  it("says so when the server has no results file", async () => {
    open(() => NO_EVALUATIONS);
    expect(await screen.findByText("The results file is not on this server.")).toBeTruthy();
  });

  it("a file that failed its check is an error with a way to try again", async () => {
    let fail = true;
    const sent = open((body) => (fail ? refuse(500, "The file failed its check.")(body) : DATA));
    expect(await screen.findByText("The results could not be loaded")).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("region", { name: "Tumor type" })).toBeTruthy();
    expect(sent(GET)).toHaveLength(2);
  });
});

describe("figures", () => {
  const plain = (value: number) => ({ value, count: null, total: null });

  it("are written the way each kind is usually read", () => {
    expect(metricText("balanced_accuracy", plain(0.9857))).toBe("98.6%");
    expect(metricText("mistakes_caught", { value: 0.9664, count: 863, total: 893 })).toBe("96.6% (863 of 893)");
    expect(metricText("dice", plain(0.8693))).toBe("0.869");
    expect(metricText("ece", plain(0.0119))).toBe("0.0119");
    expect(metricText("median_seconds", plain(32.3))).toBe("32.3 s");
  });

  it("keep the recorded day whatever the time zone", () => {
    expect(dayText("2026-12-15")).toBe("15 Dec 2026");
  });
});
