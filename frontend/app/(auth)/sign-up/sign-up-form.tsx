"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field, PasswordField } from "@/components/auth/field";
import { PasswordMeter, usePasswordStrength } from "@/components/auth/password-meter";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import type { SelfServiceRole } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { errorText, rememberPendingEmail } from "@/lib/auth/messages";
import { MIN_LENGTH } from "@/lib/auth/password-strength";
import { useAuthApi } from "@/lib/auth/use-auth-api";

type FieldName = "email" | "password" | "role" | "consent";
type Errors = Partial<Record<FieldName, string>>;

const ROLES: { value: SelfServiceRole; label: string; hint: string }[] = [
  { value: "clinician", label: "Clinician", hint: "Radiologist, neurologist or other doctor" },
  { value: "researcher", label: "Researcher", hint: "Research or teaching use" },
];

export function SignUpForm() {
  const auth = useAuthApi();
  const router = useRouter();
  const id = useId();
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
    if (!consent) found.consent = "Agree to the privacy notice to create an account.";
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
      <form noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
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

        <fieldset className="grid gap-2">
          <legend className="mb-2 text-13 font-medium text-text">Role</legend>
          <RadioGroup
            value={role}
            onValueChange={(value) => setRole(value as SelfServiceRole)}
            aria-describedby={errors.role ? `${id}-role-error` : undefined}
          >
            {ROLES.map((option) => (
              <div key={option.value} className="flex items-start gap-2.5">
                <RadioGroupItem value={option.value} id={`${id}-${option.value}`} className="mt-0.5" />
                <Label htmlFor={`${id}-${option.value}`} className="grid gap-0.5 font-normal">
                  <span className="font-medium">{option.label}</span>
                  <span className="text-xs text-muted">{option.hint}</span>
                </Label>
              </div>
            ))}
          </RadioGroup>
          {errors.role ? (
            <p id={`${id}-role-error`} className="text-xs text-error">
              {errors.role}
            </p>
          ) : null}
        </fieldset>

        <div className="grid gap-1.5">
          <div className="flex items-start gap-2.5">
            <Checkbox
              id={`${id}-consent`}
              checked={consent}
              onCheckedChange={(value) => setConsent(value === true)}
              aria-invalid={errors.consent ? true : undefined}
              aria-describedby={errors.consent ? `${id}-consent-error` : undefined}
              className="mt-0.5"
            />
            <Label htmlFor={`${id}-consent`} className="font-normal leading-5">
              I have read the{" "}
              <Link href="/privacy" target="_blank" rel="noopener" className={textLink}>
                privacy notice
              </Link>{" "}
              and agree to my data being processed as it describes.
            </Label>
          </div>
          {errors.consent ? (
            <p id={`${id}-consent-error`} className="text-xs text-error">
              {errors.consent}
            </p>
          ) : null}
        </div>

        <Button type="submit" size="lg" className="w-full" loading={busy}>
          Create account
        </Button>
      </form>
    </AuthCard>
  );
}
