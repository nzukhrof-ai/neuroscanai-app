"use client";

import { useEffect, useState } from "react";

import { SectionCard } from "@/components/analysis/section-card";
import { SignOutEverywhereDialog } from "@/components/session/sign-out-everywhere-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { authApi, type RecoveryCodes as Codes } from "@/lib/api/auth";
import { problemText } from "@/lib/api/errors";
import { mustKeepTwoFactor } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { useSignInAgain } from "@/lib/session/use-sign-in-again";

import { CARDS } from "../cards";
import { RecoveryCodes } from "./recovery-codes";
import { TwoFactorChangeDialog, type ChangeKind } from "./two-factor-change-dialog";
import { TwoFactorSetupFlow } from "./two-factor-setup";

type View =
  | { kind: "status" }
  | { kind: "setup" }
  | { kind: "codes"; codes: Codes; afterSetup: boolean };

/** The same email as "Forgot password": a link that works once, for 30 minutes (D243). */
function ChangePassword({ email, hasPassword }: { email: string; hasPassword: boolean }) {
  const { client } = useSession();
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function send() {
    setBusy(true);
    setProblem(null);
    try {
      await authApi(client).requestPasswordReset(email);
      setSent(true);
    } catch (error) {
      setProblem(problemText(error));
    }
    setBusy(false);
  }

  return (
    <SectionCard title="Password">
      <p className="mt-3.5 text-sm text-muted">
        {hasPassword ? "We email you a link to choose a new password. " : "Your account has no password yet. We email you a link to choose one. "}
        Afterwards every device is signed out.
      </p>
      {problem ? (
        <Alert tone="error" className="mt-3.5">
          <AlertDescription className="text-text">The email was not sent. {problem}</AlertDescription>
        </Alert>
      ) : null}
      <p role="status" className="mt-3.5 text-sm break-words text-text empty:hidden">
        {sent ? `Check ${email} for the link. It works once, for 30 minutes. No email after a few minutes? Try again in an hour.` : null}
      </p>
      {sent ? null : (
        <Button variant="soft" size="xl" className="mt-3.5" loading={busy} onClick={() => void send()}>
          {hasPassword ? "Change password" : "Set a password"}
        </Button>
      )}
    </SectionCard>
  );
}

/** Browsers that skip the code for 30 days (D252). Nothing to see for somebody who never asked for it. */
function RememberedDevices() {
  const { client } = useSession();
  const [count, setCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    let current = true;
    authApi(client)
      .rememberedDevices()
      .then((devices) => current && setCount(devices))
      .catch((error) => current && setSaid({ tone: "error", text: problemText(error) }));
    return () => {
      current = false;
    };
  }, [client]);

  async function forget() {
    setBusy(true);
    setSaid(null);
    try {
      await authApi(client).forgetDevices();
      setCount(0);
      setSaid({ tone: "success", text: "All devices are forgotten. The next sign-in asks for a code." });
    } catch (error) {
      setSaid({ tone: "error", text: `The devices were not forgotten. ${problemText(error)}` });
    }
    setBusy(false);
  }

  return (
    <div className="mt-3.5 grid justify-items-start gap-2 empty:hidden">
      {count > 0 ? (
        <>
          <p className="text-sm text-muted">
            {count === 1 ? "1 device signs" : `${count} devices sign`} in without a code, for 30 days from when you chose it.
          </p>
          <Button variant="soft" size="xl" loading={busy} onClick={() => void forget()}>
            Forget all devices
          </Button>
        </>
      ) : null}
      {said ? (
        <Alert tone={said.tone}>
          <AlertDescription className="text-text">{said.text}</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

/**
 * Three cards of the Settings page: the authenticator app (turn on with a QR code, turn off, new recovery
 * codes), changing the password and signing out of every device. Every change is checked by the API (docs/api.md);
 * this page only guides through it.
 */
export function SecuritySettings() {
  const { user, reload } = useSession();
  // For accounts without a password whose last sign-in is too old: sign in again, come back here.
  const signInAgain = useSignInAgain("/settings/security");
  const [view, setView] = useState<View>({ kind: "status" });
  const [change, setChange] = useState<ChangeKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmSignOut, setConfirmSignOut] = useState(false);
  if (!user) return null;

  const on = user.two_factor_enabled;

  function showCodes(codes: Codes, afterSetup: boolean) {
    setChange(null);
    setNotice(null);
    setView({ kind: "codes", codes, afterSetup });
    void reload(); // two_factor_enabled for the dashboard and this page
  }

  return (
    <>
      <SectionCard title="Two-factor authentication" anchor={CARDS.security}>
        <div className="mt-3.5 grid gap-1.5">
          <p className="text-sm font-medium text-text">
            Authenticator app: <span>{on ? "On" : "Off"}</span>
          </p>
          <p className="text-sm text-muted">
            {on
              ? "Signing in needs your password and a 6-digit code from the app on your phone. If you lose the phone, a recovery code works once in place of the code."
              : "Adds a 6-digit code from an app on your phone to every sign-in, so a stolen password alone is not enough."}
          </p>
          {notice ? (
            <Alert tone="success" className="mt-2">
              <AlertDescription className="text-text">{notice}</AlertDescription>
            </Alert>
          ) : null}
        </div>

        {view.kind === "status" && !on ? (
          <Button size="xl" className="mt-3.5" onClick={() => setView({ kind: "setup" })}>
            Turn on
          </Button>
        ) : null}

        {view.kind === "setup" ? (
          <TwoFactorSetupFlow
            hasPassword={user.has_password}
            onCancel={() => setView({ kind: "status" })}
            onEnabled={(codes) => showCodes(codes, true)}
            onSignInAgain={signInAgain}
          />
        ) : null}

        {view.kind === "codes" ? (
          <>
            {view.afterSetup ? (
              <p role="status" className="mt-3.5 text-sm text-text">
                Two-factor authentication is on. Your other sessions were signed out.
              </p>
            ) : null}
            <RecoveryCodes
              codes={view.codes.recovery_codes}
              email={user.email}
              notice={view.codes.detail}
              onDone={() => setView({ kind: "status" })}
            />
          </>
        ) : null}

        {view.kind === "status" && on ? (
          <div className="mt-3.5 flex flex-wrap items-center gap-2">
            <Button variant="soft" size="xl" onClick={() => setChange("new-codes")}>
              New recovery codes
            </Button>
            {mustKeepTwoFactor(user) ? (
              <p className="text-sm text-muted">Admin accounts must keep two-factor authentication on.</p>
            ) : (
              <Button variant="soft-danger" size="xl" onClick={() => setChange("disable")}>
                Turn off
              </Button>
            )}
          </div>
        ) : null}
        {view.kind === "status" && on && !mustKeepTwoFactor(user) ? <RememberedDevices /> : null}
      </SectionCard>

      <ChangePassword email={user.email} hasPassword={user.has_password} />

      <SectionCard title="Sessions">
        <p className="mt-3.5 text-sm text-muted">
          Signed in somewhere you no longer use? This ends every session, including this one.
        </p>
        <Button variant="soft" size="xl" className="mt-3.5" onClick={() => setConfirmSignOut(true)}>
          Sign out of all devices
        </Button>
      </SectionCard>

      <TwoFactorChangeDialog
        kind={change}
        onClose={() => setChange(null)}
        onDisabled={(message) => {
          setChange(null);
          setNotice(`${message} Your other sessions were signed out.`);
          void reload();
        }}
        onNewCodes={(codes) => showCodes(codes, false)}
      />
      <SignOutEverywhereDialog open={confirmSignOut} onOpenChange={setConfirmSignOut} />
    </>
  );
}
