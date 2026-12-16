"use client";

import { Download } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import { problemText } from "@/lib/api/errors";
import { saveFile } from "@/lib/download";
import { useSession } from "@/lib/session/session-provider";

const INSIDE = [
  "Your account details and sessions.",
  "Each scan as it is stored: the image without patient details, the tumor outline and the result.",
  "Each report, as a PDF and as data.",
];

type State = { step: "ready" | "busy" | "saved" } | { step: "failed"; problem: string };

/** Export my data (SECURITY.md section 11). Deleting the account joins this page later (M7). */
export function YourData() {
  const { client } = useSession();
  const [state, setState] = useState<State>({ step: "ready" });

  async function download() {
    setState({ step: "busy" });
    try {
      const zip = await client.downloadBlob("/auth/me/export");
      const day = new Date().toISOString().slice(0, 10);
      saveFile(`neuroscanai-data-${day}.zip`, zip, "application/zip");
      setState({ step: "saved" });
    } catch (error) {
      setState({ step: "failed", problem: problemText(error) });
    }
  }

  return (
    <div className="grid max-w-3xl gap-6">
      <h1 className="text-xl font-semibold text-text">Your data</h1>
      <Panel title="Download your data">
        <div className="grid justify-items-start gap-4 p-4 text-sm text-text">
          <div className="grid gap-2">
            <p>One zip file with:</p>
            <ul className="grid list-disc gap-1 pl-5">
              {INSIDE.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
          <p className="text-13 text-muted">
            The files in the zip are not encrypted. Images can have names or dates printed into the picture, so check
            them before sharing. The security log is not included.
          </p>
          {state.step === "failed" ? (
            <Alert tone="error" className="w-full">
              <AlertTitle>Your data was not downloaded</AlertTitle>
              <AlertDescription className="text-text">{state.problem}</AlertDescription>
            </Alert>
          ) : null}
          <Button onClick={() => void download()} loading={state.step === "busy"}>
            {state.step === "busy" ? null : <Download aria-hidden="true" />}
            Download my data
          </Button>
          <p role="status" className="text-13 text-muted empty:hidden">
            {state.step === "busy"
              ? "Preparing the file. With many scans this can take a few minutes. Keep this page open."
              : state.step === "saved"
                ? "The file was handed to your browser to save."
                : null}
          </p>
        </div>
      </Panel>
    </div>
  );
}
