import Link from "next/link";
import type { ReactNode } from "react";

// Sign-in, sign-up, email-link and privacy pages: a centred column on the plain page background,
// the product name as a text logo (DESIGN.md). No app frame: these are for signed-out visitors.
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col items-center px-4 py-12 sm:py-20">
      <Link href="/sign-in" className="mb-8 text-base font-semibold tracking-tight text-text">
        NeuroScanAI
      </Link>
      <main id="main" className="w-full">
        {children}
      </main>
      <footer className="mt-auto pt-12 text-xs text-subtle">
        <Link href="/privacy" className="hover:text-text hover:underline">
          Privacy notice
        </Link>
      </footer>
    </div>
  );
}
