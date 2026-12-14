// The sidebar items and the breadcrumb, in one list. Page paths never start with an API prefix
// (D75): results pages arrive in M5 as /analyses/<id>.

import {
  BarChart3,
  FilePlus2,
  History,
  LayoutDashboard,
  Settings,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";

import type { User } from "@/lib/api/auth";
import { canOpenAdmin } from "@/lib/session/access";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Shown only to admins, after the other items. */
  adminOnly?: boolean;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { label: "Dashboard", href: "/", icon: LayoutDashboard },
  { label: "New analysis", href: "/analyses/new", icon: FilePlus2 },
  { label: "History", href: "/history", icon: History },
  { label: "Benchmarks", href: "/benchmarks", icon: BarChart3 },
  { label: "Settings", href: "/settings", icon: Settings },
  { label: "Admin", href: "/admin", icon: ShieldCheck, adminOnly: true },
];

export function navItemsFor(user: Pick<User, "role"> | null): NavItem[] {
  return NAV_ITEMS.filter((item) => !item.adminOnly || canOpenAdmin(user));
}

/** The item a path belongs to: "/" only exactly, the others also for pages below them. */
export function activeItem(pathname: string): NavItem | undefined {
  if (pathname === "/") return NAV_ITEMS[0];
  return NAV_ITEMS.find(
    (item) => item.href !== "/" && (pathname === item.href || pathname.startsWith(`${item.href}/`)),
  );
}

export interface Crumb {
  label: string;
  /** Missing on the last crumb, the current page. */
  href?: string;
}

/** Dashboard is the root; other pages show "Dashboard / <page>". */
export function breadcrumbFor(pathname: string): Crumb[] {
  const item = activeItem(pathname);
  if (!item) return [];
  if (item.href === "/") return [{ label: item.label }];
  return [{ label: "Dashboard", href: "/" }, { label: item.label }];
}
