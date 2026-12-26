"use client";

import { Menu, X } from "lucide-react";
import { usePathname } from "next/navigation";
import { Dialog as DialogPrimitive } from "radix-ui";
import { useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { Theme } from "@/lib/theme";

import { Breadcrumb } from "./breadcrumb";
import { HeaderSlotsContext } from "./page-header";
import { SidebarNav } from "./sidebar-nav";
import { UserMenu } from "./user-menu";

export const DISCLAIMER =
  "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";

/**
 * The frame around every signed-in page (DESIGN.md): navy sidebar on the left; white top bar with
 * the page's title, its main action (both from PageHeader) and the account menu; the page; and the
 * medical disclaimer at the bottom. Below 768px the sidebar becomes a drawer opened from the top bar.
 */
export function AppShell({ initialTheme, children }: { initialTheme: Theme; children: ReactNode }) {
  const pathname = usePathname();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [title, setTitle] = useState<HTMLElement | null>(null);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ title, actions }), [title, actions]);

  return (
    <div className="flex min-h-dvh">
      <a
        href="#main"
        className="sr-only z-50 rounded-sm bg-surface px-3 py-2 text-sm focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:shadow-float"
      >
        Skip to content
      </a>

      {/* The column is as tall as the page; the navigation in it stays in view while scrolling. */}
      <aside data-sidebar className="hidden w-56 shrink-0 border-r border-sidebar-border bg-sidebar md:block">
        <div className="sticky top-0 h-dvh">
          <SidebarNav pathname={pathname} />
        </div>
      </aside>

      <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/40 md:hidden" />
          <DialogPrimitive.Content
            data-sidebar
            className="fixed inset-y-0 left-0 z-50 w-64 border-r border-sidebar-border bg-sidebar shadow-float md:hidden"
          >
            <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
            <DialogPrimitive.Description className="sr-only">Pages of NeuroScanAI</DialogPrimitive.Description>
            <SidebarNav pathname={pathname} onNavigate={() => setDrawerOpen(false)} />
            <DialogPrimitive.Close
              className="absolute top-4 right-3 rounded-sm p-1 text-sidebar-text hover:bg-sidebar-hover hover:text-sidebar-on-active"
              aria-label="Close navigation"
            >
              <X className="size-4" aria-hidden="true" />
            </DialogPrimitive.Close>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* On a phone the actions get a row of their own under the title. */}
        <header className="sticky top-0 z-30 flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 border-b border-border bg-surface px-4 md:h-14 md:flex-nowrap md:px-6">
          <Button
            variant="ghost"
            size="icon"
            className="-ml-2 md:hidden"
            aria-label="Open navigation"
            onClick={() => setDrawerOpen(true)}
          >
            <Menu aria-hidden="true" />
          </Button>
          <div className="flex min-h-14 min-w-0 flex-1 flex-col justify-center">
            <Breadcrumb pathname={pathname} />
            <div ref={setTitle} />
          </div>
          <div
            ref={setActions}
            className="order-last flex w-full flex-wrap gap-2 pb-3 empty:hidden md:order-none md:w-auto md:flex-nowrap md:pb-0"
          />
          <UserMenu initialTheme={initialTheme} />
        </header>

        <main id="main" tabIndex={-1} className="flex flex-1 flex-col px-6 py-6 outline-none">
          <HeaderSlotsContext.Provider value={slots}>{children}</HeaderSlotsContext.Provider>
        </main>

        <footer className="border-t border-border px-6 py-3 text-xs text-subtle">{DISCLAIMER}</footer>
      </div>
    </div>
  );
}
