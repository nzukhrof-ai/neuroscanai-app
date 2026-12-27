import { useId, type ReactNode } from "react";

/**
 * A titled section with one 1px border, the theme's card corners and no shadow (DESIGN.md), named by its heading for
 * screen readers. Used by the dashboard and the settings pages.
 */
export function Panel({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="rounded-lg border border-border bg-surface">
      <div className="flex h-11 items-center justify-between gap-4 border-b border-border px-4">
        <h2 id={id} className="text-sm font-medium text-text">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}
