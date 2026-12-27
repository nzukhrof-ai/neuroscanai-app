import type { ReactNode } from "react";

/**
 * What every page before sign-in has inside the one card of the layout: a large title, an optional line
 * under it and the body, then an optional line of links ("No account? Create one").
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
    <div>
      <h1 className="text-result font-semibold text-text">{title}</h1>
      {description ? <p className="mt-2 text-sm text-muted">{description}</p> : null}
      <div className="mt-5">{children}</div>
      {footer ? <p className="mt-5 text-center text-sm text-muted">{footer}</p> : null}
    </div>
  );
}

/** A link styled for text (accent colour, underline on hover). */
export const textLink = "font-medium text-accent-text hover:underline";
