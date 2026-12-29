import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeApi } from "@/lib/testing/fake-client";

import { createIdleClock, HELD_IDLE_MS, holdSession, LAST_ACTIVITY_KEY, WARN_AFTER_MS } from "./idle";
import { IdleWatch } from "./idle-watch";
import { SessionProvider, useSession } from "./session-provider";

const MINUTE = 60_000;

describe("the idle clock (D251)", () => {
  function memory() {
    const values = new Map<string, string>();
    return {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => void values.set(key, value),
    };
  }

  it("shares the last activity between tabs", () => {
    let now = 1_000_000;
    const storage = memory();
    const one = createIdleClock(storage, () => now);
    const two = createIdleClock(storage, () => now);
    now += 20 * MINUTE;
    expect(one.active()).toBe(true);
    now += 5 * MINUTE;
    expect(two.idleFor()).toBe(5 * MINUTE);
  });

  it("counts nothing but an answer once the warning is up", () => {
    let now = 1_000_000;
    const clock = createIdleClock(memory(), () => now);
    now += WARN_AFTER_MS;
    expect(clock.active()).toBe(false);
    expect(clock.idleFor()).toBe(WARN_AFTER_MS);
    clock.stay();
    expect(clock.idleFor()).toBe(0);
  });

  it("does not trust a time in the future, and works without storage", () => {
    let now = 1_000_000;
    const storage = memory();
    storage.setItem(LAST_ACTIVITY_KEY, String(now + 600 * MINUTE));
    expect(createIdleClock(storage, () => now).idleFor()).toBe(0);
    const alone = createIdleClock(undefined, () => now);
    now += 3 * MINUTE;
    expect(alone.idleFor()).toBe(3 * MINUTE);
  });

  it("while held, stays short of the warning, and leaves time for it afterwards", () => {
    let now = 1_000_000;
    const clock = createIdleClock(memory(), () => now);
    now += 90 * MINUTE;
    clock.hold();
    expect(clock.idleFor()).toBe(HELD_IDLE_MS);
  });
});

describe("the watch on the page", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  function Reason() {
    const { status, reason } = useSession();
    return <p data-testid="state">{`${status} ${reason ?? ""}`}</p>;
  }

  async function open(logout: () => unknown = () => undefined) {
    const api = fakeApi({
      "GET /auth/me": () => ({ id: "u1", email: "clinician@example.com", role: "clinician" }),
      "POST /auth/activity": () => undefined,
      "POST /auth/logout": logout,
    });
    render(
      <SessionProvider client={api.client}>
        <IdleWatch />
        <Reason />
      </SessionProvider>,
    );
    await pass(0);
    return api;
  }
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const state = () => screen.getByTestId("state").textContent;

  it("warns at 28 minutes and signs out on the server at 30", async () => {
    const api = await open();
    await pass(28 * MINUTE - 1000);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await pass(1000);
    expect(screen.getByRole("alertdialog", { name: "You'll be signed out in 2 minutes" })).toBeTruthy();
    fireEvent.keyDown(window, { key: "a" }); // not an answer
    await pass(MINUTE);
    expect(screen.getByRole("alertdialog", { name: "You'll be signed out in 1 minute" })).toBeTruthy();
    expect(api.sent("POST /auth/logout")).toHaveLength(0);
    await pass(MINUTE);
    expect(api.sent("POST /auth/logout")).toHaveLength(1);
    expect(state()).toBe("signed_out idle");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("Stay signed in tells the server and starts the 30 minutes again", async () => {
    const api = await open();
    await pass(29 * MINUTE);
    const before = api.sent("POST /auth/activity").length;
    fireEvent.click(screen.getByRole("button", { name: "Stay signed in" }));
    expect(api.sent("POST /auth/activity")).toHaveLength(before + 1);
    await pass(27 * MINUTE);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(state()).toBe("signed_in ");
  });

  it("real activity counts, and reaches the server at most once a minute", async () => {
    const api = await open();
    for (let i = 0; i < 40; i += 1) {
      await pass(MINUTE / 2);
      fireEvent.keyDown(window, { key: "a" });
    }
    await pass(27 * MINUTE);
    expect(state()).toBe("signed_in ");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(api.sent("POST /auth/activity").length).toBeLessThanOrEqual(21);
  });

  it("a mouse that lies still does not count", async () => {
    await open();
    const move = () =>
      window.dispatchEvent(new MouseEvent("pointermove", { screenX: 10, screenY: 10 }));
    for (let i = 0; i < 28; i += 1) {
      act(() => void move());
      await pass(MINUTE);
    }
    expect(screen.getByRole("alertdialog")).toBeTruthy();
  });

  it("the first touch after a long sleep signs out instead of counting", async () => {
    const api = await open();
    vi.setSystemTime(Date.now() + 45 * MINUTE); // no timer ran meanwhile
    fireEvent.keyDown(window, { key: "a" });
    await pass(0);
    expect(api.sent("POST /auth/logout")).toHaveLength(1);
    expect(state()).toBe("signed_out idle");
  });

  it("signs the page out also when the server cannot be told", async () => {
    await open(() => {
      throw new Error("no network");
    });
    await pass(30 * MINUTE);
    expect(state()).toBe("signed_out idle");
  });

  it("an upload may finish first; then the warning comes", async () => {
    const api = await open();
    const release = holdSession();
    await pass(45 * MINUTE);
    expect(state()).toBe("signed_in ");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(api.sent("POST /auth/activity").length).toBeGreaterThan(40); // the server knows
    release();
    await pass(4 * MINUTE);
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    await pass(2 * MINUTE);
    expect(state()).toBe("signed_out idle");
  });
});
