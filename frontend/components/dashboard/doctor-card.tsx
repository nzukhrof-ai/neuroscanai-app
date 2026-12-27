import { ChartNoAxesColumn, CircleCheck, Clock, Ellipsis, User as UserIcon, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import type { User } from "@/lib/api/auth";
import type { LatestPatient, ScanSummary } from "@/lib/api/scans";
import { canReviewReports, roleLabel } from "@/lib/session/access";

import { UNREADABLE } from "./patient-text";

/** Uploading a photo is not possible yet, so everyone has the grey figure. */
function Figure() {
  return (
    <div
      role="img"
      aria-label="No photo"
      className="flex h-27 w-27 shrink-0 items-end justify-center overflow-hidden rounded-2xl bg-figure-bg text-figure"
    >
      <svg width="96" height="100" viewBox="0 0 96 100" fill="currentColor" aria-hidden="true">
        <circle cx="48" cy="36" r="21" />
        <path d="M8 100c0-24 17-37 40-37s40 13 40 37z" />
      </svg>
    </div>
  );
}

function Fact({ icon: Icon, term, children }: { icon: LucideIcon; term: string; children: string }) {
  return (
    <div className="min-w-0 rounded-xl bg-surface-muted px-2.5 py-2.5 text-13">
      <dt className="flex items-center gap-1.5 text-muted">
        <Icon className="size-3.5 shrink-0" aria-hidden="true" />
        {term}
      </dt>
      <dd className="mt-0.5 font-semibold text-text">{children}</dd>
    </div>
  );
}

const reports = (count: number | undefined) => (count === undefined ? "Not available" : `${count} ${count === 1 ? "report" : "reports"}`);

/** Who referred the patient of the latest 3D scan. The label says so: it is not about the user (D232). */
function ReferredBy({ patient }: { patient: LatestPatient | null }) {
  if (!patient?.referring_doctor && !patient?.unreadable) return null;
  return (
    <p className="rounded-xl bg-surface-muted px-3 py-2.5 text-13 text-muted">
      Referred by (latest 3D scan):{" "}
      <span className={patient.unreadable ? "font-medium text-uncertain" : "font-semibold wrap-anywhere text-text"}>
        {patient.unreadable ? UNREADABLE : patient.referring_doctor}
      </span>
    </p>
  );
}

/** The user: name, role and how many reports wait for them. Only what the app really knows (D231). */
export function DoctorCard({ user, summary, latestPatient }: { user: User; summary: ScanSummary | null; latestPatient: LatestPatient | null }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3.5 rounded-lg border border-border bg-surface px-5.5 py-5">
      <div className="flex items-stretch gap-4.5">
        <Figure />
        <div className="flex min-w-0 flex-1 flex-col justify-between gap-2">
          <div className="flex justify-between gap-2.5">
            <div className="min-w-0">
              <h2 id={id} className="text-name font-semibold wrap-anywhere text-text">
                {user.full_name ?? user.email}
              </h2>
              {user.full_name ? null : (
                <Link href="/settings/profile" className="text-accent-text hover:underline">
                  Add your full name
                </Link>
              )}
            </div>
            <Link
              href="/settings"
              aria-label="Open settings"
              className="flex size-11 shrink-0 items-center justify-center rounded-full border border-border bg-surface-muted text-text hover:bg-surface-hover"
            >
              <Ellipsis className="size-4.5" aria-hidden="true" />
            </Link>
          </div>
          <ReferredBy patient={latestPatient} />
        </div>
      </div>
      <dl className="grid grid-cols-[repeat(auto-fit,minmax(100px,1fr))] gap-2.5">
        <Fact icon={UserIcon} term="Role">
          {roleLabel(user.role)}
        </Fact>
        <Fact icon={ChartNoAxesColumn} term="Analyses">
          {summary ? `${summary.analysed_since} this month` : "Not available"}
        </Fact>
        {/* Only a clinician can approve a report (D212). */}
        {canReviewReports(user) ? (
          <>
            <Fact icon={Clock} term="To review">
              {reports(summary?.to_review)}
            </Fact>
            <Fact icon={CircleCheck} term="Approved">
              {reports(summary?.approved)}
            </Fact>
          </>
        ) : null}
      </dl>
    </section>
  );
}
