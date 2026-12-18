import type { Metadata } from "next";
import { Suspense } from "react";

import { HistoryList } from "./history-list";

export const metadata: Metadata = { title: "History" };

export default function HistoryPage() {
  return (
    // useSearchParams (the filters in the address) needs a Suspense boundary.
    <Suspense>
      <HistoryList />
    </Suspense>
  );
}
