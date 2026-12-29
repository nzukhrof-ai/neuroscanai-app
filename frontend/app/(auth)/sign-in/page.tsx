import type { Metadata } from "next";

import { RedirectWhenSignedIn } from "@/lib/session/guards";

import { SignInForm } from "./sign-in-form";

export const metadata: Metadata = { title: "Sign in" };

function first(value: string | string[] | undefined): string | null {
  return (Array.isArray(value) ? value[0] : value) ?? null;
}

export default async function SignInPage({ searchParams }: PageProps<"/sign-in">) {
  const params = await searchParams;
  return (
    <RedirectWhenSignedIn>
      <SignInForm
        next={first(params.next)}
        sessionEnded={first(params.reason) === "session_ended"}
        idle={first(params.reason) === "idle"}
        accountDeleted={first(params.reason) === "account_deleted"}
        googleError={first(params.error)}
      />
    </RedirectWhenSignedIn>
  );
}
