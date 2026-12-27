import { SectionCard } from "@/components/analysis/section-card";
import { cn } from "@/lib/utils";

const DASH = "A dash marks";

/**
 * What the marks beside the sentences mean (D234). The words about the green mark and the dash are the
 * API's own, the same as on the PDF, so the two can never say different things.
 */
export function MarksCard({ note }: { note: string }) {
  const at = note.indexOf(DASH);
  const green = at > 0 ? note.slice(0, at).trim() : note;
  const marks = [
    { name: "Location verified", text: green, colour: "bg-verified" },
    { name: "Location contradicted", text: "The outline shows something else.", colour: "bg-error" },
    { name: "Cannot verify", text: "The outline cannot decide it.", colour: "bg-unverifiable" },
    ...(at > 0 ? [{ name: "Dash", text: note.slice(at), colour: null }] : []),
  ];
  return (
    <SectionCard title="What the marks mean" className="flex-1">
      <ul className="mt-3 text-sm">
        {marks.map(({ name, text, colour }) => (
          <li key={name} className="grid grid-cols-[0.625rem_minmax(0,1fr)] gap-x-3 border-t border-border py-2.5">
            {colour ? (
              <span aria-hidden="true" className={cn("mt-1.25 size-2.5 rounded-xs", colour)} />
            ) : (
              <span aria-hidden="true">{"\u2013"}</span>
            )}
            <div>
              <p className="font-medium text-text">{name}</p>
              <p className="mt-0.5 text-13 text-muted">{text}</p>
            </div>
          </li>
        ))}
      </ul>
    </SectionCard>
  );
}
