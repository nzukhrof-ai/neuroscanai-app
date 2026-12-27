import Link from "next/link";
import type { ReactNode } from "react";

import { AuthPicture } from "@/components/auth/auth-picture";
import { DISCLAIMER } from "@/lib/disclaimer";

// The pages for signed-out visitors (D235): the picture on the left, the form on the right; below 1000px
// only the form. No app frame. The form comes first in the document, so the Tab key reaches it before the
// buttons of the picture. The privacy notice has a layout of its own.
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col gap-6 px-4 py-5 sm:px-7">
      <header>
        <Link href="/sign-in" className="text-title font-semibold tracking-tight text-text">
          NeuroScanAI
        </Link>
      </header>
      <div className="grid flex-1 grid-cols-1 gap-7 min-[1000px]:grid-cols-[minmax(0,1.18fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col items-center justify-center gap-5 [--field-height:46px] min-[1000px]:order-2">
          <main id="main" className="w-full">
            {children}
          </main>
          <Link href="/privacy" className="text-sm text-accent-text hover:underline">
            Privacy notice
          </Link>
        </div>
        <AuthPicture className="hidden min-[1000px]:order-1 min-[1000px]:flex" />
      </div>
      <footer className="text-13 text-subtle">{DISCLAIMER}</footer>
    </div>
  );
}
