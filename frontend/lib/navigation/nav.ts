// The sidebar items and the breadcrumb, in one list. Page paths never start with an API prefix
// (D75): results pages arrive in M5 as /analyses/<id>.

import {
  FilePlus2,
  History,
  LayoutDashboard,
  ListChecks,
  Settings,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";

import type { User } from "@/lib/api/auth";
import { canOpenAdmin, canOpenReportTrail } from "@/lib/session/access";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Who sees it; everyone when left out. */
  shownTo?: (user: Pick<User, "role"> | null) => boolean;
  /** Below a line, after the other items. */
  apart?: boolean;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { label: "Dashboard", href: "/", icon: LayoutDashboard },
  { label: "New analysis", href: "/analyses/new", icon: FilePlus2 },
  { label: "History", href: "/history", icon: History },
  { label: "Report trail", href: "/report-trail", icon: ListChecks, shownTo: canOpenReportTrail },
  { label: "Settings", href: "/settings", icon: Settings },
  { label: "Admin", href: "/admin", icon: ShieldCheck, shownTo: canOpenAdmin, apart: true },
];

/** Not in the sidebar: opened from a link on the dashboard (D219). */
export const RESEARCH = "/research";

const DASHBOARD = NAV_ITEMS[0]!;
const HISTORY = NAV_ITEMS.find((item) => item.href === "/history")!;

const REPORT_PAGE = /^(\/analyses\/(?!new\/)[^/]+)\/report$/;
/** One analysis's results page, which belongs to History. */
const RESULT_PAGE = /^\/analyses\/(?!new(?:\/|$))[^/]+$/;

export function navItemsFor(user: Pick<User, "role"> | null): NavItem[] {
  return NAV_ITEMS.filter((item) => !item.shownTo || item.shownTo(user));
}

/** The item a path belongs to: "/" only exactly, the others also for pages below them. */
export function activeItem(pathname: string): NavItem | undefined {
  if (pathname === "/") return NAV_ITEMS[0];
  if (RESULT_PAGE.test(pathname) || REPORT_PAGE.test(pathname)) return HISTORY; // one past analysis
  return NAV_ITEMS.find(
    (item) => item.href !== "/" && (pathname === item.href || pathname.startsWith(`${item.href}/`)),
  );
}

export interface Crumb {
  label: string;
  /** Missing on the last crumb, the current page. */
  href?: string;
}

/** Names of pages below a sidebar item, by path. Later milestones add their nested pages here. */
export const SUBPAGES: Readonly<Record<string, string>> = {
  "/admin/audit": "Audit log",
  "/settings/data": "Your data",
  "/settings/security": "Security",
};

/**
 * A sidebar page shows only its own name ("History"). A page below one shows the trail
 * ("Settings / Security"), with the parent as a link (owner's review of commit 3).
 */
export function breadcrumbFor(
  pathname: string,
  subpages: Readonly<Record<string, string>> = SUBPAGES,
): Crumb[] {
  if (pathname === RESEARCH) return [{ label: DASHBOARD.label, href: DASHBOARD.href }, { label: "Research" }];
  const history = { label: HISTORY.label, href: HISTORY.href };
  if (RESULT_PAGE.test(pathname)) return [history, { label: "Analysis result" }];
  const result = REPORT_PAGE.exec(pathname)?.[1];
  if (result) return [history, { label: "Analysis result", href: result }, { label: "Report" }];
  const item = activeItem(pathname);
  if (!item) return [];
  const sub = pathname === item.href ? undefined : subpages[pathname];
  if (!sub) return [{ label: item.label }];
  return [{ label: item.label, href: item.href }, { label: sub }];
}
