import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

// A message box. The colour supports the words; it never replaces them (DESIGN.md).
const alertVariants = cva("rounded-md border px-3 py-2.5 text-13", {
  variants: {
    tone: {
      info: "border-border bg-surface-muted text-text",
      success: "border-verified-border bg-verified-bg text-text [&_[data-slot=alert-title]]:text-verified",
      warning: "border-uncertain-border bg-uncertain-bg text-text [&_[data-slot=alert-title]]:text-uncertain",
      error: "border-error-border bg-error-bg text-text [&_[data-slot=alert-title]]:text-error",
    },
  },
  defaultVariants: { tone: "info" },
});

export interface AlertProps extends ComponentProps<"div">, VariantProps<typeof alertVariants> {}

/** Errors and warnings are announced to screen readers straight away (role="alert"). */
export function Alert({ className, tone, role, ...props }: AlertProps) {
  const urgent = tone === "error" || tone === "warning";
  return (
    <div
      role={role ?? (urgent ? "alert" : "status")}
      className={cn(alertVariants({ tone }), className)}
      {...props}
    />
  );
}

export function AlertTitle({ className, ...props }: ComponentProps<"p">) {
  return <p data-slot="alert-title" className={cn("font-medium", className)} {...props} />;
}

export function AlertDescription({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("text-muted [p+&]:mt-0.5", className)} {...props} />;
}
