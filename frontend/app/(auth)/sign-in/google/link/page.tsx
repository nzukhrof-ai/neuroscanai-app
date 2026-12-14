import type { Metadata } from "next";

import { RedirectWhenSignedIn } from "@/lib/session/guards";

import { GoogleLinkForm } from "./link-form";

export const metadata: Metadata = { title: "Link your Google account" };

// Google's callback sends the browser here when an account with that email already exists.
export default function GoogleLinkPage() {
  return (
    <RedirectWhenSignedIn>
      <GoogleLinkForm />
    </RedirectWhenSignedIn>
  );
}
