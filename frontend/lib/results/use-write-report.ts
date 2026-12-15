"use client";

import { useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

/** Asks for the report of a finished scan, then calls `onAccepted`. */
export function useWriteReport(client: ApiClient, id: string, onAccepted: () => void) {
  const [state, setState] = useState<{ busy: boolean; problem: string | null }>({ busy: false, problem: null });
  const write = async () => {
    setState({ busy: true, problem: null });
    try {
      await scansApi(client).writeReport(id);
    } catch (error) {
      setState({ busy: false, problem: problemText(error) });
      return;
    }
    setState({ busy: false, problem: null });
    onAccepted();
  };
  return { ...state, write: () => void write() };
}
