/** A determinate progress bar (0 to 1), in the bar at the bottom of New analysis. Show the numbers as text next to it. */
export function Progress({ value, label }: { value: number; label: string }) {
  const percent = Math.round(Math.min(Math.max(value, 0), 1) * 100);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      className="h-2.5 overflow-hidden rounded-full bg-send-track"
    >
      <div className="h-full rounded-full bg-send-fill" style={{ width: `${percent}%` }} />
    </div>
  );
}
