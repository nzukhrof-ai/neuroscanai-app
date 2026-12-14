import Link from "next/link";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { GoogleButton } from "@/components/auth/google-button";
import { Alert, AlertDescription } from "@/components/ui/alert";

/** The step after Google has expired, was used, or cannot be read: offer to start again. */
export function GoogleStepEnded({ title, message }: { title: string; message: string }) {
  return (
    <AuthCard
      title={title}
      footer={
        <Link href="/sign-in" className={textLink}>
          Back to sign in
        </Link>
      }
    >
      <div className="grid gap-4">
        <Alert tone="error">
          <AlertDescription className="text-text">{message}</AlertDescription>
        </Alert>
        <GoogleButton />
      </div>
    </AuthCard>
  );
}
