"use client";

import { useEffect, useId, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";

export const CODES_FILE_NAME = "neuroscanai-recovery-codes.txt";

/** The text file people download: what the codes are for, which account, and the codes. */
export function recoveryCodesText(codes: readonly string[], email: string, today: Date): string {
  return [
    "NeuroScanAI recovery codes",
    `Account: ${email}`,
    `Created: ${today.toISOString().slice(0, 10)}`,
    "",
    "Each code works once, in place of the code from your authenticator app.",
    "Making new codes stops these from working.",
    "",
    ...codes,
    "",
  ].join("\n");
}

/**
 * The recovery codes, shown once (D43). Copy and download, then "I have saved these codes" before
 * the view can be closed. Leaving the page before that asks the browser to confirm.
 */
export function RecoveryCodes({
  codes,
  email,
  notice,
  onDone,
}: {
  codes: readonly string[];
  email: string;
  /** The API's own sentence ("Save these recovery codes somewhere safe..."). */
  notice: string;
  onDone: () => void;
}) {
  const id = useId();
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState<"copied" | "failed" | null>(null);

  // The codes cannot be shown again: ask before the tab is closed or reloaded.
  useEffect(() => {
    if (saved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [saved]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  }

  function download() {
    const blob = new Blob([recoveryCodesText(codes, email, new Date())], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = CODES_FILE_NAME;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  return (
    <div className="grid gap-4 p-4">
      <Alert tone="warning">
        <AlertTitle>Save your recovery codes</AlertTitle>
        <AlertDescription className="text-text">{notice}</AlertDescription>
      </Alert>

      <ol
        aria-label="Recovery codes"
        className="grid max-w-md grid-cols-2 gap-x-6 gap-y-1.5 rounded-md border border-border bg-surface-muted px-4 py-3 font-mono text-13 tabular-nums"
      >
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ol>

      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" onClick={() => void copy()}>
          Copy codes
        </Button>
        <Button variant="secondary" onClick={download}>
          Download as text file
        </Button>
        <span role="status" className="text-13 text-muted">
          {copied === "copied" ? "Copied." : copied === "failed" ? "Could not copy. Download them instead." : ""}
        </span>
      </div>

      <div className="flex items-start gap-2.5">
        <Checkbox
          id={id}
          checked={saved}
          onCheckedChange={(value) => setSaved(value === true)}
          className="mt-0.5"
        />
        <Label htmlFor={id} className="font-normal leading-5">
          I have saved these codes somewhere safe
        </Label>
      </div>
      <div>
        <Button disabled={!saved} onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}
