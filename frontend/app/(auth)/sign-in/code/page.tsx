import type { Metadata } from "next";

import { RedirectWhenSignedIn } from "@/lib/session/guards";

import { CodeForm } from "./code-form";

export const metadata: Metadata = { title: "Enter your code" };

// Reached after the password step, or after Google for an account with two-factor on.
export default function CodeStepPage() {
  return (
    <RedirectWhenSignedIn>
      <CodeForm />
    </RedirectWhenSignedIn>
  );
}
