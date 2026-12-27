import type { Metadata } from "next";

import { SettingsView } from "../settings-view";

export const metadata: Metadata = { title: "Settings" };

/** An older address that other pages link to: the Settings page, at this card (D235). */
export default function SecurityPage() {
  return <SettingsView card="security" />;
}
