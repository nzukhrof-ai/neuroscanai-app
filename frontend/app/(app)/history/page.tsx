import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/placeholder-page";

export const metadata: Metadata = { title: "History" };

export default function HistoryPage() {
  return (
    <PlaceholderPage title="History" text="Your past analyses will appear here." />
  );
}
