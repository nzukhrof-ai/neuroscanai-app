/**
 * A group of choices of which one is chosen, in one rounded track (D234): tabs, planes and sequences.
 * The chosen one is `data-state="active"` (a tab) or `aria-pressed` (a button).
 */
export const SEGMENT_GROUP = "flex w-fit max-w-full flex-wrap gap-0.5 rounded-nav bg-segment p-[3px]";
export const SEGMENT_ITEM =
  "inline-flex h-11 items-center justify-center rounded-button px-4.5 text-sm font-medium text-muted hover:text-text " +
  "aria-pressed:bg-segment-on aria-pressed:text-segment-on-text " +
  "data-[state=active]:bg-segment-on data-[state=active]:text-segment-on-text";
