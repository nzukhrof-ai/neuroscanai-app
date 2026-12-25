// The audit log in words. An event without a name here is shown as it is stored.

import type { AuditEntry, EventGroup } from "@/lib/api/admin";

export const GROUP_NAMES: Record<EventGroup, string> = {
  auth: "Sign-in and security",
  account: "Own data",
  scan: "Scans",
  report: "Reports",
  patient: "Patient details",
  admin: "Administration",
};

export function groupFrom(value: string | null): EventGroup | undefined {
  return value !== null && Object.hasOwn(GROUP_NAMES, value) ? (value as EventGroup) : undefined;
}

const EVENT_NAMES: Record<string, string> = {
  "auth.registered": "Account created",
  "auth.email_verified": "Email confirmed",
  "auth.login_succeeded": "Signed in",
  "auth.login_failed": "Sign-in failed",
  "auth.login_code_required": "Password correct, code asked for",
  "auth.account_locked": "Account locked",
  "auth.token_refreshed": "Session renewed",
  "auth.refresh_token_reused": "Copied session refused",
  "auth.logged_out": "Signed out",
  "auth.logged_out_all": "Signed out of all devices",
  "auth.password_reset_requested": "Password reset requested",
  "auth.password_reset_completed": "Password changed",
  "auth.2fa_setup_started": "Two-factor setup started",
  "auth.2fa_enabled": "Two-factor turned on",
  "auth.2fa_disabled": "Two-factor turned off",
  "auth.recovery_codes_regenerated": "New recovery codes made",
  "auth.recovery_code_used": "Recovery code used",
  "auth.google_linked": "Google account linked",
  "account.data_exported": "Own data downloaded",
  "account.deleted": "Account deleted",
  "scan.uploaded": "Scan uploaded",
  "scan.study_without_t2": "3D study started without a T2",
  "scan.finished": "Analysis finished",
  "scan.file_viewed": "Scan file opened",
  "scan.deleted": "Scan deleted",
  "report.requested": "Report requested",
  "report.finished": "Report finished",
  "report.viewed": "Report viewed",
  "report.downloaded": "Report downloaded",
  "report.edited": "Report edited",
  "report.approved": "Report approved",
  "report.approval_removed": "Report approval removed",
  "patient.details_added": "Patient details added",
  "patient.details_viewed": "Patient details viewed",
  "patient.details_changed": "Patient details changed",
  "patient.details_deleted": "Patient details deleted",
  "admin.role_changed": "Role changed",
  "admin.2fa_reset": "Two-factor reset",
  "admin.users_viewed": "Accounts viewed",
  "admin.audit_log_viewed": "Audit log viewed",
  "admin.audit_chain_checked": "Audit log verified",
};

export function eventName(event: string): string {
  return Object.hasOwn(EVENT_NAMES, event) ? EVENT_NAMES[event]! : event;
}

/** Who did it. */
export function actorName(entry: AuditEntry): string {
  if (entry.actor) return entry.actor.email ?? `Deleted account ${entry.actor.id.slice(0, 8)}`;
  if (entry.details.via === "command_line") return "Command line";
  return entry.event === "auth.login_failed" ? "Unknown address" : "System";
}

const words = (value: unknown) => (value === true ? "yes" : value === false ? "no" : String(value).replace(/_/g, " "));

/** The rest of an entry on one line. The IP address has its own column. */
export function detailsText(entry: AuditEntry): string {
  const { from, to, ...rest } = entry.details;
  const parts: string[] = [];
  if (entry.user) parts.push(entry.user.email ?? `deleted account ${entry.user.id.slice(0, 8)}`);
  if (from && to) parts.push(`${words(from)} to ${words(to)}`);
  for (const [key, value] of Object.entries(rest)) {
    if (key === "ip" || key === "via" || value === null || (value === false && key !== "ok")) continue;
    // Ids are long; the first part is what the history page shows as the reference.
    const short = typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f-]{27}$/.test(value) ? value.slice(0, 8) : words(value);
    parts.push(`${words(key).replace(/ id$/, "")}: ${short}`);
  }
  return parts.join(", ");
}
