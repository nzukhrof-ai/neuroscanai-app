import type { Metadata } from "next";

import { UploadForm } from "./upload-form";

export const metadata: Metadata = { title: "New analysis" };

export default function NewAnalysisPage() {
  return <UploadForm />;
}
