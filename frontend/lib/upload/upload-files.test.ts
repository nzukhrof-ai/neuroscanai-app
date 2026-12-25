import { unzipSync } from "fflate";
import { describe, expect, it, vi } from "vitest";

import { droppedFiles, droppedImage } from "./dropped-files";
import { detectFormat, formatBytes, MAX_2D_BYTES, MAX_3D_BYTES, MB } from "./formats";
import { DICOM_AS_2D, inspectFiles, inspectImage, MAX_CHOSEN_FILES, NIFTI_AS_2D, ONE_IMAGE, SelectionError } from "./selection";
import { zipSeries, zipSize } from "./zip-series";

// Synthetic bytes only: just enough of each format for its first-bytes check.

function head(size: number, parts: Record<number, number[]>): Uint8Array<ArrayBuffer> {
  const bytes = new Uint8Array(size);
  for (const [offset, values] of Object.entries(parts)) bytes.set(values, Number(offset));
  return bytes;
}
const DICM = [0x44, 0x49, 0x43, 0x4d];
const dicomBytes = (fill = 0) => head(400, { 128: DICM, 200: [fill] });
const PNG = head(400, { 0: [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a] });
const JPEG = head(400, { 0: [0xff, 0xd8, 0xff, 0xe0] });

const file = (bytes: Uint8Array<ArrayBuffer>, name: string) => new File([bytes], name);
const dicom = (name: string, fill = 0) => file(dicomBytes(fill), name);

/** Claims a size without holding that many bytes. */
function sized(original: File, size: number): File {
  Object.defineProperty(original, "size", { value: size });
  return original;
}

describe("detectFormat", () => {
  it.each([
    ["png", PNG],
    ["jpeg", JPEG],
    ["dicom_zip", head(400, { 0: [0x50, 0x4b, 3, 4] })],
    ["nifti_gz", head(400, { 0: [0x1f, 0x8b, 8] })],
    ["dicom", dicomBytes()],
    ["nifti", head(400, { 0: [0x5c, 1, 0, 0], 344: [0x6e, 0x2b, 0x31, 0] })],
    ["nifti", head(400, { 0: [0, 0, 1, 0x5c], 344: [0x6e, 0x2b, 0x31, 0] })],
    ["nifti", head(400, { 0: [0x1c, 2, 0, 0], 4: [0x6e, 0x2b, 0x32, 0] })],
  ])("recognises %s by its first bytes", (format, bytes) => {
    expect(detectFormat(bytes)).toBe(format);
  });

  it("refuses everything else: text, an empty zip, two-file NIfTI, nothing at all", () => {
    expect(detectFormat(new TextEncoder().encode("a scan, honestly"))).toBeNull();
    expect(detectFormat(head(22, { 0: [0x50, 0x4b, 5, 6] }))).toBeNull();
    expect(detectFormat(head(400, { 0: [0x5c, 1, 0, 0], 344: [0x6e, 0x69, 0x31, 0] }))).toBeNull();
    expect(detectFormat(new Uint8Array())).toBeNull();
  });
});

describe("inspectImage: a 2D analysis takes one PNG or JPEG (D192)", () => {
  const NIFTI = head(400, { 0: [0x5c, 1, 0, 0], 344: [0x6e, 0x2b, 0x31, 0] });

  it("takes a PNG or JPEG by its content, whatever its name says", async () => {
    expect(await inspectImage([file(PNG, "scan.dcm")])).toMatchObject({ kind: "file", format: "png" });
    expect(await inspectImage([file(JPEG, "a")])).toMatchObject({ kind: "file", format: "jpeg" });
  });

  it.each([
    ["a DICOM file, also one named .png", dicom("scan.png"), DICOM_AS_2D],
    ["a zip of a series", file(head(400, { 0: [0x50, 0x4b, 3, 4] }), "a.zip"), DICOM_AS_2D],
    ["a NIfTI file", file(NIFTI, "a.nii"), NIFTI_AS_2D],
    ["a packed NIfTI file", file(head(400, { 0: [0x1f, 0x8b, 8] }), "a.nii.gz"), NIFTI_AS_2D],
  ])("points %s to the 3D study", async (_, scan, message) => {
    await expect(inspectImage([scan])).rejects.toThrow(message);
  });

  it("says the owner's words for DICOM", () => {
    expect(DICOM_AS_2D).toBe("For 2D, upload a PNG or JPEG. DICOM scans go under 3D study.");
  });

  it("refuses several files, none, an empty one and anything else", async () => {
    await expect(inspectImage([file(PNG, "a"), file(PNG, "b")])).rejects.toThrow(ONE_IMAGE);
    await expect(inspectImage([])).rejects.toThrow(/No file was found/);
    await expect(inspectImage([file(new Uint8Array(), "a.png")])).rejects.toThrow(/empty/);
    await expect(inspectImage([file(new TextEncoder().encode("hello"), "a.png")])).rejects.toThrow(/not supported/);
  });

  it("checks the size limit: 20 MB", async () => {
    await expect(inspectImage([sized(file(PNG, "a"), MAX_2D_BYTES)])).resolves.toBeDefined();
    await expect(inspectImage([sized(file(PNG, "a"), MAX_2D_BYTES + 1)])).rejects.toThrow(/larger than 20 MB/);
  });
});

describe("inspectFiles", () => {
  it("takes one file by its content, whatever its name says", async () => {
    expect(await inspectFiles([file(PNG, "scan.dcm")])).toMatchObject({ kind: "file", format: "png" });
    await expect(inspectFiles([file(new TextEncoder().encode("hello"), "scan.dcm")])).rejects.toThrow(
      /not supported/,
    );
  });

  it("makes a series of several DICOM files and leaves the rest out", async () => {
    const selection = await inspectFiles([
      dicom("a"),
      dicom("b"),
      dicom("DICOMDIR"),
      file(new TextEncoder().encode("read me"), "README.TXT"),
    ]);
    expect(selection).toMatchObject({ kind: "series", bytes: 800, skipped: 2 });
    expect(selection.kind === "series" && selection.files.map((f) => f.name)).toEqual(["a", "b"]);
  });

  it("sends a folder's only DICOM file, or its only other scan, as it is", async () => {
    const note = file(new TextEncoder().encode("note"), "note.txt");
    expect(await inspectFiles([note, dicom("a")])).toMatchObject({ kind: "file", format: "dicom", skipped: 1 });
    expect(await inspectFiles([note, file(PNG, "a")])).toMatchObject({ kind: "file", format: "png", skipped: 1 });
  });

  it("refuses several scans that are not one series, and nothing useful", async () => {
    await expect(inspectFiles([file(PNG, "a"), file(JPEG, "b")])).rejects.toThrow(/Choose one file/);
    await expect(inspectFiles([])).rejects.toThrow(/No files were found/);
    await expect(inspectFiles([file(new Uint8Array(), "a.dcm")])).rejects.toThrow(/empty/);
  });

  it("checks the size limit: 500 MB", async () => {
    await expect(inspectFiles([sized(dicom("a"), MAX_3D_BYTES)])).resolves.toBeDefined();
    await expect(inspectFiles([sized(dicom("a"), MAX_3D_BYTES + 1)])).rejects.toThrow(/larger than 500 MB/);
  });

  it("counts the zip's own bytes toward a series' limit", async () => {
    const half = MAX_3D_BYTES / 2;
    await expect(inspectFiles([sized(dicom("a"), half), sized(dicom("b"), half)])).rejects.toThrow(
      /series is larger than 500 MB/,
    );
    await expect(
      inspectFiles([sized(dicom("a"), half), sized(dicom("b"), half - MB)]),
    ).resolves.toMatchObject({ kind: "series" });
  });

  it("refuses more than 2,000 DICOM files, and a folder the size of a disk", async () => {
    const many = Array.from({ length: 2001 }, (_, i) => dicom(`${i}`));
    await expect(inspectFiles(many)).rejects.toThrow(/There are 2,001 DICOM files. The limit is 2,000/);
    const huge = new Array<File>(MAX_CHOSEN_FILES + 1).fill(dicom("a"));
    await expect(inspectFiles(huge)).rejects.toThrow(/more than 10,000 files/);
  });

  it("says so when a file can no longer be read", async () => {
    const gone = dicom("a");
    vi.spyOn(gone, "slice").mockReturnValue({
      arrayBuffer: () => Promise.reject(new DOMException("gone", "NotFoundError")),
    } as unknown as Blob);
    await expect(inspectFiles([gone])).rejects.toBeInstanceOf(SelectionError);
  });
});

describe("zipSeries", () => {
  it("stores the files unchanged under new names, uncompressed, at the size foretold", async () => {
    const files = [dicom("SYNTHETIC^PATIENT.dcm", 1), dicom("SYNTHETIC^PATIENT 2.dcm", 2), dicom("x", 3)];
    const progress: number[] = [];
    const zip = await zipSeries(files, (done) => progress.push(done));
    const bytes = new Uint8Array(await zip.arrayBuffer());

    expect(progress).toEqual([400, 800, 1200]);
    expect(bytes.byteLength).toBe(zipSize(1200, 3));
    expect(new TextDecoder("latin1").decode(bytes)).not.toContain("SYNTHETIC");

    const methods: number[] = [];
    const entries = unzipSync(bytes, {
      filter: (entry) => {
        methods.push(entry.compression);
        return true;
      },
    });
    expect(methods).toEqual([0, 0, 0]);
    expect(Object.keys(entries)).toEqual(["000001.dcm", "000002.dcm", "000003.dcm"]);
    expect(entries["000002.dcm"]).toEqual(dicomBytes(2));
  });

  it("fails when a file cannot be read", async () => {
    const gone = dicom("a");
    vi.spyOn(gone, "arrayBuffer").mockRejectedValue(new DOMException("gone", "NotReadableError"));
    await expect(zipSeries([dicom("b"), gone])).rejects.toThrow("gone");
  });
});

it("droppedImage gives the files, and refuses a folder", async () => {
  const drop = (isDirectory: boolean, files: File[]) =>
    ({ items: [{ kind: "file", webkitGetAsEntry: () => ({ isDirectory }) }], files }) as unknown as DataTransfer;
  const picture = file(PNG, "a.png");
  expect(await droppedImage(drop(false, [picture]))).toEqual([picture]);
  await expect(droppedImage(drop(true, []))).rejects.toThrow("Drop one PNG or JPEG image, not a folder.");
});

describe("droppedFiles", () => {
  const fileEntry = (dropped: File) => ({
    isFile: true,
    file: (resolve: (value: File) => void) => resolve(dropped),
  });
  const folder = (parts: unknown[][]) => ({
    isFile: false,
    createReader: () => {
      const left = [...parts, []];
      return { readEntries: (resolve: (value: unknown[]) => void) => resolve(left.shift() ?? []) };
    },
  });
  const drop = (entries: unknown[]) =>
    ({
      items: entries.map((entry) => ({ kind: "file", webkitGetAsEntry: () => entry })),
      files: [],
    }) as unknown as DataTransfer;

  it("walks folders in folders, and reads a folder the browser returns in parts", async () => {
    const inner = folder([[fileEntry(dicom("3"))]]);
    const files = await droppedFiles(
      drop([folder([[fileEntry(dicom("1"))], [fileEntry(dicom("2")), inner]]), fileEntry(dicom("4"))]),
    );
    expect(files.map((f) => f.name)).toEqual(["1", "2", "3", "4"]);
  });

  it("explains a folder that cannot be read", async () => {
    const broken = {
      isFile: false,
      createReader: () => ({ readEntries: (_: unknown, reject: (e: Error) => void) => reject(new Error("no")) }),
    };
    await expect(droppedFiles(drop([broken]))).rejects.toThrow(/could not be read/);
  });
});

it("writes sizes with the same megabyte as the limits", () => {
  expect([1, 900, 2048, 63.4 * MB].map(formatBytes)).toEqual(["1 byte", "900 bytes", "2 KB", "63.4 MB"]);
});
