"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useId, useMemo, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Panel } from "@/components/ui/panel";
import { Select } from "@/components/ui/select";
import { actorName, detailsText, eventName, GROUP_NAMES, groupFrom } from "@/lib/admin/texts";
import { usePages } from "@/lib/admin/use-pages";
import { adminApi, type AuditEntry, type AuditFilters, type ChainCheck } from "@/lib/api/admin";
import { problemText } from "@/lib/api/errors";
import { isScanId } from "@/lib/api/scans";
import { whenText } from "@/lib/results/texts";
import { useSession } from "@/lib/session/session-provider";

import { CELL, HEAD, ListFrame } from "../list-frame";

const PAGE_SIZE = 50;

type Check = { step: "ready" | "busy" } | { step: "done"; result: ChainCheck } | { step: "failed"; problem: string };

function VerifyPanel({ onChecked }: { onChecked: () => void }) {
  const { client } = useSession();
  const [check, setCheck] = useState<Check>({ step: "ready" });

  async function verify() {
    setCheck({ step: "busy" });
    try {
      setCheck({ step: "done", result: await adminApi(client).verify() });
      onChecked(); // the check is an entry too
    } catch (error) {
      setCheck({ step: "failed", problem: problemText(error) });
    }
  }

  const result = check.step === "done" ? check.result : null;
  return (
    <Panel
      title="Integrity"
      action={
        <Button variant="secondary" size="sm" loading={check.step === "busy"} onClick={() => void verify()}>
          Verify log
        </Button>
      }
    >
      <div className="grid gap-3 p-4">
        <p className="max-w-3xl text-13 text-muted">
          Each entry holds a fingerprint of the one before it, so a changed, inserted or removed entry breaks the chain.
          The check cannot notice when the newest entries were deleted, or when someone with full access to the database
          wrote every entry after a change anew.
        </p>
        <div role="status" className="empty:hidden">
          {result?.ok ? (
            <Alert tone="success">
              <AlertDescription className="text-text">
                {`The chain is intact. ${result.entries_checked} entries checked on ${whenText(result.checked_at)}.`}
              </AlertDescription>
            </Alert>
          ) : result ? (
            <Alert tone="error">
              <AlertTitle>{`The chain is broken at entry ${result.first_broken_id}`}</AlertTitle>
              <AlertDescription className="text-text">
                {`This entry was changed, or one just before it was removed. The ${result.entries_checked} entries before it are intact. Do not rely on later ones, and tell the system owner.`}
              </AlertDescription>
            </Alert>
          ) : null}
          {check.step === "failed" ? (
            <Alert tone="error">
              <AlertDescription className="text-text">The log was not checked. {check.problem}</AlertDescription>
            </Alert>
          ) : null}
        </div>
      </div>
    </Panel>
  );
}

/** Reads the email of the account that the list is limited to from its entries. */
function nameOf(id: string, rows: AuditEntry[] | null): string {
  const people = rows?.flatMap((entry) => [entry.actor, entry.user]) ?? [];
  return people.find((person) => person?.id === id && person.email)?.email ?? `account ${id.slice(0, 8)}`;
}

/** The audit log, newest first (SECURITY.md section 12). The filters live in the address. */
export function AuditLog() {
  const { client } = useSession();
  const router = useRouter();
  const params = useSearchParams();
  const id = useId();
  const group = groupFrom(params.get("group"));
  const wanted = params.get("user");
  const user = wanted && isScanId(wanted) ? wanted : undefined; // the same shape as a scan's id
  const api = useMemo(() => adminApi(client), [client]);
  const load = useCallback(
    async (before: number | undefined, signal?: AbortSignal) => {
      const page = await api.audit({ group, user, before, limit: PAGE_SIZE }, signal);
      return { rows: page.entries, next: page.next };
    },
    [api, group, user],
  );
  const list = usePages(load);

  function show(filters: AuditFilters) {
    const query = new URLSearchParams();
    if (filters.group) query.set("group", filters.group);
    if (filters.user) query.set("user", filters.user);
    router.replace(query.size ? `/admin/audit?${query}` : "/admin/audit", { scroll: false });
  }

  return (
    <>
      <VerifyPanel onChecked={list.reload} />
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="flex items-center gap-2">
          <Label htmlFor={id}>Events</Label>
          <Select id={id} value={group ?? ""} onChange={(event) => show({ user, group: groupFrom(event.target.value) })}>
            <option value="">All</option>
            {Object.entries(GROUP_NAMES).map(([value, name]) => (
              <option key={value} value={value}>
                {name}
              </option>
            ))}
          </Select>
        </div>
        {user ? (
          <p className="flex items-center gap-3 text-13 text-text">
            Only entries about {nameOf(user, list.rows)}
            <Button variant="link" className="text-13" onClick={() => show({ group })}>
              Show all accounts
            </Button>
          </p>
        ) : null}
      </div>
      <ListFrame
        list={list}
        label="Audit log"
        empty="No entries match these filters."
        status={list.rows?.length ? `Showing ${list.rows.length} entries` : ""}
      >
        <thead>
          <tr className="border-b border-border">
            <th className={`${HEAD} text-right`}>Entry</th>
            <th className={HEAD}>Time</th>
            <th className={HEAD}>Event</th>
            <th className={HEAD}>By</th>
            <th className={HEAD}>Details</th>
            <th className={HEAD}>IP address</th>
          </tr>
        </thead>
        <tbody>
          {list.rows?.map((entry) => (
            <tr key={entry.id} className="border-b border-border last:border-b-0 hover:bg-surface-hover">
              <td className={`${CELL} text-right text-muted`}>{entry.id}</td>
              <td className={CELL}>
                <time dateTime={entry.time}>{whenText(entry.time)}</time>
              </td>
              <td className={CELL} title={entry.event}>
                {eventName(entry)}
              </td>
              <td className={CELL}>{actorName(entry)}</td>
              <td className={`${CELL} min-w-80 py-2 break-words whitespace-normal text-muted`}>{detailsText(entry)}</td>
              <td className={`${CELL} text-muted`}>{entry.details.ip ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </ListFrame>
    </>
  );
}
