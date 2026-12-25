import { describe, expect, it } from "vitest";

import { safeNext } from "./safe-next";
import { activeItem, breadcrumbFor, NAV_ITEMS, navItemsFor, RESEARCH } from "./nav";

const labels = (role: "clinician" | "researcher" | "admin" | null) =>
  navItemsFor(role ? { role } : null).map((item) => item.label);

describe("navigation", () => {
  it("lists the DESIGN.md items in order, Report trail only for clinicians and Admin only for admins", () => {
    const everyone = ["Dashboard", "New analysis", "History", "Settings"];
    expect(labels("clinician")).toEqual(["Dashboard", "New analysis", "History", "Report trail", "Settings"]);
    expect(labels("researcher")).toEqual(everyone);
    expect(labels(null)).toEqual(everyone);
    expect(labels("admin")).toEqual([...everyone, "Admin"]);
  });

  it("never uses an API path for a page (D75)", () => {
    for (const href of [...NAV_ITEMS.map((item) => item.href), RESEARCH]) expect(safeNext(href)).toBe(href);
  });

  it("marks the item a page belongs to; Dashboard only on the root", () => {
    expect(activeItem("/")?.label).toBe("Dashboard");
    expect(activeItem("/analyses/new")?.label).toBe("New analysis");
    expect(activeItem("/history")?.label).toBe("History");
    expect(activeItem("/settings/security")?.label).toBe("Settings");
    expect(activeItem("/analyses/00000000-0000-4000-8000-0000000000aa")?.label).toBe("History");
    expect(activeItem("/analyses/00000000-0000-4000-8000-0000000000aa/report")?.label).toBe("History");
    expect(activeItem("/historyx")).toBeUndefined();
    expect(activeItem("/unknown")).toBeUndefined();
  });

  it("shows only the page's own name for sidebar pages", () => {
    expect(breadcrumbFor("/")).toEqual([{ label: "Dashboard" }]);
    expect(breadcrumbFor("/report-trail")).toEqual([{ label: "Report trail" }]);
    // The Research page is reached from the dashboard and is no sidebar item (D219).
    expect(breadcrumbFor("/research")).toEqual([{ label: "Dashboard", href: "/" }, { label: "Research" }]);
    expect(breadcrumbFor("/analyses/new")).toEqual([{ label: "New analysis" }]);
    expect(breadcrumbFor("/analyses/00000000-0000-4000-8000-0000000000aa")).toEqual([
      { label: "History", href: "/history" },
      { label: "Analysis result" },
    ]);
    expect(breadcrumbFor("/unknown")).toEqual([]);
  });

  it("leads from a report back to its result", () => {
    expect(breadcrumbFor("/analyses/00000000-0000-4000-8000-0000000000aa/report")).toEqual([
      { label: "History", href: "/history" },
      { label: "Analysis result", href: "/analyses/00000000-0000-4000-8000-0000000000aa" },
      { label: "Report" },
    ]);
  });

  it("shows the trail for a nested page", () => {
    const subpages = { "/settings/security": "Security" };
    expect(breadcrumbFor("/settings/security", subpages)).toEqual([
      { label: "Settings", href: "/settings" },
      { label: "Security" },
    ]);
    // A nested page without a name yet falls back to its section.
    expect(breadcrumbFor("/settings/other", subpages)).toEqual([{ label: "Settings" }]);
  });
});
