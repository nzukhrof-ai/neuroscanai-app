import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export function Input({ className, type, ...props }: ComponentProps<"input">) {
  return (
    <input
      type={type ?? "text"}
      className={cn(
        "h-(--field-height,36px) w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 text-sm text-text",
        "placeholder:text-subtle disabled:cursor-not-allowed disabled:opacity-50",
        "focus-visible:border-focus focus-visible:outline-1 focus-visible:outline-offset-0",
        "aria-invalid:border-error aria-invalid:focus-visible:outline-error",
        className,
      )}
      {...props}
    />
  );
}
