"use client";

import { useState } from "react";

import { SignOutEverywhereDialog } from "@/components/session/sign-out-everywhere-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import type { RecoveryCodes as Codes } from "@/lib/api/auth";
import { mustKeepTwoFactor } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

import { RecoveryCodes } from "./recovery-codes";
import { TwoFactorChangeDialog, type ChangeKind } from "./two-factor-change-dialog";
import { TwoFactorSetupFlow } from "./two-factor-setup";

type View =
  | { kind: "status" }
  | { kind: "setup" }
  | { kind: "codes"; codes: Codes; afterSetup: boolean };

/**
 * Settings / Security: the authenticator app (turn on with a QR code, turn off, new recovery
 * codes) and signing out of every device. Every change is checked by the API (docs/api.md);
 * this page only guides through it.
 */
export function SecuritySettings() {
  const { user, reload, signOut } = useSession();
  const [view, setView] = useState<View>({ kind: "status" });
  const [change, setChange] = useState<ChangeKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmSignOut, setConfirmSignOut] = useState(false);
  if (!user) return null;

  const on = user.two_factor_enabled;
  // For accounts without a password whose last sign-in is too old: sign in again, come back here.
  const signInAgain = () => void signOut().catch(() => undefined);

  function showCodes(codes: Codes, afterSetup: boolean) {
    setChange(null);
    setNotice(null);
    setView({ kind: "codes", codes, afterSetup });
    void reload(); // two_factor_enabled for the dashboard and this page
  }

  return (
    <div className="grid max-w-3xl gap-6">
      <h1 className="text-xl font-semibold text-text">Security</h1>

      <Panel title="Two-factor authentication">
        <div className="grid gap-3 border-b border-border px-4 py-3 last:border-b-0">
          <div className="flex items-center justify-between gap-4">
            <p className="text-13 text-text">
              Authenticator app: <span className="font-medium">{on ? "On" : "Off"}</span>
            </p>
            {view.kind === "status" && !on ? (
              <Button onClick={() => setView({ kind: "setup" })}>Turn on</Button>
            ) : null}
          </div>
          <p className="text-13 text-muted">
            {on
              ? "Signing in needs your password and a 6-digit code from the app on your phone. If you lose the phone, a recovery code works once in place of the code."
              : "Adds a 6-digit code from an app on your phone to every sign-in, so a stolen password alone is not enough."}
          </p>
          {notice ? (
            <Alert tone="success">
              <AlertDescription className="text-text">{notice}</AlertDescription>
            </Alert>
          ) : null}
        </div>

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
              <p role="status" className="px-4 pt-4 text-13 text-text">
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
          <div className="flex flex-wrap items-center gap-2 px-4 py-3">
            <Button variant="secondary" onClick={() => setChange("new-codes")}>
              New recovery codes
            </Button>
            {mustKeepTwoFactor(user) ? (
              <p className="text-13 text-muted">Admin accounts must keep two-factor authentication on.</p>
            ) : (
              <Button variant="danger" onClick={() => setChange("disable")}>
                Turn off
              </Button>
            )}
          </div>
        ) : null}
      </Panel>

      <Panel title="Sessions">
        <div className="flex flex-wrap items-center justify-between gap-4 px-4 py-3">
          <p className="text-13 text-muted">
            Signed in somewhere you no longer use? This ends every session, including this one.
          </p>
          <Button variant="secondary" onClick={() => setConfirmSignOut(true)}>
            Sign out of all devices
          </Button>
        </div>
      </Panel>

      <TwoFactorChangeDialog
        kind={change}
        hasPassword={user.has_password}
        onClose={() => setChange(null)}
        onDisabled={(message) => {
          setChange(null);
          setNotice(`${message} Your other sessions were signed out.`);
          void reload();
        }}
        onNewCodes={(codes) => showCodes(codes, false)}
        onSignInAgain={signInAgain}
      />
      <SignOutEverywhereDialog open={confirmSignOut} onOpenChange={setConfirmSignOut} />
    </div>
  );
}
