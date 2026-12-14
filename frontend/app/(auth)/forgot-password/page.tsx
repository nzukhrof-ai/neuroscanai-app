import type { Metadata } from "next";

import { ForgotPasswordForm } from "./forgot-password-form";

export const metadata: Metadata = { title: "Reset your password" };

// Not behind RedirectWhenSignedIn: someone signed in may still want a reset link.
export default function ForgotPasswordPage() {
  return <ForgotPasswordForm />;
}
