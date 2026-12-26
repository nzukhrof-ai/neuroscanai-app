import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SeriesItem, SeriesList } from "@/lib/api/scans";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { SeriesPicker } from "./series-picker";

const ID = "00000000-0000-4000-8000-0000000000aa";
const CALL = `/scans/${ID}/series`;
const one = (number: number, changes: Partial<SeriesItem> = {}): SeriesItem => ({
  number,
  description: `AX ${number}`,
  modality: "MR",
  images: 24,
  date: "2026-12-20",
  roles: ["t1c", "t2"],
  problem: null,
  has_preview: false,
  ...changes,
});
const LIST: SeriesList = {
  choose: ["t1c", "t2"],
  series: [one(1), one(2), one(3, { roles: [], problem: "Not an MRI series", modality: "CT", images: 1, date: null })],
  expires_at: "2026-12-15T10:45:00Z",
};

async function open(handlers: Record<string, Handler> = {}, list = LIST) {
  const onChosen = vi.fn();
  const api = fakeApi({ [`GET ${CALL}`]: () => list, [`POST ${CALL}`]: () => ({}), ...handlers });
  render(
    <SeriesPicker client={api.client} id={ID} onChosen={onChosen}>
      <button>Delete scan</button>
    </SeriesPicker>,
  );
  await screen.findByRole("list", { name: "Series" });
  return { ...api, onChosen };
}
const seriesButton = (name: string) => screen.getByRole("button", { name });
const go = () => screen.getByRole<HTMLButtonElement>("button", { name: /^Continue with/ });
const pressed = (name: string) => seriesButton(name).getAttribute("aria-pressed");

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:made-up");
  URL.revokeObjectURL = vi.fn();
});
afterEach(cleanup);

describe("SeriesPicker (D227)", () => {
  it("shows what each series is, and why one cannot be used", async () => {
    await open();
    const rows = screen.getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getByText("MR, 24 images, 20 Dec 2026")).toBeDefined();
    expect(within(rows[2]!).getByText("CT, 1 image")).toBeDefined();
    expect(within(rows[2]!).getByText("Cannot be analysed: Not an MRI series")).toBeDefined();
    expect(within(rows[2]!).queryByRole("button")).toBeNull();
    expect(screen.getByText(/This upload holds 3 series\. Pick the T1C and the T2 to analyse\./)).toBeDefined();
    expect(screen.getByText(/The other series are deleted as soon as you continue\./)).toBeDefined();
    expect(seriesButton("Delete scan")).toBeDefined();
  });

  it("needs one series for each, never the same one twice", async () => {
    const { sent, onChosen } = await open();
    expect(go().disabled).toBe(true);
    fireEvent.click(seriesButton("Use AX 1 as T1C"));
    expect([pressed("Use AX 1 as T1C"), go().disabled]).toEqual(["true", true]);
    fireEvent.click(seriesButton("Use AX 1 as T2")); // moves it
    expect([pressed("Use AX 1 as T1C"), pressed("Use AX 1 as T2")]).toEqual(["false", "true"]);
    fireEvent.click(seriesButton("Use AX 2 as T1C"));
    fireEvent.click(go());
    await waitFor(() => expect(onChosen).toHaveBeenCalledOnce());
    expect(sent(`POST ${CALL}`)[0]!.body).toEqual({ t1c: 2, t2: 1 });
  });

  it("keeps the choice when it is refused, so another can be made", async () => {
    const words = "These two series are on different grids. Choose a T1C and T2 from the same examination.";
    const { onChosen } = await open({ [`POST ${CALL}`]: refuse(409, words) });
    fireEvent.click(seriesButton("Use AX 1 as T1C"));
    fireEvent.click(seriesButton("Use AX 2 as T2"));
    fireEvent.click(go());
    expect((await screen.findByRole("alert")).textContent).toBe(words);
    expect(onChosen).not.toHaveBeenCalled();
    expect([pressed("Use AX 1 as T1C"), go().disabled]).toEqual(["true", false]);
    fireEvent.click(seriesButton("Use AX 1 as T1C"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks only for what is missing", async () => {
    const list = { ...LIST, choose: ["t1c" as const], series: [one(1, { roles: ["t1c"] }), one(2, { roles: ["t1c"] })] };
    const { sent } = await open({}, list);
    expect(screen.queryByRole("button", { name: /as T2/ })).toBeNull();
    fireEvent.click(seriesButton("Use AX 2 as T1C"));
    fireEvent.click(seriesButton("Continue with this series"));
    await waitFor(() => expect(sent(`POST ${CALL}`)[0]!.body).toEqual({ t1c: 2 }));
  });

  it("says when there is no description, and shows it as text only", async () => {
    await open({}, { ...LIST, series: [one(1, { description: null }), one(2, { description: "<b>x</b>" })] });
    expect(screen.getByText("Series 1, no description")).toBeDefined();
    expect(screen.getByText("<b>x</b>")).toBeDefined();
  });

  it("shows the picture of the middle slice, and works without it", async () => {
    const list = { ...LIST, series: [one(1, { has_preview: true }), one(2, { has_preview: true })] };
    await open({ [`GET ${CALL}/1/preview`]: () => new ArrayBuffer(8), [`GET ${CALL}/2/preview`]: refuse(404, "None.") }, list);
    expect((await screen.findByRole("img", { name: "Middle slice of AX 1" })).getAttribute("src")).toBe("blob:made-up");
    await act(async () => {});
    expect(screen.getAllByRole("img")).toHaveLength(1);
    cleanup();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:made-up");
  });

  it("can try again when the list does not load", async () => {
    let first = true;
    const api = fakeApi({
      [`GET ${CALL}`]: (body) => {
        if (!first) return LIST;
        first = false;
        return refuse(500, "Something went wrong.")(body);
      },
    });
    render(<SeriesPicker client={api.client} id={ID} onChosen={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toBe("Something went wrong.");
    fireEvent.click(seriesButton("Try again"));
    expect(await screen.findByRole("list", { name: "Series" })).toBeDefined();
  });
});
