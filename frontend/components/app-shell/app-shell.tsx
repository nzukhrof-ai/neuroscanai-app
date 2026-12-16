"use client";

import { Menu, X } from "lucide-react";
import { usePathname } from "next/navigation";
import { Dialog as DialogPrimitive } from "radix-ui";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { Theme } from "@/lib/theme";

import { Breadcrumb } from "./breadcrumb";
import { SidebarNav } from "./sidebar-nav";
import { UserMenu } from "./user-menu";

export const DISCLAIMER =
  "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";

/**
 * The frame around every signed-in page (DESIGN.md): sidebar on the left, top bar with the
 * breadcrumb and the account menu, the page, and the medical disclaimer at the bottom.
 * Below 768px the sidebar becomes a drawer opened from the top bar.
 */
export function AppShell({ initialTheme, children }: { initialTheme: Theme; children: ReactNode }) {
  const pathname = usePathname();
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <div className="flex min-h-dvh">
      <a
        href="#main"
        className="sr-only z-50 rounded-sm bg-surface px-3 py-2 text-sm focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:shadow-float"
      >
        Skip to content
      </a>

      {/* The column is as tall as the page; the navigation in it stays in view while scrolling. */}
      <aside className="hidden w-56 shrink-0 border-r border-border bg-surface md:block">
        <div className="sticky top-0 h-dvh">
          <SidebarNav pathname={pathname} />
        </div>
      </aside>

      <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/40 md:hidden" />
          <DialogPrimitive.Content className="fixed inset-y-0 left-0 z-50 w-64 border-r border-border bg-surface shadow-float md:hidden">
            <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
            <DialogPrimitive.Description className="sr-only">Pages of NeuroScanAI</DialogPrimitive.Description>
            <SidebarNav pathname={pathname} onNavigate={() => setDrawerOpen(false)} />
            <DialogPrimitive.Close
              className="absolute top-3 right-3 rounded-sm p-1 text-muted hover:bg-surface-hover hover:text-text"
              aria-label="Close navigation"
            >
              <X className="size-4" aria-hidden="true" />
            </DialogPrimitive.Close>
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-12 shrink-0 items-center gap-2 border-b border-border bg-surface px-4">
          <Button
            variant="ghost"
            size="icon"
            className="-ml-2 md:hidden"
            aria-label="Open navigation"
            onClick={() => setDrawerOpen(true)}
          >
            <Menu aria-hidden="true" />
          </Button>
          <Breadcrumb pathname={pathname} />
          <div className="ml-auto min-w-0">
            <UserMenu initialTheme={initialTheme} />
          </div>
        </header>

        <main id="main" tabIndex={-1} className="flex-1 px-6 py-6 outline-none">
          {children}
        </main>

        <footer className="border-t border-border px-6 py-3 text-xs text-subtle">{DISCLAIMER}</footer>
      </div>
    </div>
  );
}
