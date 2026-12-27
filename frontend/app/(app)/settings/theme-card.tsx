import { SectionCard } from "@/components/analysis/section-card";
import { ThemeSwitch } from "@/components/theme-switch";

/** The same choice as in the account menu (D235). */
export function ThemeCard({ className }: { className?: string }) {
  return (
    <SectionCard title="Theme" className={className}>
      <p className="mt-3.5 text-sm text-muted">Used on this device.</p>
      <ThemeSwitch className="mt-3.5" />
    </SectionCard>
  );
}
