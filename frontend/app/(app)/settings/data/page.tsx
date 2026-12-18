import type { Metadata } from "next";

import { YourData } from "./your-data";

export const metadata: Metadata = { title: "Your data" };

export default function YourDataPage() {
  return <YourData />;
}
