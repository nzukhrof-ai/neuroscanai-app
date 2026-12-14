import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/placeholder-page";

export const metadata: Metadata = { title: "New analysis" };

export default function NewAnalysisPage() {
  return (
    <PlaceholderPage
      title="New analysis"
      text="Uploading a scan arrives in milestone M5, together with the results viewer."
    />
  );
}
