import type { Metadata } from "next";
import { Suspense } from "react";

import { TrailPage } from "./trail-page";

export const metadata: Metadata = { title: "Report trail" };

export default function ReportTrailPage() {
  return (
    <Suspense>
      <TrailPage />
    </Suspense>
  );
}
