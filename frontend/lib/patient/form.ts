// The patient details as the form holds them: text in every box. The API checks everything again and
// has the last word (backend/app/schemas/patient_details.py, the same words).

import type { PatientDetails } from "@/lib/api/scans";

export type PatientField = keyof PatientDetails;
export type PatientForm = Record<PatientField, string>;
export type PatientProblems = Partial<Record<PatientField, string>>;

export const FIELD_LABELS: Record<PatientField, string> = {
  name: "Patient name",
  patient_id: "Patient ID",
  age: "Age in years",
  sex: "Sex",
  referring_doctor: "Referring doctor",
  exam_date: "Exam date",
  indication: "Clinical indication",
};
export const FIELDS = Object.keys(FIELD_LABELS) as PatientField[];

export const LENGTHS = { name: 120, patient_id: 64, referring_doctor: 120, indication: 500 } as const;

export const EMPTY_FORM: PatientForm = {
  name: "",
  patient_id: "",
  age: "",
  sex: "",
  referring_doctor: "",
  exam_date: "",
  indication: "",
};

const LETTERS = "Use Latin, Greek or Cyrillic letters: the PDF cannot print others yet.";
/** A letter, accent or digit of another alphabet. Other signs are left to the API. */
const OTHER_ALPHABET = /(?![\p{Script=Latin}\p{Script=Greek}\p{Script=Cyrillic}0-9ªº])[\p{L}\p{M}\p{Nd}]/u;

const tidy = (text: string) => text.normalize("NFC").trim().replace(/\s+/g, " ");

export const isEmpty = (form: PatientForm) => FIELDS.every((field) => tidy(form[field]) === "");

export function formFrom(details: Partial<PatientDetails>): PatientForm {
  const form = { ...EMPTY_FORM };
  for (const field of FIELDS) form[field] = String(details[field] ?? "");
  return form;
}

/** Only for a form without problems. */
export function detailsFrom(form: PatientForm): PatientDetails {
  const text = (field: PatientField) => tidy(form[field]) || null;
  return {
    name: text("name"),
    patient_id: text("patient_id"),
    age: text("age") === null ? null : Number(text("age")),
    sex: (form.sex || null) as PatientDetails["sex"],
    referring_doctor: text("referring_doctor"),
    indication: text("indication"),
    exam_date: text("exam_date"),
  };
}

/** Today where the user is, as YYYY-MM-DD. */
function today(): string {
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

export function problemsIn(form: PatientForm): PatientProblems {
  const problems: PatientProblems = {};
  for (const [field, length] of Object.entries(LENGTHS) as [keyof typeof LENGTHS, number][]) {
    const text = tidy(form[field]);
    if ([...text].length > length || OTHER_ALPHABET.test(text)) {
      problems[field] = `Use at most ${length} characters. ${LETTERS}`;
    }
  }
  const age = tidy(form.age);
  if (age !== "" && !(/^\d{1,3}$/.test(age) && Number(age) <= 130)) problems.age = "Enter whole years from 0 to 130.";
  const exam = form.exam_date;
  if (exam !== "" && !(/^\d{4}-\d{2}-\d{2}$/.test(exam) && exam >= "1900-01-01" && exam <= today())) {
    problems.exam_date = "Enter a date that is not in the future.";
  }
  return problems;
}
