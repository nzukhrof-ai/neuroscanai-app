"use client";

import { useRef, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { authApi, type User } from "@/lib/api/auth";
import { problemText } from "@/lib/api/errors";
import { useSession } from "@/lib/session/session-provider";
import { detectFormat, is2dFormat, MB, SNIFF_BYTES } from "@/lib/upload/formats";

import { ProfilePhoto } from "./profile-photo";

/** The same words and limit as the backend (app/api/account.py); it checks again and has the last word. */
const MAX_BYTES = 5 * MB;
const WRONG_TYPE = "Use a PNG or JPEG picture.";
const TOO_LARGE = "The picture is larger than 5 MB. Use a smaller one.";

async function problemWith(file: File): Promise<string | null> {
  if (file.size > MAX_BYTES) return TOO_LARGE;
  const format = detectFormat(new Uint8Array(await file.slice(0, SNIFF_BYTES).arrayBuffer()));
  return format && is2dFormat(format) ? null : WRONG_TYPE;
}

/** Choose, replace or remove one's own photo: in Settings, and in the dialog of the dashboard (D248). */
export function PhotoEditor({ user }: { user: User }) {
  const { client, reload } = useSession();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"save" | "remove" | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function run(kind: "save" | "remove", work: () => Promise<unknown>, says: string) {
    setBusy(kind);
    setDone(null);
    setProblem(null);
    try {
      await work();
      await reload(); // the dashboard shows it too
      setDone(says);
    } catch (error) {
      setProblem(`The photo was not ${kind === "save" ? "saved" : "removed"}. ${problemText(error)}`);
    }
    setBusy(null);
  }

  async function choose(file: File | undefined) {
    if (!file) return;
    const wrong = await problemWith(file);
    if (wrong) {
      setDone(null);
      setProblem(wrong);
      return;
    }
    await run("save", () => authApi(client).savePhoto(file), "Photo saved.");
  }

  const has = user.photo_changed_at !== null;
  return (
    <div className="grid gap-3.5">
      <div className="flex flex-wrap items-center gap-4.5">
        <ProfilePhoto user={user} />
        <div className="grid min-w-0 flex-1 gap-2.5">
          <p className="text-13 text-muted">PNG or JPEG, at most 5 MB. It is cut to a square. Only you see it.</p>
          <div className="flex flex-wrap gap-2.5">
            <input
              ref={input}
              type="file"
              accept="image/png,image/jpeg"
              aria-label="Profile photo file"
              className="sr-only"
              tabIndex={-1}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = ""; // the same file can be chosen again
                void choose(file);
              }}
            />
            <Button
              variant="soft"
              size="xl"
              loading={busy === "save"}
              disabled={busy !== null}
              onClick={() => input.current?.click()}
            >
              {has ? "Change photo" : "Add photo"}
            </Button>
            {has ? (
              <Button
                variant="soft-danger"
                size="xl"
                loading={busy === "remove"}
                disabled={busy !== null}
                onClick={() => void run("remove", () => authApi(client).removePhoto(), "Photo removed.")}
              >
                Remove photo
              </Button>
            ) : null}
          </div>
        </div>
      </div>
      {problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      <p role="status" className="text-13 text-muted empty:hidden">
        {done}
      </p>
    </div>
  );
}
