import { deflateSync, zipSync } from "fflate";
import { describe, expect, it } from "vitest";

import { dicomSlice, TEST_PATIENT } from "@/e2e/support/synthetic-dicom";

import { ageInYears, isoDate, patientTags, personName, readPatientTags } from "./dicom-tags";
import type { Selection } from "./selection";

// Made-up people only.
const FOUND = {
  name: "Test Patient 001",
  patient_id: "TEST-0001",
  age: 45,
  sex: "female",
  referring_doctor: "Dr. Example",
  exam_date: "2026-12-20",
};
const slice = (patient = TEST_PATIENT) => new Uint8Array(dicomSlice(0, 16, "T1C", patient));
const text = (value: string) => new TextEncoder().encode(value);
const join = (...parts: Uint8Array[]) => new Uint8Array(parts.flatMap((part) => [...part]));

/** An element without a type, as in an implicit VR file. */
function implicit(group: number, number: number, value: Uint8Array, length = value.length): Uint8Array {
  const head = new DataView(new ArrayBuffer(8));
  head.setUint16(0, group, true);
  head.setUint16(2, number, true);
  head.setUint32(4, length, true);
  return join(new Uint8Array(head.buffer), value);
}
/** The start of a DICOM file written with this transfer syntax. */
function file(syntax: string, ...dataset: Uint8Array[]): Uint8Array {
  const uid = text(syntax.length % 2 ? `${syntax}\0` : syntax);
  const meta = new Uint8Array([2, 0, 0x10, 0, 0x55, 0x49, uid.length, 0]);
  return join(new Uint8Array(128), text("DICM"), meta, uid, ...dataset);
}

describe("patient details from a DICOM file", () => {
  it("reads the tags; the date of birth only becomes an age", () => {
    const tags = patientTags(slice());
    expect(tags).toEqual(FOUND);
    expect(JSON.stringify(tags)).not.toContain("1981");
  });

  it("leaves out what the file does not say", () => {
    expect(patientTags(slice({ name: "", id: "TEST-2" }))).toEqual({
      name: null,
      patient_id: "TEST-2",
      age: null,
      sex: null,
      referring_doctor: null,
      exam_date: null,
    });
    expect(patientTags(slice({ name: "", id: "" }))).toBeNull();
  });

  it("reads files without types, and steps over sequences that do not say how long they are", () => {
    const item = implicit(0xfffe, 0xe000, implicit(0x0010, 0x0010, text("WRONG^ONE ")), 0xffffffff);
    const ends = [implicit(0xfffe, 0xe00d, text("")), implicit(0xfffe, 0xe0dd, text(""))];
    const sequence = implicit(0x0008, 0x1140, join(item, ...ends), 0xffffffff);
    const bytes = file("1.2.840.10008.1.2", sequence, implicit(0x0010, 0x0010, text("001^Test")));
    expect(patientTags(bytes)?.name).toBe("Test 001");
  });

  it("reads accents only when the file names its alphabet", () => {
    const name = (charset: string | undefined, value: Uint8Array) => {
      const parts = [implicit(0x0010, 0x0010, value)];
      if (charset) parts.unshift(implicit(0x0008, 0x0005, text(charset)));
      return patientTags(file("1.2.840.10008.1.2", ...parts))?.name ?? null;
    };
    const latin = new Uint8Array([0xdc, ...text("bung^Test")]);
    expect(name("ISO_IR 100", latin)).toBe("Test Übung");
    expect(name("ISO_IR 192", text("Übung^Test"))).toBe("Test Übung");
    expect(name("ISO_IR 192", latin)).toBeNull(); // not what the file says it is
    expect(name(undefined, latin)).toBeNull();
    expect(name("ISO 2022 IR 87", new Uint8Array([0x1b, 0x24, 0x42, 0x3b, 0x33]))).toBeNull();
  });

  it("a cut off or damaged file, or another kind of file, does not fail", () => {
    const whole = slice();
    for (let length = 0; length < 700; length += 1) expect(() => patientTags(whole.subarray(0, length))).not.toThrow();
    expect(patientTags(text("not a DICOM file".repeat(20)))).toBeNull();
    expect(patientTags(file("1.2.840.10008.1.2.1.99", deflateSync(text("x"))))).toBeNull();
  });

  it("names, dates and ages", () => {
    expect(personName("Example^Test^M^Dr.^Jr.")).toBe("Dr. Test M Example Jr.");
    expect(personName("Test Patient 001")).toBe("Test Patient 001");
    expect(personName("Example^Test=other=letters")).toBe("Test Example");
    expect([isoDate("20261220"), isoDate("20260230"), isoDate("2026"), isoDate("")]).toEqual(["2026-12-20", null, null, null]);
    expect(ageInYears("045Y", null, null)).toBe(45);
    expect(ageInYears("018M", null, null)).toBe(1);
    expect(ageInYears("010D", null, null)).toBe(0);
    expect(ageInYears("", "1981-12-20", "2026-12-20")).toBe(45);
    expect(ageInYears("", "1981-12-21", "2026-12-20")).toBe(44);
    expect(ageInYears("", "1981-12-21", null)).toBeNull(); // unknown on which day
    expect(ageInYears("", "2027-01-01", "2026-12-20")).toBeNull();
  });
});

describe("the chosen files", () => {
  const of = (name: string, ...bytes: Uint8Array[]) => new File(bytes as BlobPart[], name);
  const zip = (entries: Record<string, Uint8Array>, level: 0 | 6): Selection => {
    const packed = of("series.zip", zipSync(entries, { level }));
    return { kind: "file", file: packed, format: "dicom_zip", bytes: packed.size, skipped: 0 };
  };

  it("reads the first slice of a series", async () => {
    const files = [of("a", slice()), of("b", slice({ name: "SOMEONE^ELSE" }))];
    expect(await readPatientTags({ kind: "series", files, bytes: 1, skipped: 0 })).toEqual(FOUND);
  });

  it.each([0, 6] as const)("looks inside a zip (compression %i), past files that are no slice", async (level) => {
    const entries = {
      "case/DICOMDIR": slice({ name: "INDEX^OF THE DISC" }),
      "case/README.TXT": text("Viewer instructions"),
      "case/IM1": slice(),
    };
    expect(await readPatientTags(zip(entries, level))).toEqual(FOUND);
    expect(await readPatientTags(zip({ "note.txt": text("nothing") }, level))).toBeNull();
  });

  it("NIfTI has none, and a broken zip does not fail", async () => {
    const nifti = of("t1c.nii", new Uint8Array(400));
    expect(await readPatientTags({ kind: "file", file: nifti, format: "nifti", bytes: 400, skipped: 0 })).toBeNull();
    const broken = of("x.zip", new Uint8Array([0x50, 0x4b, 3, 4, 9, 9, 9]), new Uint8Array(100).fill(7));
    expect(await readPatientTags({ kind: "file", file: broken, format: "dicom_zip", bytes: 1, skipped: 0 })).toBeNull();
  });
});
