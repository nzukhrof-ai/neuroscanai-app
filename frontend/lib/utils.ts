import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// tailwind-merge must know our own font sizes, or it would treat them as colours and
// drop them, or a real text colour next to them.
const twMerge = extendTailwindMerge({
  extend: { classGroups: { "font-size": [{ text: ["13", "title", "name", "count", "greeting", "headline", "result"] }] } },
});

/** Join class names; later Tailwind classes win over earlier ones of the same kind. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
