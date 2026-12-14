import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/placeholder-page";

export const metadata: Metadata = { title: "Benchmarks" };

export default function BenchmarksPage() {
  return (
    <PlaceholderPage
      title="Benchmarks"
      text="Accuracy figures for the analysis models will appear here."
    />
  );
}
