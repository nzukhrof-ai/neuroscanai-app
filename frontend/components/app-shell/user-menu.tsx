"use client";

import { ChevronDown, CircleUser } from "lucide-react";
import { useState } from "react";

import { SignOutEverywhereDialog } from "@/components/session/sign-out-everywhere-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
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
  const { user, signOut } = useSession();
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

  const signOutHere = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await signOut();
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
            {/* The address has no room beside the title on a phone; the open menu shows it. */}
            <CircleUser className="text-muted" aria-hidden="true" />
            <span className="hidden truncate text-13 lg:inline">{user.email}</span>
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
          <DropdownMenuItem disabled={busy} onSelect={() => void signOutHere()}>
            Sign out
          </DropdownMenuItem>
          <DropdownMenuItem disabled={busy} onSelect={() => setConfirmAll(true)}>
            Sign out of all devices
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <SignOutEverywhereDialog open={confirmAll} onOpenChange={setConfirmAll} />

      {problem ? (
        <div className="fixed top-16 right-4 z-40 w-80 shadow-float">
          <Alert tone="error">
            <AlertDescription className="text-text">Could not sign out. {problem}</AlertDescription>
          </Alert>
        </div>
      ) : null}
    </>
  );
}
