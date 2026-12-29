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
  "auth.device_remembered": "Device remembered for 30 days",
  "auth.devices_forgotten": "All devices forgotten",
  "auth.google_linked": "Google account linked",
  "account.data_exported": "Own data downloaded",
  "account.name_changed": "Full name changed",
  "account.photo_added": "Profile photo added",
  "account.photo_changed": "Profile photo changed",
  "account.photo_removed": "Profile photo removed",
  "account.deleted": "Account deleted",
  "scan.uploaded": "Scan uploaded",
  "scan.study_without_t2": "3D study started without a T2",
  "scan.series_chosen": "Series chosen, the others deleted",
  "scan.finished": "Analysis finished",
  "scan.file_viewed": "Scan file opened",
  "scan.model_3d_built": "3D model built",
  "scan.model_3d_failed": "3D model could not be built",
  "scan.deleted": "Scan deleted",
  "report.requested": "Report requested",
  "report.finished": "Report finished",
  "report.viewed": "Report viewed",
  "report.downloaded": "Report downloaded",
  "report.edited": "Report edited",
  "report.approved": "Report approved",
  "report.approval_removed": "Report approval removed",
  "report.approval_warning": "Warning before approving",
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

export function eventName({ event, details }: Pick<AuditEntry, "event" | "details">): string {
  if (event === "scan.file_viewed" && details.file === "mesh") return "3D model viewed";
  return Object.hasOwn(EVENT_NAMES, event) ? EVENT_NAMES[event]! : event;
}

/** Who did it. */
export function actorName(entry: AuditEntry): string {
  if (entry.actor) return entry.actor.email ?? `Deleted account ${entry.actor.id.slice(0, 8)}`;
  if (entry.details.via === "command_line") return "Command line";
  return entry.event === "auth.login_failed" ? "Unknown address" : "System";
}

/** Detail names that do not read well as they are stored. */
const DETAIL_NAMES: Record<string, string> = {
  bytes: "size",
  error_code: "error",
  models_sha256: "models checksum",
  times: "time per step",
  because: "reason",
  shown_in: "shown in",
};
/** Codes that need more than their underscores taken out. */
const VALUES: Record<string, string> = {
  "file:image": "image",
  "file:image_t2": "T2 image",
  "file:mask": "outline",
  "shown_in:pdf": "PDF",
  "device:cpu": "CPU",
  "device:cuda": "GPU",
  "device:cuda and cpu": "GPU and CPU",
  "reason:no_activity": "no activity",
  "reason:no_surface": "no surface could be made from the outline",
  "reason:file_unreadable": "a stored file could not be read",
  "reason:file_missing": "the image is missing",
  "because:edit": "a sentence was edited",
  "because:patient_details": "the patient details were changed",
};

function sizeText(bytes: number): string {
  return bytes < 1_000_000 ? `${Math.ceil(bytes / 1000)} kB` : `${(bytes / 1_000_000).toFixed(1)} MB`;
}

const words = (value: unknown) => (value === true ? "yes" : value === false ? "no" : String(value).replace(/_/g, " "));

/** The rest of an entry on one line. The IP address has its own column. */
export function detailsText(entry: AuditEntry): string {
  const { from, to, ...rest } = entry.details;
  const parts: string[] = [];
  if (entry.user) parts.push(entry.user.email ?? `deleted account ${entry.user.id.slice(0, 8)}`);
  if (from && to) parts.push(`${words(from)} to ${words(to)}`);
  for (const [key, value] of Object.entries(rest)) {
    if (key === "file" && value === "mesh") continue; // in the event's name
    if (key === "ip" || key === "via" || value === null || (value === false && key !== "ok")) continue;
    // Ids are long; the first part is what the history page shows as the reference.
    const known = VALUES[`${key}:${String(value)}`];
    const id = typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f-]{27}$/.test(value);
    const short =
      known ?? (id ? value.slice(0, 8) : key === "bytes" && typeof value === "number" ? sizeText(value) : words(value));
    parts.push(`${DETAIL_NAMES[key] ?? words(key).replace(/ id$/, "")}: ${short}`);
  }
  return parts.join(", ");
}
