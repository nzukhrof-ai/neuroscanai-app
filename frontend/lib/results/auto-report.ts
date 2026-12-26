// "Write the report when this analysis is finished" (D229), for scans started from New analysis in
// this tab. Kept in sessionStorage so that a reload does not forget it: only the scan's random id,
// nothing about the scan or the patient. Without storage the user asks for the report by hand.

const key = (scanId: string) => `ns_report_after:${scanId}`;

export function wantReport(scanId: string): void {
  try {
    sessionStorage.setItem(key(scanId), "1");
  } catch {
    // blocked or full
  }
}

export function isReportWanted(scanId: string): boolean {
  try {
    return sessionStorage.getItem(key(scanId)) !== null;
  } catch {
    return false;
  }
}

export function forgetReport(scanId: string): void {
  try {
    sessionStorage.removeItem(key(scanId));
  } catch {
    // blocked
  }
}
