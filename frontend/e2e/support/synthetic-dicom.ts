import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

// Synthetic MR slices, built in code: no real patient data, ever (CLAUDE.md). Uncompressed,
// little-endian, explicit types; just the fields the backend's parser needs, plus a fake patient
// name to check that names never leave the browser or survive processing.

export const FAKE_NAME = "SYNTHETIC^PATIENT";
const ROOT_UID = "1.2.826.0.1.3680043.8.498";
const MR_IMAGE = "1.2.840.10008.5.1.4.1.1.4";
const EXPLICIT_LITTLE_ENDIAN = "1.2.840.10008.1.2.1";

function element(group: number, number: number, type: string, value: string | Buffer): Buffer {
  let body = typeof value === "string" ? Buffer.from(value, "latin1") : value;
  if (body.length % 2 === 1) body = Buffer.concat([body, Buffer.from(type === "UI" ? "\0" : " ")]);
  const long = type === "OB" || type === "OW";
  const head = Buffer.alloc(long ? 12 : 8);
  head.writeUInt16LE(group, 0);
  head.writeUInt16LE(number, 2);
  head.write(type, 4, "latin1");
  if (long) head.writeUInt32LE(body.length, 8);
  else head.writeUInt16LE(body.length, 6);
  return Buffer.concat([head, body]);
}

function uint16(value: number): Buffer {
  const bytes = Buffer.alloc(2);
  bytes.writeUInt16LE(value);
  return bytes;
}

/** The T2 belongs to the examination of the T1C: another series and other pixels, the rest the same. */
type Sequence = "T1C" | "T2";

/** Made-up patient tags for the pre-filled form. Without them: only the fake name and ID. */
export interface PatientTagValues {
  name?: string;
  id?: string;
  birthDate?: string;
  sex?: string;
  age?: string;
  studyDate?: string;
  referring?: string;
  charset?: string;
}
export const TEST_PATIENT: PatientTagValues = {
  name: "001^Test Patient",
  id: "TEST-0001",
  birthDate: "19810615",
  sex: "F",
  studyDate: "20261220",
  referring: "Example^^^Dr.",
};

/** One slice of side x side pixels (2 bytes each), with a gradient so it has contrast. */
export function dicomSlice(
  index: number,
  side = 16,
  sequence: Sequence = "T1C",
  patient: PatientTagValues = {},
): Buffer {
  const optional = (group: number, number: number, type: string, value: string | undefined) =>
    value === undefined ? Buffer.alloc(0) : element(group, number, type, value);
  const t2 = sequence === "T2";
  const instance = `${ROOT_UID}.${t2 ? 8 : 9}${index}`;
  const meta = Buffer.concat([
    element(0x0002, 0x0001, "OB", Buffer.from([0, 1])),
    element(0x0002, 0x0002, "UI", MR_IMAGE),
    element(0x0002, 0x0003, "UI", instance),
    element(0x0002, 0x0010, "UI", EXPLICIT_LITTLE_ENDIAN),
    element(0x0002, 0x0012, "UI", `${ROOT_UID}.1`),
  ]);
  const metaLength = Buffer.alloc(4);
  metaLength.writeUInt32LE(meta.length);

  const pixels = Buffer.alloc(side * side * 2);
  for (let i = 0; i < side * side; i += 1) {
    const value = (i * 7 + index * 13) % 4096;
    pixels.writeUInt16LE(t2 ? 4095 - value : value, i * 2);
  }

  return Buffer.concat([
    Buffer.alloc(128),
    Buffer.from("DICM"),
    element(0x0002, 0x0000, "UL", metaLength),
    meta,
    optional(0x0008, 0x0005, "CS", patient.charset),
    element(0x0008, 0x0008, "CS", "ORIGINAL\\PRIMARY\\M"),
    element(0x0008, 0x0016, "UI", MR_IMAGE),
    element(0x0008, 0x0018, "UI", instance),
    optional(0x0008, 0x0020, "DA", patient.studyDate),
    element(0x0008, 0x0060, "CS", "MR"),
    optional(0x0008, 0x0090, "PN", patient.referring),
    element(0x0010, 0x0010, "PN", patient.name ?? FAKE_NAME),
    element(0x0010, 0x0020, "LO", patient.id ?? "SYNTHETIC-1"),
    optional(0x0010, 0x0030, "DA", patient.birthDate),
    optional(0x0010, 0x0040, "CS", patient.sex),
    optional(0x0010, 0x1010, "AS", patient.age),
    element(0x0018, 0x0050, "DS", "2"),
    element(0x0020, 0x000d, "UI", `${ROOT_UID}.777`),
    element(0x0020, 0x000e, "UI", `${ROOT_UID}.${t2 ? 556 : 555}`),
    element(0x0020, 0x0032, "DS", `-10\\-20\\${index * 2}`),
    element(0x0020, 0x0037, "DS", "1\\0\\0\\0\\1\\0"),
    element(0x0028, 0x0002, "US", uint16(1)),
    element(0x0028, 0x0004, "CS", "MONOCHROME2"),
    element(0x0028, 0x0010, "US", uint16(side)),
    element(0x0028, 0x0011, "US", uint16(side)),
    element(0x0028, 0x0030, "DS", "1\\1"),
    element(0x0028, 0x0100, "US", uint16(16)),
    element(0x0028, 0x0101, "US", uint16(16)),
    element(0x0028, 0x0102, "US", uint16(15)),
    element(0x0028, 0x0103, "US", uint16(0)),
    element(0x7fe0, 0x0010, "OW", pixels),
  ]);
}

/** A folder like a hospital export: slices in a subfolder, named after the patient, and a note. */
export function writeSeriesFolder(
  folder: string,
  slices: number,
  side = 16,
  sequence: Sequence = "T1C",
  patient?: PatientTagValues,
): string {
  const images = path.join(folder, "SYNTHETIC PATIENT", "SE0001");
  mkdirSync(images, { recursive: true });
  for (let i = 0; i < slices; i += 1) writeFileSync(path.join(images, `SYNTHETIC_IM${i}`), dicomSlice(i, side, sequence, patient));
  writeFileSync(path.join(folder, "README.TXT"), "Viewer instructions");
  return folder;
}

/** The folder of one examination, for "Choose case folder": a T1C and a T2 series, each in its own folder. */
export function writeCaseFolder(
  folder: string,
  slices: number,
  side = 16,
  t2Slices = slices,
  patient?: PatientTagValues,
): string {
  writeSeriesFolder(path.join(folder, "T1C"), slices, side, "T1C", patient);
  writeSeriesFolder(path.join(folder, "T2"), t2Slices, side, "T2", patient);
  return folder;
}
