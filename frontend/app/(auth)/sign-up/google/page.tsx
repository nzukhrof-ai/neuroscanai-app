import type { Metadata } from "next";

import { RedirectWhenSignedIn } from "@/lib/session/guards";

import { GoogleFinishSignUpForm } from "./finish-sign-up-form";

export const metadata: Metadata = { title: "Finish creating your account" };

// Google's callback sends the browser here when no account has that email yet.
export default function GoogleSignUpPage() {
  return (
    <RedirectWhenSignedIn>
      <GoogleFinishSignUpForm />
    </RedirectWhenSignedIn>
  );
}
