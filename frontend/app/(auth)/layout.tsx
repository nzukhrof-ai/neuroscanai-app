import Link from "next/link";
import type { ReactNode } from "react";

import { AuthPicture } from "@/components/auth/auth-picture";
import { PublicHeader } from "@/components/auth/public-header";
import { DISCLAIMER } from "@/lib/disclaimer";

// The pages for signed-out visitors (D235): one card in the middle, with the picture on the left and the
// form on the right; below 1000px only the form. No app frame. The form comes first in the document, so the
// Tab key reaches it before the buttons of the picture. The privacy notice has a layout of its own.
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-128 flex-col gap-6 px-4 py-5 min-[1000px]:max-w-[947px]">
      <PublicHeader />
      <div className="flex flex-1 flex-col justify-center gap-6">
        <div className="grid grid-cols-1 rounded-sheet border border-sheet-border bg-surface shadow-sheet min-[1000px]:min-h-143 min-[1000px]:grid-cols-[52%_minmax(0,1fr)]">
          <main
            id="main"
            className="flex min-w-0 flex-col justify-center p-5.5 [--field-height:46px] min-[640px]:p-7.5 min-[1000px]:order-2 min-[1000px]:px-11.5"
          >
            {children}
          </main>
          <AuthPicture className="hidden min-[1000px]:order-1 min-[1000px]:my-2.5 min-[1000px]:ml-2.5 min-[1000px]:flex" />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-13">
          <footer className="text-subtle">{DISCLAIMER}</footer>
          <Link href="/privacy" className="text-accent-text hover:underline">
            Privacy notice
          </Link>
        </div>
      </div>
    </div>
  );
}
