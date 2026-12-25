// Typed calls for the admin page (docs/api.md). The API refuses everyone but admins.

import type { OwnerProof, Role, SelfServiceRole } from "./auth";
import { apiClient, type ApiClient } from "./client";

export interface AdminUser {
  id: string;
  email: string;
  role: Role;
  email_confirmed: boolean;
  two_factor_enabled: boolean;
  created_at: string;
}

/** Someone in the audit log; email is null once the account is deleted. */
export interface AuditPerson {
  id: string;
  email: string | null;
}

export interface AuditEntry {
  id: number;
  time: string;
  event: string;
  /** Null: nobody was signed in (the command line, or an unknown email address). */
  actor: AuditPerson | null;
  /** The account an administrator's action was about. */
  user: AuditPerson | null;
  details: Record<string, string | number | boolean | null>;
}

export type EventGroup = "auth" | "account" | "scan" | "report" | "patient" | "admin";

export interface ChainCheck {
  ok: boolean;
  entries_checked: number;
  first_broken_id: number | null;
  checked_at: string;
}

export interface AuditFilters {
  group?: EventGroup;
  /** An account's id. */
  user?: string;
}

export function adminApi(client: ApiClient = apiClient()) {
  const get = async <T>(path: string, query: Record<string, string | undefined>, signal?: AbortSignal) => {
    const given = Object.entries(query).filter((pair): pair is [string, string] => Boolean(pair[1]));
    return (await client.request<T>("GET", `${path}?${new URLSearchParams(given)}`, { signal })).data;
  };
  // Their own 401 can mean a wrong password or code, which must never be sent again (D90).
  const change = async (id: string, what: string, body: object) =>
    (
      await client.request<AdminUser>("POST", `/auth/admin/users/${encodeURIComponent(id)}/${what}`, {
        body,
        refresh: "session",
      })
    ).data;

  return {
    users: (options: { email?: string; after?: string; limit: number }, signal?: AbortSignal) =>
      get<{ users: AdminUser[]; total: number; next: string | null }>(
        "/auth/admin/users",
        { limit: String(options.limit), email: options.email, after: options.after },
        signal,
      ),
    changeRole: (id: string, role: SelfServiceRole, proof: OwnerProof) => change(id, "role", { ...proof, role }),
    resetTwoFactor: (id: string, proof: OwnerProof) => change(id, "reset-2fa", proof),
    audit: (options: AuditFilters & { before?: number; limit: number }, signal?: AbortSignal) =>
      get<{ entries: AuditEntry[]; next: number | null }>(
        "/auth/admin/audit",
        {
          limit: String(options.limit),
          group: options.group,
          user: options.user,
          before: options.before?.toString(),
        },
        signal,
      ),
    verify: async () => (await client.request<ChainCheck>("POST", "/auth/admin/audit/verify")).data,
  };
}
