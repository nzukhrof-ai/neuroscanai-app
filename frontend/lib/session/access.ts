// What the interface shows to whom. The only frontend file that looks at a user's role, like the
// backend's permission module (D49): account tiers later change this file and its tests.
// This only decides what is shown; the API checks every request itself.

import type { SelfServiceRole, User } from "@/lib/api/auth";

/** The Admin item in the menu and the Admin page. */
export function canOpenAdmin(user: Pick<User, "role"> | null): boolean {
  return user?.role === "admin";
}

/** How a report was made (D211, D218): for the clinician who reviews it. */
export function canOpenReportTrail(user: Pick<User, "role"> | null): boolean {
  return user?.role === "clinician";
}

/** Editing and approving a report (D212). */
export function canReviewReports(user: Pick<User, "role"> | null): boolean {
  return user?.role === "clinician";
}

/** The models and their evaluation results (D219). Not for clinicians: the page names the models. */
export function canOpenResearch(user: Pick<User, "role"> | null): boolean {
  return user?.role === "researcher" || user?.role === "admin";
}

/** Admins must keep two-factor authentication on (D39, D42): no "Turn off" for them. */
export function mustKeepTwoFactor(user: Pick<User, "role"> | null): boolean {
  return user?.role === "admin";
}

/** An admin gives up that role first (D119). */
export function canDeleteOwnAccount(user: Pick<User, "role"> | null): boolean {
  return user !== null && user.role !== "admin";
}

/** Admin accounts are changed on the command line only (D119). */
export function canBeChangedByAdmin(user: Pick<User, "role">): boolean {
  return user.role !== "admin";
}

/** What the admin page offers to change a role to. */
export function otherRole(user: Pick<User, "role">): SelfServiceRole {
  return user.role === "clinician" ? "researcher" : "clinician";
}

const ROLE_LABELS: Record<User["role"], string> = {
  clinician: "Clinician",
  researcher: "Researcher",
  admin: "Admin",
};

export function roleLabel(role: User["role"]): string {
  return ROLE_LABELS[role];
}
