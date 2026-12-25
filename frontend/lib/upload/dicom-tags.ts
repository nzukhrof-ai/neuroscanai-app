// Reads who the patient is from a DICOM file, on this computer, so the form can be filled in for the
// clinician to check (D207). Only the first slice is read, and of it only the few tags below. Nothing
// is sent from here. NIfTI, PNG and JPEG have no such tags.
//
// Anything odd (a damaged file, letters whose alphabet is not stated) gives an empty field, never a guess.

import { Unzip, UnzipInflate } from "fflate";

import type { PatientDetails } from "@/lib/api/scans";

import type { Selection } from "./selection";

export type PatientTags = Partial<PatientDetails>;

/** The patient tags are near the start of a file, far before the pixels. */
const HEAD_BYTES = 256 * 1024;
const ZIP_STEP = 64 * 1024;
/** How far into a zip to look for the first slice. */
const ZIP_LOOK = 32 * 1024 * 1024;

const TRANSFER_SYNTAX = 0x00020010;
const CHARSET = 0x00080005;
const STUDY_DATE = 0x00080020;
const REFERRING = 0x00080090;
const NAME = 0x00100010;
const ID = 0x00100020;
const BIRTH_DATE = 0x00100030;
const SEX = 0x00100040;
const AGE = 0x00101010;
const WANTED = new Set([CHARSET, STUDY_DATE, REFERRING, NAME, ID, BIRTH_DATE, SEX, AGE]);

const SEQUENCE_ITEM = 0xfffee000;
const ITEM_END = 0xfffee00d;
const SEQUENCE_END = 0xfffee0dd;
const UNDEFINED = 0xffffffff;
const LONG_TYPES = new Set(["OB", "OD", "OF", "OL", "OV", "OW", "SQ", "SV", "UC", "UN", "UR", "UT", "UV"]);

interface Element {
  tag: number;
  type: string;
  length: number;
  /** Where the value starts. */
  at: number;
}

/** Steps through the elements of a file. Reading past the end throws a RangeError. */
class Reader {
  private readonly view: DataView;
  explicit = true;
  little = true;

  constructor(readonly bytes: Uint8Array) {
    this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  }

  element(at: number): Element {
    const tag = this.view.getUint16(at, this.little) * 0x10000 + this.view.getUint16(at + 2, this.little);
    // Items have no type, whatever the file uses.
    if (tag >= SEQUENCE_ITEM || !this.explicit) {
      return { tag, type: "", length: this.view.getUint32(at + 4, this.little), at: at + 8 };
    }
    const type = String.fromCharCode(this.bytes[at + 4]!, this.bytes[at + 5]!);
    return LONG_TYPES.has(type)
      ? { tag, type, length: this.view.getUint32(at + 8, this.little), at: at + 12 }
      : { tag, type, length: this.view.getUint16(at + 6, this.little), at: at + 8 };
  }

  /** Where the next element starts. A sequence may not say how long it is; then its end is looked for. */
  after({ length, at }: Element, depth = 0): number {
    if (length !== UNDEFINED) return at + length;
    if (depth > 16) throw new RangeError("nested too deeply");
    let next = at;
    for (;;) {
      const inner = this.element(next);
      if (inner.tag === SEQUENCE_END || inner.tag === ITEM_END) return inner.at;
      next = this.after(inner, depth + 1);
    }
  }
}

const plainText = (bytes: Uint8Array) => String.fromCharCode(...bytes);
const trimmed = (text: string) => text.replace(/[\0\s]+$/, "").replace(/^\s+/, "");

/** The alphabets a DICOM file can name (Specific Character Set), as the browser calls them. */
const ALPHABETS: Record<string, string> = {
  "": "us-ascii",
  "6": "us-ascii",
  "100": "iso-8859-1",
  "101": "iso-8859-2",
  "109": "iso-8859-3",
  "110": "iso-8859-4",
  "144": "iso-8859-5",
  "127": "iso-8859-6",
  "126": "iso-8859-7",
  "138": "iso-8859-8",
  "148": "iso-8859-9",
  "192": "utf-8",
};

/** Null when the text cannot be read for certain. */
function decode(bytes: Uint8Array, charset: string): string | null {
  const ascii = bytes.every((byte) => byte < 0x80 && byte !== 0x1b);
  if (ascii) return plainText(bytes);
  if (bytes.includes(0x1b)) return null; // switches between alphabets inside the text
  const first = trimmed(charset.split("\\")[0]!);
  const name = first === "GB18030" ? "gb18030" : ALPHABETS[/^ISO(?:_| 2022 )IR (\d+)$/.exec(first)?.[1] ?? ""];
  if (!name || name === "us-ascii") return null;
  try {
    return new TextDecoder(name, { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

/** "DOE^JANE^M^DR" is family, given, middle, title: written "DR JANE M DOE". */
export function personName(value: string): string {
  const [family, given, middle, prefix, suffix] = value.split("=")[0]!.split("^").map(trimmed);
  return [prefix, given, middle, family, suffix].filter(Boolean).join(" ");
}

/** "20261220" as "2026-12-20"; null when it is not a day of the calendar. */
export function isoDate(value: string): string | null {
  const parts = /^(\d{4})\.?(\d{2})\.?(\d{2})$/.exec(value);
  if (!parts) return null;
  const text = `${parts[1]}-${parts[2]}-${parts[3]}`;
  const date = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(text) ? text : null;
}

/** Whole years at the examination: as the file says, or from the date of birth, which is then dropped. */
export function ageInYears(age: string, birth: string | null, exam: string | null): number | null {
  const said = /^(\d{3})([DWMY])$/.exec(age);
  let years: number | null = null;
  if (said) {
    years = Math.floor(Number(said[1]) / { D: 365.25, W: 52.18, M: 12, Y: 1 }[said[2] as "D" | "W" | "M" | "Y"]);
  } else if (birth && exam) {
    const hadBirthday = exam.slice(5) >= birth.slice(5);
    years = Number(exam.slice(0, 4)) - Number(birth.slice(0, 4)) - (hadBirthday ? 0 : 1);
  }
  return years !== null && years >= 0 && years <= 130 ? years : null;
}

const SEXES: Record<string, PatientDetails["sex"]> = { F: "female", M: "male", O: "other" };

/** The patient tags in the first bytes of a DICOM file; null when it is none, or none are found. */
export function patientTags(bytes: Uint8Array): PatientTags | null {
  if (bytes.length < 132 || plainText(bytes.subarray(128, 132)) !== "DICM") return null;
  const reader = new Reader(bytes);
  const found = new Map<number, Uint8Array>();
  let at = 132;
  try {
    // The file's own header is always written one way; it says how the rest is written.
    let syntax = "";
    while (reader.element(at).tag < 0x00030000) {
      const element = reader.element(at);
      if (element.tag === TRANSFER_SYNTAX) {
        syntax = trimmed(plainText(bytes.subarray(element.at, element.at + element.length)));
      }
      at = reader.after(element);
    }
    if (syntax === "1.2.840.10008.1.2.1.99") return null; // the rest is compressed
    reader.explicit = syntax !== "1.2.840.10008.1.2";
    reader.little = syntax !== "1.2.840.10008.1.2.2";
    for (;;) {
      const element = reader.element(at);
      if (element.tag > AGE) break; // in ascending order: nothing wanted follows
      const end = reader.after(element);
      if (WANTED.has(element.tag) && element.length !== UNDEFINED && end <= bytes.length) {
        found.set(element.tag, bytes.subarray(element.at, end));
      }
      at = end;
    }
  } catch (error) {
    if (!(error instanceof RangeError)) throw error; // the file ends here: what was found stays
  }

  const charset = plainText(found.get(CHARSET) ?? new Uint8Array());
  const text = (tag: number) => trimmed((decode(found.get(tag) ?? new Uint8Array(), charset) ?? "").split("\\")[0]!);
  const exam = isoDate(text(STUDY_DATE));
  const tags: PatientTags = {
    name: personName(text(NAME)) || null,
    patient_id: text(ID) || null,
    age: ageInYears(text(AGE), isoDate(text(BIRTH_DATE)), exam),
    sex: SEXES[text(SEX).toUpperCase()] ?? null,
    referring_doctor: personName(text(REFERRING)) || null,
    exam_date: exam,
  };
  return Object.values(tags).some((value) => value !== null) ? tags : null;
}

const headOf = async (file: Blob) => new Uint8Array(await file.slice(0, HEAD_BYTES).arrayBuffer());

/** The start of the first DICOM file in a zip, unpacking no more than that. */
async function firstSliceInZip(zip: Blob): Promise<Uint8Array | null> {
  let slice: Uint8Array | null = null;
  const unzip = new Unzip((entry) => {
    const name = entry.name.split("/").pop()!;
    if (slice || !name || name.startsWith(".") || name.toUpperCase() === "DICOMDIR") return;
    let head = new Uint8Array();
    let finished = false;
    entry.ondata = (error, chunk, final) => {
      if (finished || slice) return;
      if (!error) {
        const joined = new Uint8Array(Math.min(head.length + chunk.length, HEAD_BYTES));
        joined.set(head);
        joined.set(chunk.subarray(0, joined.length - head.length), head.length);
        head = joined;
      }
      if (!error && !final && head.length < HEAD_BYTES) return;
      finished = true;
      if (plainText(head.subarray(128, 132)) === "DICM") slice = head;
    };
    entry.start();
  });
  unzip.register(UnzipInflate);
  for (let at = 0; at < Math.min(zip.size, ZIP_LOOK) && !slice; at += ZIP_STEP) {
    const end = Math.min(at + ZIP_STEP, zip.size);
    unzip.push(new Uint8Array(await zip.slice(at, end).arrayBuffer()), end === zip.size);
  }
  return slice;
}

/** What the chosen files say about the patient. Never fails: without tags the form stays as it is. */
export async function readPatientTags(selection: Selection): Promise<PatientTags | null> {
  try {
    if (selection.kind === "series") return patientTags(await headOf(selection.files[0]!));
    if (selection.format !== "dicom_zip") return null;
    const slice = await firstSliceInZip(selection.file);
    return slice && patientTags(slice);
  } catch {
    return null;
  }
}
