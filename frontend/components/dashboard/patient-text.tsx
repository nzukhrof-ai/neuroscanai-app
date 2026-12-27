import type { PatientShown } from "@/lib/api/scans";

export const NOT_PROVIDED = "Not provided";
export const UNREADABLE = "Could not be read";

/** "Test Patient 003, ID TEST-0003" for the line under a title. */
export function patientLine({ name, patient_id, unreadable }: PatientShown): string {
  if (unreadable) return `Patient details: ${UNREADABLE.toLowerCase()}`;
  if (!name && !patient_id) return `Patient: ${NOT_PROVIDED.toLowerCase()}`;
  return `${name ?? "Name not provided"}, ${patient_id ? `ID ${patient_id}` : "ID not provided"}`;
}

/** The first column of a table: the name with the ID under it. */
export function PatientCell({ patient: { name, patient_id, unreadable } }: { patient: PatientShown }) {
  if (unreadable) return <span className="font-normal text-uncertain">{UNREADABLE}</span>;
  return (
    <>
      {name ? (
        <span className="line-clamp-2 font-medium wrap-anywhere" title={name}>
          {name}
        </span>
      ) : (
        <span className="font-normal text-muted">{NOT_PROVIDED}</span>
      )}
      {patient_id ? <span className="block text-13 font-normal wrap-anywhere text-muted">{patient_id}</span> : null}
    </>
  );
}
