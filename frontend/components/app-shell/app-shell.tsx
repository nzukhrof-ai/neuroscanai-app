"use client";

import { Menu, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Dialog as DialogPrimitive } from "radix-ui";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { Theme } from "@/lib/theme";
import { ThemeChoiceProvider } from "@/lib/theme-choice";

import { Breadcrumb } from "./breadcrumb";
import { MainNav } from "./main-nav";
import { HeaderSlotsContext } from "./page-header";
import { UserMenu } from "./user-menu";

export const DISCLAIMER =
  "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";

/** Tailwind's "lg": from here on the menu stands in the bar, on one line for every role. */
const WIDE = 1024;

/**
 * The frame around every signed-in page (DESIGN.md): a sticky top bar with the product name, the
 * centred menu and the account menu; under it the page's title and main action (both from
 * PageHeader), which scroll away with the page; and the medical disclaimer at the bottom. Below
 * 1024px a button opens the menu as a panel.
 */
export function AppShell({ initialTheme, children }: { initialTheme: Theme; children: ReactNode }) {
  const pathname = usePathname();
  const [menuOpen, setMenuOpen] = useState(false);
  const [title, setTitle] = useState<HTMLElement | null>(null);
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ title, actions }), [title, actions]);

  // A turned tablet or a wider window has the menu in the bar: an open panel would be hidden, but
  // still hold the page.
  useEffect(() => {
    if (!menuOpen) return;
    const closeWhenWide = () => {
      if (window.innerWidth >= WIDE) setMenuOpen(false);
    };
    window.addEventListener("resize", closeWhenWide);
    return () => window.removeEventListener("resize", closeWhenWide);
  }, [menuOpen]);

  return (
    <ThemeChoiceProvider initial={initialTheme}>
      <div className="flex min-h-dvh flex-col">
        <a
          href="#main"
          className="sr-only z-50 rounded-sm bg-surface px-3 py-2 text-sm focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:shadow-float"
        >
          Skip to content
        </a>

        <DialogPrimitive.Root open={menuOpen} onOpenChange={setMenuOpen}>
          {/* The page's own colour, so the bar does not show, but text scrolling under it does not either. */}
          <header data-top-bar className="sticky top-0 z-30 grid h-(--bar-height) shrink-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-4 bg-page px-4 md:px-6 lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
            <div className="flex items-center gap-1">
              <DialogPrimitive.Trigger asChild>
                <Button variant="ghost" size="icon" className="-ml-2 lg:hidden" aria-label="Open navigation">
                  <Menu aria-hidden="true" />
                </Button>
              </DialogPrimitive.Trigger>
              <Link href="/" className="text-base font-semibold tracking-tight text-text">
                NeuroScanAI
              </Link>
            </div>
            <div className="hidden lg:block">
              <MainNav layout="bar" pathname={pathname} />
            </div>
            <div className="flex min-w-0 justify-end">
              <UserMenu />
            </div>
          </header>

          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/40 lg:hidden" />
            <DialogPrimitive.Content className="fixed inset-x-3 top-2 z-50 max-h-[calc(100dvh-1rem)] overflow-y-auto rounded-lg border border-border bg-surface p-3 shadow-float sm:right-auto sm:w-80 lg:hidden">
              <div className="mb-2 flex h-8 items-center justify-between pl-3.5">
                <DialogPrimitive.Title className="text-sm font-medium text-text">Navigation</DialogPrimitive.Title>
                <DialogPrimitive.Close asChild>
                  <Button variant="ghost" size="icon" aria-label="Close navigation">
                    <X aria-hidden="true" />
                  </Button>
                </DialogPrimitive.Close>
              </div>
              <DialogPrimitive.Description className="sr-only">Pages of NeuroScanAI</DialogPrimitive.Description>
              <MainNav layout="panel" pathname={pathname} onNavigate={() => setMenuOpen(false)} />
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>

        <main id="main" tabIndex={-1} className="flex flex-1 flex-col px-6 pt-3 pb-6 outline-none">
          {/* On a phone the actions get a row of their own under the title. */}
          <div className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-3">
            <div className="min-w-0 flex-1 basis-60">
              <Breadcrumb pathname={pathname} />
              <div ref={setTitle} />
            </div>
            <div ref={setActions} className="flex max-w-full min-w-0 flex-wrap gap-2 empty:hidden" />
          </div>
          <HeaderSlotsContext.Provider value={slots}>{children}</HeaderSlotsContext.Provider>
        </main>

        <footer className="px-6 py-4 text-xs text-subtle">{DISCLAIMER}</footer>
      </div>
    </ThemeChoiceProvider>
  );
}
