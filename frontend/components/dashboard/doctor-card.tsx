import { Camera, ChartNoAxesColumn, CircleCheck, Clock, Ellipsis, User as UserIcon, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import { PhotoEditor } from "@/components/profile/photo-editor";
import { ProfilePhoto } from "@/components/profile/profile-photo";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import type { User } from "@/lib/api/auth";
import type { ScanSummary } from "@/lib/api/scans";
import { canReviewReports, roleLabel } from "@/lib/session/access";

/** The picture is a button: it opens the same choice as Settings (D248). */
function PhotoButton({ user }: { user: User }) {
  const has = user.photo_changed_at !== null;
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button
          type="button"
          aria-label={has ? "Change your profile photo" : "Add a profile photo"}
          className="group relative shrink-0 rounded-2xl"
        >
          <ProfilePhoto user={user} />
          <span
            aria-hidden="true"
            className="absolute right-1.5 bottom-1.5 flex size-7 items-center justify-center rounded-full border border-border bg-surface text-text group-hover:bg-surface-hover"
          >
            <Camera className="size-4" />
          </span>
        </button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Profile photo</DialogTitle>
          <DialogDescription className="sr-only">Add, change or remove your own photo.</DialogDescription>
        </DialogHeader>
        <PhotoEditor user={user} />
        <DialogFooter className="mt-1">
          <DialogClose asChild>
            <Button variant="soft" size="xl">
              Done
            </Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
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

/** The user: name, role and how many reports wait for them. Only what the app really knows (D231). */
export function DoctorCard({ user, summary }: { user: User; summary: ScanSummary | null }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3.5 rounded-lg border border-border bg-surface px-5.5 py-5">
      <div className="flex items-stretch gap-4.5">
        <PhotoButton user={user} />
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
