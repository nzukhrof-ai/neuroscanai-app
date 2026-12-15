"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

// The parts of the Navigation API used here; TypeScript does not know it yet.
interface TraverseEvent extends Event {
  navigationType: string;
  destination: { key: string };
}
interface NavigationApi extends EventTarget {
  traverseTo(key: string): unknown;
}

function navigationApi(): NavigationApi | undefined {
  return (window as unknown as { navigation?: NavigationApi }).navigation;
}

/**
 * While this is on the page, leaving it asks first:
 * - closing or reloading the tab: the browser's own question;
 * - a link inside the app: the dialog below;
 * - Back and Forward: the same dialog, in browsers with the Navigation API. Others just leave.
 * Render it only while there is something to lose.
 */
export function LeaveWarning({
  title,
  description,
  stay,
  leave,
}: {
  title: string;
  description: string;
  stay: string;
  leave: string;
}) {
  const router = useRouter();
  /** Where the user was going, while the dialog is open. */
  const [target, setTarget] = useState<{ href: string } | { key: string } | null>(null);
  const leaving = useRef(false);

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => event.preventDefault();

    const onClick = (event: MouseEvent) => {
      const newTab = event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey;
      if (newTab || !(event.target instanceof Element)) return;
      const link = event.target.closest<HTMLAnchorElement>("a[href]");
      if (!link || (link.target && link.target !== "_self") || link.hasAttribute("download")) return;
      const url = new URL(link.href);
      if (url.origin !== window.location.origin) return; // a full page load: beforeunload asks
      if (url.pathname === window.location.pathname && url.hash) return; // "Skip to content"
      event.preventDefault(); // Next.js links do nothing when the click is already handled
      setTarget({ href: `${url.pathname}${url.search}${url.hash}` });
    };

    const navigation = navigationApi();
    const onNavigate = (event: Event) => {
      const { navigationType, destination } = event as TraverseEvent;
      if (leaving.current || navigationType !== "traverse" || !event.cancelable) return;
      event.preventDefault();
      setTarget({ key: destination.key });
    };

    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("click", onClick, { capture: true });
    navigation?.addEventListener("navigate", onNavigate);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      document.removeEventListener("click", onClick, { capture: true });
      navigation?.removeEventListener("navigate", onNavigate);
    };
  }, []);

  function go() {
    if (!target) return;
    leaving.current = true;
    if ("href" in target) router.push(target.href);
    else navigationApi()?.traverseTo(target.key);
    setTarget(null);
  }

  return (
    <Dialog open={target !== null} onOpenChange={(open) => (open ? undefined : setTarget(null))}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary">{stay}</Button>
          </DialogClose>
          <Button onClick={go}>{leave}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
