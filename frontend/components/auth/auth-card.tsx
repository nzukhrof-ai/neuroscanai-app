import type { ReactNode } from "react";

/**
 * The narrow column every sign-in page uses: a bordered panel with a title, an optional line under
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
    <div className="mx-auto w-full max-w-sm">
      <div className="rounded-lg border border-border bg-surface p-6">
        <h1 className="text-xl font-semibold text-text">{title}</h1>
        {description ? <p className="mt-1 text-sm text-muted">{description}</p> : null}
        <div className="mt-6">{children}</div>
      </div>
      {footer ? <p className="mt-4 text-center text-13 text-muted">{footer}</p> : null}
    </div>
  );
}

/** A link styled for text (accent colour, underline on hover). */
export const textLink = "font-medium text-accent-text hover:underline";
