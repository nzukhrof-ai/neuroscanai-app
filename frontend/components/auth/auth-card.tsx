import type { ReactNode } from "react";

/**
 * The narrow column every page before sign-in uses: a card with a large title, an optional line under
 * it and the body, then an optional line of links under the panel ("No account? Create one").
 */
export function AuthCard({
  title,
  description,
  footer,
  children,
}: {
  title: string;
  description?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="mx-auto w-full max-w-105">
      <div className="rounded-lg border border-border bg-surface p-5.5 sm:p-7.5">
        <h1 className="text-result font-semibold text-text">{title}</h1>
        {description ? <p className="mt-1 text-sm text-muted">{description}</p> : null}
        <div className="mt-4.5">{children}</div>
      </div>
      {footer ? <p className="mt-5 text-center text-sm text-muted">{footer}</p> : null}
    </div>
  );
}

/** A link styled for text (accent colour, underline on hover). */
export const textLink = "font-medium text-accent-text hover:underline";
