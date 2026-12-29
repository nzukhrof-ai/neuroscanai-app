"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { authApi } from "@/lib/api/auth";

import {
  createIdleClock,
  holdSession,
  IDLE_LIMIT_MS,
  isHeld,
  REPORT_EVERY_MS,
  WARN_AFTER_MS,
  type IdleClock,
} from "./idle";
import { useSession } from "./session-provider";

/** Not signed out while `active` is true: an upload would be cancelled (D251). */
export function useHoldSession(active: boolean): void {
  useEffect(() => (active ? holdSession() : undefined), [active]);
}

function sharedStorage(): Storage | undefined {
  try {
    return window.localStorage;
  } catch {
    return undefined;
  }
}

/** On every page of a signed-in user: warns at 28 minutes without activity and signs out at 30 (D251). */
export function IdleWatch() {
  const { client, signOutIdle } = useSession();
  const [msLeft, setMsLeft] = useState<number | null>(null);
  const clock = useRef<IdleClock | null>(null);
  const reported = useRef(0);

  const report = useCallback(() => {
    if (Date.now() - reported.current < REPORT_EVERY_MS) return;
    reported.current = Date.now();
    authApi(client).reportActivity().catch(() => undefined); // the next minute tries again
  }, [client]);

  useEffect(() => {
    const idle = (clock.current = createIdleClock(sharedStorage()));
    let over = false;
    let pointer = "";
    let lastEvent = 0;

    const check = () => {
      if (over) return;
      if (isHeld()) {
        idle.hold();
        report();
      }
      const quiet = idle.idleFor();
      if (quiet >= IDLE_LIMIT_MS) {
        over = true;
        setMsLeft(null);
        void signOutIdle();
      } else {
        setMsLeft(quiet >= WARN_AFTER_MS ? IDLE_LIMIT_MS - quiet : null);
      }
    };
    const onActivity = (event: Event) => {
      if (event.type === "pointermove") {
        // Browsers also send a move when the page changes under a mouse that lies still.
        const { screenX, screenY } = event as PointerEvent;
        const at = `${screenX},${screenY}`;
        const moved = pointer !== "" && at !== pointer;
        pointer = at;
        if (!moved) return;
      }
      const now = Date.now();
      if (now - lastEvent < 1000) return;
      lastEvent = now;
      // After a laptop's sleep the first movement comes before the timer: too late counts as too late.
      if (idle.active()) report();
      else check();
    };

    idle.stay(); // opening a page is something the user did
    report();
    const timer = setInterval(check, 1000);
    const events = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "touchmove"];
    for (const name of events) window.addEventListener(name, onActivity, { capture: true, passive: true });
    document.addEventListener("visibilitychange", check);
    return () => {
      over = true;
      clearInterval(timer);
      for (const name of events) window.removeEventListener(name, onActivity, { capture: true });
      document.removeEventListener("visibilitychange", check);
    };
  }, [report, signOutIdle]);

  function stay() {
    clock.current?.stay();
    reported.current = 0;
    report();
    setMsLeft(null);
  }

  const minutes = Math.ceil((msLeft ?? 0) / 60_000);
  return (
    <Dialog open={msLeft !== null} onOpenChange={(open) => (open ? undefined : stay())}>
      <DialogContent role="alertdialog">
        <DialogHeader>
          <DialogTitle>{`You'll be signed out in ${minutes} ${minutes === 1 ? "minute" : "minutes"}`}</DialogTitle>
          <DialogDescription>
            Nothing was done here for a while. A running analysis goes on, and its result will be in History.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button autoFocus onClick={stay}>
            Stay signed in
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
