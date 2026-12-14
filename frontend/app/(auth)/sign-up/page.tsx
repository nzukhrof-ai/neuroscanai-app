import type { Metadata } from "next";

import { RedirectWhenSignedIn } from "@/lib/session/guards";

import { SignUpForm } from "./sign-up-form";

export const metadata: Metadata = { title: "Create an account" };

export default function SignUpPage() {
  return (
    <RedirectWhenSignedIn>
      <SignUpForm />
    </RedirectWhenSignedIn>
  );
}
