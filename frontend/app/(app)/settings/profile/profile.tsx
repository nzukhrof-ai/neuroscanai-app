"use client";

import { useState, type FormEvent } from "react";

import { SectionCard } from "@/components/analysis/section-card";
import { Field } from "@/components/auth/field";
import { PhotoEditor } from "@/components/profile/photo-editor";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { authApi } from "@/lib/api/auth";
import { ApiError, problemText } from "@/lib/api/errors";
import { useSession } from "@/lib/session/session-provider";

import { CARDS } from "../cards";

/** The photo (D248) and the full name on the account (D231). Both optional; an empty box removes the name. */
export function Profile() {
  const { client, user, reload } = useSession();
  const [name, setName] = useState(user?.full_name ?? "");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<{ field: string | null; other: string | null }>({ field: null, other: null });

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setDone(null);
    setError({ field: null, other: null });
    try {
      const saved = await authApi(client).saveFullName(name);
      setName(saved.full_name ?? "");
      setDone(saved.full_name ? "Name saved." : "Name removed. Your email address is shown instead.");
      await reload(); // the top bar shows it too
    } catch (problem) {
      const field = problem instanceof ApiError ? (problem.fieldErrors.full_name ?? null) : null;
      setError({ field, other: field ? null : problemText(problem) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <SectionCard title="Your profile" anchor={CARDS.profile}>
      <div className="mt-3.5">{user ? <PhotoEditor user={user} /> : null}</div>
      <form method="post" onSubmit={(event) => void save(event)} className="mt-4.5 grid justify-items-start gap-4 border-t border-border pt-4.5">
        <div className="w-full max-w-md">
          <Field
            label="Full name"
            name="full_name"
            autoComplete="name"
            maxLength={120}
            value={name}
            error={error.field}
            hint="Optional. Only you see it, in the top bar and on your dashboard. Without a name your email address is shown."
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        {error.other ? (
          <Alert tone="error">
            <AlertDescription className="text-text">The name was not saved. {error.other}</AlertDescription>
          </Alert>
        ) : null}
        <Button type="submit" variant="soft" size="xl" loading={busy}>
          Save name
        </Button>
        <p role="status" className="text-13 text-muted empty:hidden">
          {done}
        </p>
      </form>
    </SectionCard>
  );
}
