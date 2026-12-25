"use client";

import { useCallback, useRef, useState } from "react";

import { readPatientTags } from "@/lib/upload/dicom-tags";
import type { Selection } from "@/lib/upload/selection";

import {
  EMPTY_FORM,
  FIELDS,
  formFrom,
  isEmpty,
  problemsIn,
  type PatientField,
  type PatientForm,
  type PatientProblems,
} from "./form";

interface State {
  form: PatientForm;
  /** The fields that still hold what the DICOM file said, unchanged. */
  fromFile: PatientField[];
  /** The file was exchanged while typed values were there: they may be another patient's. */
  checkAgain: boolean;
  problems: PatientProblems;
}

const START: State = { form: EMPTY_FORM, fromFile: [], checkAgain: false, problems: {} };

/** The patient details of an upload, filled in from a DICOM file for the clinician to check (D207). */
export function usePatientForm() {
  const [state, setState] = useState(START);
  const file = useRef<Selection | null>(null);
  /** The reading of a file whose answer may still be used. */
  const reading = useRef(0);

  /**
   * Another file may be another patient. What came from the old file goes; what the clinician typed
   * or changed stays, with a note to check it.
   */
  const fileChanged = useCallback((selection: Selection | null) => {
    if (selection === file.current) return;
    const exchanged = file.current !== null;
    file.current = selection;
    reading.current += 1;
    const mine = reading.current;
    if (exchanged) {
      setState((before) => {
        const form = { ...before.form };
        const problems = { ...before.problems };
        for (const field of before.fromFile) {
          form[field] = "";
          delete problems[field];
        }
        return { form, fromFile: [], problems, checkAgain: !isEmpty(form) };
      });
    }
    if (!selection) return;
    void readPatientTags(selection).then((tags) => {
      if (!tags || reading.current !== mine) return;
      const found = formFrom(tags);
      setState((before) => {
        const fields = FIELDS.filter((field) => found[field] !== "" && before.form[field] === "");
        const form = { ...before.form };
        for (const field of fields) form[field] = found[field];
        return { ...before, form, fromFile: fields };
      });
    });
  }, []);

  const change = useCallback((field: PatientField, value: string) => {
    setState((before) => ({
      form: { ...before.form, [field]: value },
      fromFile: before.fromFile.filter((one) => one !== field),
      checkAgain: false,
      problems: { ...before.problems, [field]: undefined },
    }));
  }, []);

  const showProblems = useCallback(
    (problems: PatientProblems) => setState((before) => ({ ...before, problems })),
    [],
  );

  /** Whether it can be sent; otherwise each wrong field says why. */
  const check = useCallback(() => {
    reading.current += 1; // nothing the clinician has not seen may be filled in from here on
    const problems = problemsIn(state.form);
    showProblems(problems);
    return Object.keys(problems).length === 0;
  }, [showProblems, state.form]);

  return { ...state, fileChanged, change, check, showProblems };
}
