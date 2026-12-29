// Signing out after 30 minutes without activity (D251): the clock, without anything on screen.
//
// Activity is mouse, keyboard and touch only. Requests the page makes by itself (asking whether an analysis is
// done, renewing the session) never count. The time of the last activity is shared by all tabs (localStorage;
// a time, nothing else), so working in one tab keeps the others signed in.

export const IDLE_LIMIT_MS = 30 * 60_000;
export const WARN_AFTER_MS = 28 * 60_000;
/** The server hears about activity at most this often. Its own limit is 32 minutes. */
export const REPORT_EVERY_MS = 60_000;
/** While an upload runs, the page counts as idle for this long at most: afterwards the user still gets the warning. */
export const HELD_IDLE_MS = 25 * 60_000;
export const LAST_ACTIVITY_KEY = "ns-last-activity";

export interface IdleClock {
  /** The user did something. True when it counted: not while the warning waits for an answer, nor after the limit. */
  active(): boolean;
  /** "Stay signed in", or a page that was just opened. Always counts, except after the limit. */
  stay(): void;
  /** An upload is running: do not sign out now. */
  hold(): void;
  /** Milliseconds since the last activity in any tab. */
  idleFor(): number;
}

export function createIdleClock(
  storage: Pick<Storage, "getItem" | "setItem"> | undefined,
  now: () => number = Date.now,
): IdleClock {
  let inTab = now();

  function last(): number {
    let shared = 0;
    try {
      shared = Number(storage?.getItem(LAST_ACTIVITY_KEY) ?? 0) || 0;
    } catch {
      // storage blocked: this tab's own time still works
    }
    // A time in the future (the computer's clock was set back) must not keep the session for hours.
    return Math.min(Math.max(shared, inTab), now());
  }
  function set(at: number): void {
    inTab = at;
    try {
      storage?.setItem(LAST_ACTIVITY_KEY, String(at));
    } catch {
      // ignore
    }
  }
  const idleFor = () => now() - last();

  return {
    idleFor,
    active() {
      if (idleFor() >= WARN_AFTER_MS) return false;
      set(now());
      return true;
    },
    stay: () => set(now()),
    hold: () => set(Math.max(last(), now() - HELD_IDLE_MS)),
  };
}

let holds = 0;

/** Keeps the session while something runs that signing out would break. Returns the end of it. */
export function holdSession(): () => void {
  holds += 1;
  let ended = false;
  return () => {
    if (!ended) holds -= 1;
    ended = true;
  };
}

export const isHeld = () => holds > 0;
