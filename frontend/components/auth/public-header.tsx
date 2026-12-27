import Link from "next/link";

import { ThemeSwitch } from "@/components/theme-switch";

/** The top of the pages before sign-in and the privacy notice: the product name and the theme choice. */
export function PublicHeader() {
  return (
    <header className="flex items-center justify-between gap-3">
      <Link href="/sign-in" className="text-title font-semibold tracking-tight text-text">
        NeuroScanAI
      </Link>
      <ThemeSwitch small />
    </header>
  );
}
