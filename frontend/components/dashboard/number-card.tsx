import Link from "next/link";

import { cn } from "@/lib/utils";

const TICK_WIDTH = 8;

const LOOKS = {
  first: {
    card: "count-first border-count-edge text-count-text",
    label: "",
    number: "",
    on: "text-count-tick",
    off: "text-count-tick-off",
  },
  active: {
    card: "border-border bg-surface",
    label: "text-muted",
    number: "text-number-active",
    on: "text-tick-active",
    off: "text-tick-off",
  },
  uncertain: {
    card: "border-border bg-surface",
    label: "text-muted",
    number: "text-number-uncertain",
    on: "text-tick-uncertain",
    off: "text-tick-off",
  },
};

/** A count that leads to its scans in History. The marks under it repeat the number, as far as they reach. */
export function NumberCard({ label, value, href, look }: { label: string; value: number | undefined; href: string; look: keyof typeof LOOKS }) {
  const { card, label: labelLook, number, on, off } = LOOKS[look];
  return (
    <Link href={href} className={cn("group flex flex-col rounded-lg border p-5", card)}>
      <span className={cn("flex-1 text-sm group-hover:underline", labelLook)}>{label}</span>{" "}
      <span className={cn("mt-1.5 mb-3 text-count font-semibold", number)}>
        {value ?? (
          <>
            <span aria-hidden="true">-</span>
            <span className="sr-only">Not available</span>
          </>
        )}
      </span>
      <span aria-hidden="true" className={cn("ticks relative block overflow-hidden", off)}>
        <span className={cn("ticks absolute inset-y-0 left-0 max-w-full", on)} style={{ width: (value ?? 0) * TICK_WIDTH }} />
      </span>
    </Link>
  );
}
