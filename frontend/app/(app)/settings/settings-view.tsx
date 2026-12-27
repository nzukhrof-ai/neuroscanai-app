"use client";

import { useEffect } from "react";

import { PageHeader } from "@/components/app-shell/page-header";

import { CARDS, type SettingsCard } from "./cards";
import { YourData } from "./data/your-data";
import { Profile } from "./profile/profile";
import { SecuritySettings } from "./security/security-settings";
import { ThemeCard } from "./theme-card";

/**
 * All settings on one page (D235). `card`: the one an older address (/settings/security) leads to. It, or
 * the card named after "#", is brought into view and gets the keyboard focus.
 */
export function SettingsView({ card }: { card?: SettingsCard }) {
  useEffect(() => {
    const named = window.location.hash.slice(1);
    const id = Object.values<string>(CARDS).includes(named) ? named : card && CARDS[card];
    const target = id ? document.getElementById(id) : null;
    target?.scrollIntoView?.({ block: "start" });
    target?.focus({ preventScroll: true });
  }, [card]);

  return (
    // The last card of each column takes the rest, so both end at the same height.
    <div className="grid grid-cols-1 gap-4 [--field-height:44px] lg:grid-cols-2">
      <PageHeader title="Settings" large note="Security, and your data" />
      <div className="flex min-w-0 flex-col gap-4">
        <Profile />
        <SecuritySettings />
        <ThemeCard className="flex-1" />
      </div>
      <div className="flex min-w-0 flex-col gap-4">
        <YourData />
      </div>
    </div>
  );
}
