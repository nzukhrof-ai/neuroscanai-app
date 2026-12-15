import type { Metadata } from "next";

import { AnalysisResult } from "./analysis-result";

export const metadata: Metadata = { title: "Analysis result" };

export default async function AnalysisPage({ params }: PageProps<"/analyses/[id]">) {
  const { id } = await params;
  return <AnalysisResult key={id} id={id} />;
}
