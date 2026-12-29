"use client";

import { useEffect, useState } from "react";

import type { User } from "@/lib/api/auth";
import { authApi } from "@/lib/api/auth";
import type { ApiClient } from "@/lib/api/client";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

/** The address of the user's photo inside this page, or null: none, still loading, or not readable. */
function usePhoto(client: ApiClient, changedAt: string | null): string | null {
  const [photo, setPhoto] = useState<{ changedAt: string; url: string } | null>(null);

  useEffect(() => {
    if (!changedAt) return;
    const leaving = new AbortController();
    let url: string | null = null;
    authApi(client)
      .photo(leaving.signal)
      .then(
        (bytes) => {
          if (leaving.signal.aborted) return;
          url = URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
          setPhoto({ changedAt, url });
        },
        () => undefined, // the grey figure stays; Settings can replace or remove it
      );
    return () => {
      leaving.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [client, changedAt]);

  return photo && photo.changedAt === changedAt ? photo.url : null;
}

/** The user's photo, or the grey figure without one. Decoration: what it is for is said beside it. */
export function ProfilePhoto({ user, className }: { user: User; className?: string }) {
  const { client } = useSession();
  const url = usePhoto(client, user.photo_changed_at);
  return (
    <span
      aria-hidden="true"
      data-photo={url ? "own" : "none"}
      className={cn(
        "flex size-27 shrink-0 items-end justify-center overflow-hidden rounded-2xl bg-figure-bg text-figure",
        className,
      )}
    >
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element -- a blob of this page, nothing to optimise
        <img src={url} alt="" className="size-full object-cover" />
      ) : (
        <svg width="96" height="100" viewBox="0 0 96 100" fill="currentColor">
          <circle cx="48" cy="36" r="21" />
          <path d="M8 100c0-24 17-37 40-37s40 13 40 37z" />
        </svg>
      )}
    </span>
  );
}
