"use client";

import Link from "next/link";
import { useId } from "react";

import { textLink } from "@/components/auth/auth-card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import type { SelfServiceRole } from "@/lib/api/auth";

// The role choice and the privacy consent, shared by sign-up and finishing sign-up after Google.

const ROLES: { value: SelfServiceRole; label: string; hint: string }[] = [
  { value: "clinician", label: "Clinician", hint: "Radiologist, neurologist or other doctor" },
  { value: "researcher", label: "Researcher", hint: "Research or teaching use" },
];

export const CONSENT_MISSING = "Agree to the privacy notice to create an account.";

export function RoleField({
  value,
  onChange,
  error,
}: {
  value: SelfServiceRole;
  onChange: (role: SelfServiceRole) => void;
  error?: string | null;
}) {
  const id = useId();
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-2 text-13 font-medium text-text">Role</legend>
      <RadioGroup
        value={value}
        onValueChange={(next) => onChange(next as SelfServiceRole)}
        aria-describedby={error ? `${id}-error` : undefined}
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
      {error ? (
        <p id={`${id}-error`} className="text-xs text-error">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}

export function ConsentField({
  checked,
  onChange,
  error,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  error?: string | null;
}) {
  const id = useId();
  return (
    <div className="grid gap-1.5">
      <div className="flex items-start gap-2.5">
        <Checkbox
          id={id}
          checked={checked}
          onCheckedChange={(value) => onChange(value === true)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          className="mt-0.5"
        />
        <Label htmlFor={id} className="font-normal leading-5">
          I have read the{" "}
          <Link href="/privacy" target="_blank" rel="noopener" className={textLink}>
            privacy notice
          </Link>{" "}
          and agree to my data being processed as it describes.
        </Label>
      </div>
      {error ? (
        <p id={`${id}-error`} className="text-xs text-error">
          {error}
        </p>
      ) : null}
    </div>
  );
}
