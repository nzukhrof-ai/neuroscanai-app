import { Alert, AlertTitle } from "@/components/ui/alert";

/** While a stand-in checks the reports: on every result and report page, never closable. */
export function TestBanner({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return (
    <Alert tone="warning" role="note" data-testid="test-banner">
      <AlertTitle>{text}</AlertTitle>
    </Alert>
  );
}
