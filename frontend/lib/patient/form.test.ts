import { describe, expect, it } from "vitest";

import { TEST_DETAILS } from "@/e2e/support/synthetic-report";

import { detailsFrom, EMPTY_FORM, formFrom, isEmpty, problemsIn, type PatientForm } from "./form";

const form = (changes: Partial<PatientForm>): PatientForm => ({ ...EMPTY_FORM, ...changes });

describe("patient form", () => {
  it("is empty by default, and empty is fine", () => {
    expect(isEmpty(EMPTY_FORM)).toBe(true);
    expect(isEmpty(form({ name: "  " }))).toBe(true);
    expect(problemsIn(EMPTY_FORM)).toEqual({});
    expect(Object.values(detailsFrom(EMPTY_FORM)).every((value) => value === null)).toBe(true);
  });

  it("turns into what the API takes, and back", () => {
    expect(detailsFrom(formFrom(TEST_DETAILS))).toEqual(TEST_DETAILS);
    expect(detailsFrom(form({ name: "  Test \n Patient ", age: "0" }))).toMatchObject({ name: "Test Patient", age: 0 });
  });

  it("accepts Latin with accents, Greek and Cyrillic, and says so for the rest", () => {
    for (const name of ["José Übung-Müller", "Jose\u0301", "Ελένη", "Иван", "O'Test 2/3 (b), 5 m²"]) {
      expect(problemsIn(form({ name }))).toEqual({});
    }
    for (const name of ["\u0639\u0644\u06cc", "\u5f20", "Test \u0661"]) {
      expect(problemsIn(form({ name })).name).toMatch(/Use Latin, Greek or Cyrillic letters/);
    }
  });

  it("checks the age and the date", () => {
    for (const age of ["131", "-1", "4.5", "old"]) expect(problemsIn(form({ age })).age).toBeDefined();
    for (const age of ["0", "130", " 45 "]) expect(problemsIn(form({ age }))).toEqual({});
    for (const exam_date of ["2999-01-01", "1979-12-31"]) expect(problemsIn(form({ exam_date })).exam_date).toBeDefined();
    for (const exam_date of ["1980-01-01", "2020-02-29"]) expect(problemsIn(form({ exam_date }))).toEqual({});
  });
});
