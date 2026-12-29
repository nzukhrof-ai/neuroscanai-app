"use client";

import Link from "next/link";
import { useCallback, useMemo, useState, type FormEvent } from "react";

import { OwnerDialog, type OwnerQuestion } from "@/components/auth/owner-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { usePages } from "@/lib/admin/use-pages";
import { adminApi, type AdminUser } from "@/lib/api/admin";
import { whenText } from "@/lib/results/texts";
import { canBeChangedByAdmin, otherRole, roleLabel } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

import { CELL, HEAD, ListFrame } from "./list-frame";

const PAGE_SIZE = 25;

/** Every account. Roles and two-factor can be changed for everyone but admins (D119). */
export function Accounts() {
  const { client } = useSession();
  const api = useMemo(() => adminApi(client), [client]);
  const [typed, setTyped] = useState("");
  const [email, setEmail] = useState("");
  const [asking, setAsking] = useState<{ change: "role" | "two-factor"; user: AdminUser } | null>(null);
  const [done, setDone] = useState("");

  const load = useCallback(
    async (after: string | undefined, signal?: AbortSignal) => {
      const page = await api.users({ email, after, limit: PAGE_SIZE }, signal);
      return { rows: page.users, next: page.next, total: page.total };
    },
    [api, email],
  );
  const list = usePages(load);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setDone("");
    setEmail(typed.trim());
  }

  function changed(user: AdminUser, text: string) {
    list.update((row) => (row.id === user.id ? user : row));
    setDone(text);
    setAsking(null);
  }

  let question: OwnerQuestion | null = null;
  if (asking?.change === "role") {
    const { user } = asking;
    const role = otherRole(user);
    question = {
      title: `Change the role to ${roleLabel(role).toLowerCase()}?`,
      description: `${user.email} is a ${roleLabel(user.role).toLowerCase()} now and gets an email about the change. Confirm with your own password and code.`,
      action: "Change role",
      run: async (proof) =>
        changed(await api.changeRole(user.id, role, proof), `${user.email} is now a ${roleLabel(role).toLowerCase()}.`),
    };
  } else if (asking) {
    const { user } = asking;
    question = {
      title: "Reset two-factor authentication?",
      description: `For ${user.email}, who lost the phone and the recovery codes. Check in person or by phone who is asking. Signing in then needs only the password; all their sessions end, and they get an email. Confirm with your own password and code.`,
      action: "Reset two-factor",
      danger: true,
      run: async (proof) =>
        changed(await api.resetTwoFactor(user.id, proof), `Two-factor authentication is off for ${user.email}.`),
    };
  }

  const shown = list.rows && list.total ? `Showing ${list.rows.length} of ${list.total}` : "";
  return (
    <>
      <p className="max-w-3xl text-13 text-muted">
        Admins see accounts, never scans or reports. Admin accounts are made, changed and removed on the command line
        only.
      </p>
      <form method="post" role="search" onSubmit={search} className="flex flex-wrap items-center gap-2">
        <Label htmlFor="account-email">Email</Label>
        <Input
          id="account-email"
          className="w-64"
          maxLength={320}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
        <Button type="submit" variant="secondary">
          Search
        </Button>
      </form>
      <ListFrame
        list={list}
        label="Accounts"
        empty="No account matches this address."
        status={[done, shown].filter(Boolean).join(" ")}
      >
        <thead>
          <tr className="border-b border-border">
            <th className={HEAD}>Email</th>
            <th className={HEAD}>Role</th>
            <th className={HEAD}>Two-factor</th>
            <th className={HEAD}>Email confirmed</th>
            <th className={HEAD}>Created</th>
            <th className={HEAD}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {list.rows?.map((user) => (
            <tr key={user.id} className="border-b border-border last:border-b-0 hover:bg-surface-hover">
              <td className={CELL}>{user.email}</td>
              <td className={CELL}>{roleLabel(user.role)}</td>
              <td className={CELL}>{user.two_factor_enabled ? "On" : "Off"}</td>
              <td className={CELL}>{user.email_confirmed ? "Yes" : "No"}</td>
              <td className={CELL}>{whenText(user.created_at)}</td>
              <td className={CELL}>
                <div className="flex justify-end gap-4">
                  {canBeChangedByAdmin(user) && user.two_factor_enabled ? (
                    <Button
                      variant="link"
                      className="text-13"
                      aria-label={`Reset two-factor for ${user.email}`}
                      onClick={() => setAsking({ change: "two-factor", user })}
                    >
                      Reset two-factor
                    </Button>
                  ) : null}
                  {canBeChangedByAdmin(user) && user.email_confirmed ? (
                    <Button
                      variant="link"
                      className="text-13"
                      aria-label={`Change the role of ${user.email}`}
                      onClick={() => setAsking({ change: "role", user })}
                    >
                      Change role
                    </Button>
                  ) : null}
                  <Button asChild variant="link" className="text-13">
                    <Link href={`/admin/audit?user=${user.id}`} aria-label={`Log of ${user.email}`}>
                      Log
                    </Link>
                  </Button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </ListFrame>
      <OwnerDialog question={question} onClose={() => setAsking(null)} />
    </>
  );
}
