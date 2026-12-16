import type { Metadata } from "next";

import { ReportView } from "./report-view";

export const metadata: Metadata = { title: "Report" };

export default async function ReportPage({ params }: PageProps<"/analyses/[id]/report">) {
  const { id } = await params;
  return <ReportView key={id} id={id} />;
}
