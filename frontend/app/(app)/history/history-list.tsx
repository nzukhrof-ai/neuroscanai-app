"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useId, useState, type ReactNode } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { DeleteScanDialog } from "@/components/scans/delete-scan-dialog";
import { ScansTable, testModelText } from "@/components/scans/scans-table";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import type { ScanFilters, ScanListItem } from "@/lib/api/scans";
import { filterQuery, filtersFrom } from "@/lib/results/scan-filters";
import { TUMOR_NAMES, whenText } from "@/lib/results/texts";
import { useScanList } from "@/lib/results/use-scan-list";
import { useSession } from "@/lib/session/session-provider";

const PAGE_SIZE = 25;

function Filters({ filters, onChange }: { filters: ScanFilters; onChange: (filters: ScanFilters) => void }) {
  const id = useId();
  return (
    <div className="flex flex-wrap items-center gap-x-7 gap-y-3">
      <div className="flex items-center gap-2">
        <Label htmlFor={`${id}-status`}>Status</Label>
        <Select
          id={`${id}-status`}
          className="h-11 w-55 px-3.5 sm:w-auto"
          value={filters.status ?? ""}
          onChange={(event) =>
            onChange({ ...filters, status: (event.target.value || undefined) as ScanFilters["status"] })
          }
        >
          <option value="">All</option>
          <option value="active">Waiting or being analysed</option>
          <option value="done">Analysed</option>
          <option value="failed">Failed</option>
          <option value="rejected">Not accepted</option>
        </Select>
      </div>
      <div className="flex items-center gap-2">
        <Label htmlFor={`${id}-result`}>Result</Label>
        <Select
          id={`${id}-result`}
          className="h-11 w-55 px-3.5 sm:w-auto"
          value={filters.result ?? ""}
          onChange={(event) =>
            onChange({ ...filters, result: (event.target.value || undefined) as ScanFilters["result"] })
          }
        >
          <option value="">All</option>
          {Object.entries(TUMOR_NAMES).map(([value, name]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex items-center gap-2">
        <Checkbox
          id={`${id}-uncertain`}
          checked={filters.uncertain ?? false}
          onCheckedChange={(checked) => onChange({ ...filters, uncertain: checked === true })}
        />
        <Label htmlFor={`${id}-uncertain`}>Uncertain only</Label>
      </div>
    </div>
  );
}

/** Every scan of one's own, newest first. The filters live in the address. */
export function HistoryList() {
  const { client } = useSession();
  const router = useRouter();
  const filters = filtersFrom(useSearchParams());
  const filtered = filterQuery(filters) !== "";
  const list = useScanList(client, filters, PAGE_SIZE, true);
  const [toDelete, setToDelete] = useState<ScanListItem | null>(null);
  const [deleted, setDeleted] = useState(false);
  const titleId = useId();

  function show(next: ScanFilters) {
    const query = filterQuery(next);
    setDeleted(false);
    router.replace(query ? `/history?${query}` : "/history", { scroll: false });
  }

  let content: ReactNode;
  if (list.state === "loading") {
    content = <p className="px-5.5 pb-8 text-sm text-muted">Loading your analyses</p>;
  } else if (list.state === "problem") {
    content = (
      <div className="grid justify-items-start gap-3 px-5.5 pb-5.5">
        <Alert tone="error">
          <AlertDescription className="text-text">The list could not be loaded. {list.problem}</AlertDescription>
        </Alert>
        <Button variant="soft" size="xl" onClick={list.reload}>
          Try again
        </Button>
      </div>
    );
  } else if (list.scans.length === 0 && !list.hasMore) {
    content = (
      <div className="px-5.5 pb-8">
        <p className="text-sm text-muted">{filtered ? "No analyses match these filters." : "No analyses yet."}</p>
        {filtered ? (
          <Button variant="soft" size="xl" className="mt-3" onClick={() => show({})}>
            Clear filters
          </Button>
        ) : (
          <Button asChild variant="soft" size="xl" className="mt-3">
            <Link href="/analyses/new">New analysis</Link>
          </Button>
        )}
      </div>
    );
  } else {
    content = <ScansTable scans={list.scans} label="Your analyses" onDelete={setToDelete} />;
  }
  const testModel = testModelText(list.scans);

  return (
    <div className="grid grid-cols-1 gap-4">
      <PageHeader
        title="History"
        large
        note="Every scan you uploaded, with its result and report"
        actions={
          <Button asChild size="xl">
            <Link href="/analyses/new">New analysis</Link>
          </Button>
        }
      />
      <Filters filters={filters} onChange={show} />
      {testModel ? (
        <Alert tone="info">
          <AlertDescription className="text-text">{testModel}</AlertDescription>
        </Alert>
      ) : null}
      <section aria-labelledby={titleId} className="min-w-0 overflow-clip rounded-lg border border-border bg-surface">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-5.5 pt-5.5 pb-4.5">
          <h2 id={titleId} className="text-title font-semibold text-text">
            Your analyses
          </h2>
          <p role="status" className="text-sm text-muted">
            {deleted ? "Scan deleted. " : ""}
            {list.state === "ready" && list.total > 0 ? `Showing ${list.scans.length} of ${list.total}` : ""}
          </p>
        </div>
        {content}
      </section>
      {list.state === "ready" && list.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{list.problem}</AlertDescription>
        </Alert>
      ) : null}
      {list.hasMore ? (
        <Button variant="soft" size="xl" className="justify-self-start" loading={list.loadingMore} onClick={list.loadMore}>
          Show more
        </Button>
      ) : null}
      <DeleteScanDialog
        client={client}
        scan={toDelete ? { id: toDelete.id, when: whenText(toDelete.created_at) } : null}
        onClose={() => setToDelete(null)}
        onDeleted={(id) => {
          list.remove(id);
          setToDelete(null);
          setDeleted(true);
        }}
      />
    </div>
  );
}
