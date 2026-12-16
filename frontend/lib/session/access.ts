// What the interface shows to whom. The only frontend file that looks at a user's role, like the
// backend's permission module (D49): account tiers later change this file and its tests.
// This only decides what is shown; the API checks every request itself.

import type { User } from "@/lib/api/auth";

/** The Admin item in the sidebar and the Admin page. */
export function canOpenAdmin(user: Pick<User, "role"> | null): boolean {
  return user?.role === "admin";
}

/** Admins must keep two-factor authentication on (D39, D42): no "Turn off" for them. */
export function mustKeepTwoFactor(user: Pick<User, "role"> | null): boolean {
  return user?.role === "admin";
}

/** An admin gives up that role first (D119). */
export function canDeleteOwnAccount(user: Pick<User, "role"> | null): boolean {
  return user !== null && user.role !== "admin";
}

const ROLE_LABELS: Record<User["role"], string> = {
  clinician: "Clinician",
  researcher: "Researcher",
  admin: "Admin",
};

export function roleLabel(role: User["role"]): string {
  return ROLE_LABELS[role];
}
