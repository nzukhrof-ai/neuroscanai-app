"use client";

import { Download } from "lucide-react";
import { useState } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { OwnerDialog, type OwnerQuestion } from "@/components/auth/owner-dialog";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import { saveFile } from "@/lib/download";
import { canDeleteOwnAccount } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

const INSIDE = [
  "Your account details and sessions.",
  "Your own entries of the security log: sign-ins, password and two-factor changes. Failed sign-ins are listed without their network address, which may be somebody else's.",
  "Each scan as it is stored: the image without patient details, the tumor outline and the result.",
  "The patient details you entered, in a file of their own. They identify a person, so keep the download safe.",
  "Each report, as a PDF and as data, with those patient details at its top.",
];

const DELETED = [
  "Your account, with your sign-in, sessions and a linked Google account.",
  "Every scan, result and report, and the patient details you entered, with the keys that make the stored files readable.",
];

function Points({ items }: { items: string[] }) {
  return (
    <ul className="grid list-disc gap-1 pl-5">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

/** Export my data and delete my account (SECURITY.md section 11). Both ask for the password again. */
export function YourData() {
  const { client, user, deleteAccount } = useSession();
  const [asking, setAsking] = useState<"download" | "delete" | null>(null);
  const [saved, setSaved] = useState(false);

  const questions: Record<"download" | "delete", OwnerQuestion> = {
    download: {
      title: "Download your data",
      description: "Confirm that it is you. The file holds everything in your account.",
      action: "Download",
      busyText: "Preparing the file. With many scans this can take a few minutes. Keep this page open.",
      run: async (proof) => {
        const zip = await client.downloadBlob("/auth/me/export", proof);
        const day = new Date().toISOString().slice(0, 10);
        saveFile(`neuroscanai-data-${day}.zip`, zip, "application/zip");
        setSaved(true);
        setAsking(null);
      },
    },
    delete: {
      title: "Delete your account?",
      description: "Your account and all its scans, results and reports are deleted permanently.",
      action: "Delete my account",
      danger: true,
      understood: "I understand that this cannot be undone.",
      // The page guard then leads to the sign-in page, which says that it is done.
      run: deleteAccount,
    },
  };

  return (
    <div className="grid max-w-3xl gap-6">
      <PageHeader title="Your data" />
      <Panel title="Download your data">
        <div className="grid justify-items-start gap-4 p-4 text-sm text-text">
          <div className="grid gap-2">
            <p>One zip file with:</p>
            <Points items={INSIDE} />
          </div>
          <p className="text-13 text-muted">
            The files in the zip are not encrypted. Images can have names or dates printed into the picture, so check
            them before sharing.
          </p>
          <Button
            onClick={() => {
              setSaved(false);
              setAsking("download");
            }}
          >
            <Download aria-hidden="true" />
            Download my data
          </Button>
          <p role="status" className="text-13 text-muted empty:hidden">
            {saved ? "The file was handed to your browser to save." : null}
          </p>
        </div>
      </Panel>

      <Panel title="Delete your account">
        <div className="grid justify-items-start gap-4 p-4 text-sm text-text">
          <div className="grid gap-2">
            <p>Deleted at once and permanently, without a copy:</p>
            <Points items={DELETED} />
          </div>
          <p className="text-13 text-muted">
            The security log is kept. It then names you only by a random number that leads to nothing. Download your
            data first if you want to keep a copy.
          </p>
          {canDeleteOwnAccount(user) ? (
            <Button variant="danger" onClick={() => setAsking("delete")}>
              Delete my account
            </Button>
          ) : (
            <p className="text-13">
              An admin account cannot be deleted. Ask the system owner to change its role first.
            </p>
          )}
        </div>
      </Panel>

      <OwnerDialog question={asking && questions[asking]} onClose={() => setAsking(null)} />
    </div>
  );
}
