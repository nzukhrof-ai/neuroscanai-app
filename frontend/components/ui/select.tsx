import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** The browser's own select: full keyboard use, and the phone's own picker on a phone. */
export function Select({ className, ...props }: ComponentProps<"select">) {
  return (
    <select
      className={cn(
        "h-8 rounded-md border border-border-strong bg-surface px-2 text-sm text-text",
        "focus-visible:border-focus focus-visible:outline-1 focus-visible:outline-offset-0",
        className,
      )}
      {...props}
    />
  );
}
