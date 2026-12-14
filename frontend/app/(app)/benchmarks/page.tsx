import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/placeholder-page";

export const metadata: Metadata = { title: "Benchmarks" };

export default function BenchmarksPage() {
  return (
    <PlaceholderPage
      title="Benchmarks"
      text="Model accuracy figures arrive in milestone M7, once the trained models are measured."
    />
  );
}
