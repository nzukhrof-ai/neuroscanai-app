import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/placeholder-page";

export const metadata: Metadata = { title: "New analysis" };

export default function NewAnalysisPage() {
  return (
    <PlaceholderPage
      title="New analysis"
      text="Uploading a scan for analysis will be available here."
    />
  );
}
