"use client";

import { ChevronDown } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ApiError } from "@/lib/api/errors";
import { roleLabel } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { applyTheme, parseTheme, type Theme } from "@/lib/theme";

const THEME_LABELS: Record<Theme, string> = { system: "System", light: "Light", dark: "Dark" };

function problemText(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong. Try again.";
}

/**
 * The account menu in the top bar: who is signed in, theme, sign out, sign out of all devices.
 * Signing out of all devices asks first, because it also ends sessions on other computers.
 */
export function UserMenu({ initialTheme }: { initialTheme: Theme }) {
  const { user, signOut, signOutEverywhere } = useSession();
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [confirmAll, setConfirmAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (!user) return null;

  const chooseTheme = (value: string) => {
    const next = parseTheme(value === "system" ? undefined : value);
    setTheme(next);
    applyTheme(next);
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setProblem(null);
    try {
      await action();
      // Signed out: the page guard sends the browser to sign-in.
    } catch (error) {
      setProblem(problemText(error));
      setBusy(false);
    }
  };

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="md" className="max-w-72 px-2 font-normal" aria-label="Account menu">
            <span className="truncate text-13">{user.email}</span>
            <ChevronDown className="text-muted" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <div className="px-2 py-1.5">
            <p className="truncate text-13 font-medium">{user.email}</p>
            <p className="text-xs text-muted">{roleLabel(user.role)}</p>
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>Theme</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={theme} onValueChange={chooseTheme}>
            {(Object.keys(THEME_LABELS) as Theme[]).map((value) => (
              <DropdownMenuRadioItem key={value} value={value}>
                {THEME_LABELS[value]}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuItem disabled={busy} onSelect={() => void run(signOut)}>
            Sign out
          </DropdownMenuItem>
          <DropdownMenuItem disabled={busy} onSelect={() => setConfirmAll(true)}>
            Sign out of all devices
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={confirmAll} onOpenChange={(open) => !busy && setConfirmAll(open)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Sign out of all devices?</DialogTitle>
            <DialogDescription>
              Every session ends, on this device and on every other. You will need to sign in again.
            </DialogDescription>
          </DialogHeader>
          {problem && confirmAll ? (
            <Alert tone="error">
              <AlertDescription className="text-text">{problem}</AlertDescription>
            </Alert>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="secondary" disabled={busy}>
                Cancel
              </Button>
            </DialogClose>
            <Button loading={busy} onClick={() => void run(signOutEverywhere)}>
              Sign out everywhere
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {problem && !confirmAll ? (
        <div className="fixed top-14 right-4 z-40 w-80 shadow-float">
          <Alert tone="error">
            <AlertDescription className="text-text">Could not sign out. {problem}</AlertDescription>
          </Alert>
        </div>
      ) : null}
    </>
  );
}
