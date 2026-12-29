import Link from "next/link";
import type { ReactNode } from "react";

import { PublicHeader } from "@/components/auth/public-header";

// The privacy notice and the page about the project: one readable text column on the plain page background, with the product name as a
// text logo and the theme choice above it (DESIGN.md). Open to everyone, so without the app frame.
export default function NoticeLayout({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-168 flex-col px-4 pt-5 pb-12">
      <PublicHeader />
      <main id="main" className="mt-6 w-full">
        {children}
      </main>
      <footer className="mt-auto flex justify-center gap-4 pt-12 text-xs text-subtle">
        <Link href="/about" className="hover:text-text hover:underline">
          About NeuroScanAI
        </Link>
        <Link href="/privacy" className="hover:text-text hover:underline">
          Privacy notice
        </Link>
      </footer>
    </div>
  );
}
