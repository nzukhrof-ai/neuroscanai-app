"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field, PasswordField } from "@/components/auth/field";
import { PasswordMeter, usePasswordStrength } from "@/components/auth/password-meter";
import { CONSENT_MISSING, ConsentField, RoleField } from "@/components/auth/role-consent";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { SelfServiceRole } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { errorText, rememberPendingEmail } from "@/lib/auth/messages";
import { MIN_LENGTH } from "@/lib/auth/password-strength";
import { useAuthApi } from "@/lib/auth/use-auth-api";

type FieldName = "email" | "password" | "role" | "consent";
type Errors = Partial<Record<FieldName, string>>;

export function SignUpForm() {
  const auth = useAuthApi();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<SelfServiceRole>("clinician");
  const [consent, setConsent] = useState(false);
  const [errors, setErrors] = useState<Errors>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const strength = usePasswordStrength(password, email);

  function check(): Errors {
    const found: Errors = {};
    if (!email.trim()) found.email = "Enter your email address.";
    if (password.normalize("NFKC").length < MIN_LENGTH) {
      found.password = `Use at least ${MIN_LENGTH} characters.`;
    } else if (strength && !strength.acceptable) {
      found.password = "This password is too easy to guess. A longer phrase of unrelated words works well.";
    }
    if (!consent) found.consent = CONSENT_MISSING;
    return found;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = check();
    setErrors(found);
    setProblem(null);
    if (Object.keys(found).length > 0) return;

    setBusy(true);
    try {
      await auth.register({ email: email.trim(), password, role, consent: true });
      rememberPendingEmail(email.trim());
      router.push("/check-email");
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        const fields = error.fieldErrors as Errors;
        const known = (Object.keys(fields) as FieldName[]).filter((name) =>
          ["email", "password", "role", "consent"].includes(name),
        );
        if (known.length > 0) setErrors(fields);
        else setProblem(error.message);
      } else {
        setProblem(errorText(error));
      }
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Create an account"
      footer={
        <>
          Already have an account?{" "}
          <Link href="/sign-in" className={textLink}>
            Sign in
          </Link>
        </>
      }
    >
      <form method="post" noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{problem}</AlertDescription>
          </Alert>
        ) : null}
        <Field
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={errors.email}
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={errors.password}
          hint={<PasswordMeter strength={strength} />}
        />

        <RoleField value={role} onChange={setRole} error={errors.role} />
        <ConsentField checked={consent} onChange={setConsent} error={errors.consent} />

        <Button type="submit" size="xl" className="w-full" loading={busy}>
          Create account
        </Button>
      </form>
    </AuthCard>
  );
}
