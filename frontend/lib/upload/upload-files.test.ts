import { unzipSync } from "fflate";
import { describe, expect, it, vi } from "vitest";

import { rememberPath, sequenceOf } from "./case-files";
import { droppedFiles, droppedImage } from "./dropped-files";
import { detectFormat, formatBytes, max3dMb, MAX_2D_BYTES, MAX_3D_BYTES, MB } from "./formats";
import {
  DICOM_AS_2D,
  inspectCase,
  inspectExamination,
  inspectFiles as inspectBox,
  inspectImage,
  MAX_CHOSEN_FILES,
  namesInFolder,
  NIFTI_AS_2D,
  ONE_IMAGE,
  SelectionError,
} from "./selection";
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

const NIFTI_GZ = head(400, { 0: [0x1f, 0x8b, 8] });
const ZIP = head(400, { 0: [0x50, 0x4b, 3, 4] });
const text = new TextEncoder().encode("a note") as Uint8Array<ArrayBuffer>;

/** A file at a place in a chosen or dropped folder. NIfTI unless `bytes` says otherwise. */
function at(path: string, bytes: Uint8Array<ArrayBuffer> = NIFTI_GZ): File {
  const made = file(bytes, path.slice(path.lastIndexOf("/") + 1));
  rememberPath(made, `/${path}`);
  return made;
}
const inspectFiles = async (files: readonly File[]) => {
  const { selection } = await inspectBox("t1c", files);
  if (!selection) throw new Error("nothing was selected");
  return selection;
};

describe("inspectFiles: the T1C or the T2 box", () => {
  it("takes one file by its content, whatever its name says", async () => {
    expect(await inspectFiles([file(NIFTI_GZ, "scan.txt")])).toMatchObject({ kind: "file", format: "nifti_gz" });
    expect(await inspectFiles([file(NIFTI_GZ, "t2.nii.gz")])).toMatchObject({ kind: "file" });
    await expect(inspectFiles([file(text, "scan.dcm")])).rejects.toThrow(/not supported/);
  });

  it("makes a series of several DICOM files and leaves the rest out", async () => {
    const selection = await inspectFiles([dicom("a"), dicom("b"), dicom("DICOMDIR"), file(text, "README.TXT")]);
    expect(selection).toMatchObject({ kind: "series", bytes: 800, skipped: 2 });
    expect(selection.kind === "series" && selection.files.map((f) => f.name)).toEqual(["a", "b"]);
  });

  it("refuses what holds no volume, and nothing at all", async () => {
    for (const files of [[file(PNG, "a")], [dicom("a")], [file(text, "note.txt"), dicom("a")]]) {
      await expect(inspectFiles(files)).rejects.toThrow(/A 3D study takes a DICOM series/);
    }
    await expect(inspectFiles([file(PNG, "a"), file(JPEG, "b")])).rejects.toThrow(/None of these files/);
    await expect(inspectFiles([])).rejects.toThrow(/No files were found/);
    await expect(inspectFiles([file(new Uint8Array(), "a.dcm")])).rejects.toThrow(/empty/);
  });

  const brats = ["t1c", "t1n", "t2f", "t2w", "seg"].map((name) => at(`c/BraTS-GLI-00000-000-${name}.nii.gz`));

  it("finds the NIfTI file of its own sequence in a folder, and ignores what is no scan", async () => {
    const others = [
      at("c/cases.csv", text),
      at("c/table.xlsx", ZIP),
      at("c/values.csv.gz"),
      at("c/.t1c.nii.gz"),
      at("c/__MACOSX/t1c.nii.gz"),
      at("c/preview.png", PNG),
    ];
    const t1c = await inspectBox("t1c", [...others, ...brats]);
    expect(t1c.selection).toMatchObject({ file: brats[0], skipped: 10 });
    expect((await inspectBox("t2", [...others, ...brats])).selection).toMatchObject({ file: brats[3] });
  });

  it("gives a list to pick from when no name fits, or several do", async () => {
    const unnamed = [at("c/one.nii.gz"), at("c/sub/two.nii.gz"), at("c/notes.txt", text)];
    const none = await inspectBox("t2", unnamed);
    expect(none).toEqual({
      selection: null,
      problem: null,
      choice: { message: "No file name here says T2. Pick the T2 file.", files: unnamed.slice(0, 2) },
    });
    expect(namesInFolder(none.choice!.files)).toEqual(["one.nii.gz", "sub/two.nii.gz"]);

    const twice = await inspectBox("t2", [at("c/t2.nii.gz"), at("c/new_t2w.nii.gz"), at("c/t1c.nii.gz")]);
    expect(twice.choice).toMatchObject({ message: "Several files here are named T2. Pick the one to use." });
    expect(twice.choice!.files).toHaveLength(3);
  });

  it("asks when a folder's only file does not say what it is; one chosen file needs no name", async () => {
    expect((await inspectBox("t1c", [at("c/t2.nii.gz")])).choice?.files).toHaveLength(1);
    expect((await inspectBox("t1c", [file(NIFTI_GZ, "scan.nii.gz"), file(text, "a.txt")])).selection).not.toBeNull();
  });

  it("takes only its own series from the DICOM folder of a whole examination", async () => {
    const files = ["T1C/1", "T1C/2", "T2/SE1/1", "T2/SE1/2", "T2/SE1/3"].map((name) => at(`c/${name}`, dicomBytes()));
    expect((await inspectBox("t2", files)).selection).toMatchObject({ kind: "series", bytes: 1200, skipped: 2 });
  });

  it("takes a smaller limit from the build, and never a larger or a senseless one", () => {
    expect([undefined, "", " ", "95", "500", "501", "0", "-5", "1.5", "lots"].map(max3dMb)).toEqual([
      500, 500, 500, 95, 500, 500, 500, 500, 500, 500,
    ]);
  });

  it("checks the size limit: 500 MB", async () => {
    await expect(inspectFiles([sized(file(NIFTI_GZ, "a"), MAX_3D_BYTES)])).resolves.toBeDefined();
    await expect(inspectFiles([sized(file(NIFTI_GZ, "a"), MAX_3D_BYTES + 1)])).rejects.toThrow(/larger than 500 MB/);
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

describe("sequenceOf", () => {
  it.each(["case-t1c", "x_T1CE", "t1gd", "a_t1_contrast_b", "T1-contrast", "sub 1 t1c"])("%s is a T1C", (name) =>
    expect(sequenceOf(name)).toBe("t1c"),
  );
  it.each(["case-t2w", "101_T2", "T2"])("%s is a T2", (name) => expect(sequenceOf(name)).toBe("t2"));
  // A plain T1 may be without contrast, so it is not guessed.
  it.each(["t2f", "t2_flair", "FLAIR", "t1n", "101_T1", "t1c_seg", "t2-mask", "t1c_to_t2", "att1cus", "t2star"])(
    "%s is neither",
    (name) => expect(sequenceOf(name)).toBeNull(),
  );
});

describe("inspectExamination: a whole examination, or the two files in it (D227)", () => {
  const dicom = (...names: string[]) => names.map((name) => at(`cd/${name}`, dicomBytes()));
  const zipBytes = () => new Uint8Array([0x50, 0x4b, 3, 4, ...new Uint8Array(400)]);

  it("sends DICOM files whose folders do not say what they are together", async () => {
    const files = [...dicom("SE1/1", "SE1/2", "SE2/1", "SE2/2"), at("cd/readme.txt", text)];
    const found = await inspectExamination(files);
    expect(found).toMatchObject({ whole: { kind: "series", bytes: 1600, skipped: 1 } });
  });

  it.each([
    ["only one is named", ["T1C/1", "T1C/2", "SE2/1", "SE2/2"]],
    ["two are named the same", ["T1C ax/1", "T1C ax/2", "T1C sag/1", "T1C sag/2", "T2/1", "T2/2"]],
  ])("also when %s", async (_, names) => {
    expect(await inspectExamination(dicom(...names))).toHaveProperty("whole.files.length", names.length);
  });

  it("takes one zip as it is", async () => {
    const zip = at("exam.zip", zipBytes());
    expect(await inspectExamination([zip])).toMatchObject({ whole: { kind: "file", format: "dicom_zip" } });
  });

  it("fills the two boxes when the names say it, and for NIfTI files", async () => {
    expect(await inspectExamination(dicom("T1C/1", "T1C/2", "T2/1", "T2/2"))).toMatchObject({
      t1c: { selection: { folder: "T1C" } },
      t2: { selection: { folder: "T2" } },
    });
    expect(await inspectExamination([at("c/x_t1c.nii.gz")])).toHaveProperty("t2.problem");
  });

  it("keeps the limit of 2,000 files", async () => {
    const many = dicom(...Array.from({ length: 2001 }, (_, n) => `SE1/${n}`));
    await expect(inspectExamination(many)).rejects.toThrow("There are 2,001 DICOM files. The limit is 2,000.");
  });
});

describe("inspectCase: both files of a case folder", () => {
  const picked = async (files: File[]) => {
    const { t1c, t2 } = await inspectCase(files);
    return [t1c, t2].map(({ selection, problem, choice }) =>
      selection?.kind === "file" ? selection.file.name : (problem ?? choice?.message ?? selection?.folder),
    );
  };
  const missing = (name: string) => `This folder has no ${name} file. Choose the ${name} file yourself.`;

  it.each([
    ["BraTS GLI", ["seg", "t1c", "t1n", "t2f", "t2w"].map((n) => `BraTS-GLI-00000-000-${n}.nii.gz`), [1, 4]],
    ["BraTS MEN", ["seg", "t1c", "t1n", "t2f", "t2w"].map((n) => `BraTS-MEN-00010-000-${n}.nii.gz`), [1, 4]],
    ["older BraTS", ["seg", "flair", "t1", "t1ce", "t2"].map((n) => `BraTS20_001_${n}.nii.gz`), [3, 4]],
    ["nnU-Net", ["PIT_101", "PIT_101_0000", "PIT_101_0001"].map((n) => `${n}.nii.gz`), [1, 2]],
  ])("finds them by %s names", async (_, names, [t1c, t2]) => {
    expect(await picked(names.map((name) => at(`case/${name}`)))).toEqual([names[t1c!], names[t2!]]);
  });

  it("fills what it can and says which one is missing", async () => {
    expect(await picked([at("c/x_t1c.nii.gz"), at("c/x_t2f.nii.gz")])).toEqual(["x_t1c.nii.gz", missing("T2")]);
    // The original pituitary names: a plain T1 may be without contrast.
    const pituitary = [at("c/101_T1.nii.gz"), at("c/101_T2.nii.gz"), at("c/101_tumour.nii.gz")];
    expect(await picked(pituitary)).toEqual([missing("T1C"), "101_T2.nii.gz"]);
    expect(await picked([at("c/notes.txt", text)])).toEqual([missing("T1C"), missing("T2")]);
  });

  it("does not trust numbers in sets with more sequences, or without a pair", async () => {
    const four = ["0000", "0001", "0002", "0003"].map((n) => at(`c/x_${n}.nii.gz`));
    expect(await picked(four)).toEqual([missing("T1C"), missing("T2")]);
    expect(await picked([at("c/x_0000.nii.gz")])).toEqual([missing("T1C"), missing("T2")]);
  });

  it("offers versions of one examination, but never files of several cases", async () => {
    const versions = [at("c/t1c.nii.gz"), at("c/t2.nii.gz"), at("c/t2_new.nii.gz")];
    expect(await picked(versions)).toEqual(["t1c.nii.gz", "Several files here are named T2. Pick the one to use."]);
    const cases = ["a", "b"].flatMap((n) => [at(`all/${n}/${n}_0000.nii.gz`), at(`all/${n}/${n}_0001.nii.gz`)]);
    expect(await picked(cases)).toEqual([
      "This folder has more than one T1C. Choose the folder of one case.",
      "This folder has more than one T2. Choose the folder of one case.",
    ]);
  });

  it("finds DICOM series by the names of their folders, but not a FLAIR inside the T2", async () => {
    const files = ["T1C/1", "T1C/2", "T2/a/1", "T2/a/2", "T2/FLAIR/1", "T2/FLAIR/2"].map((name) =>
      at(`patient t2/${name}`, dicomBytes()),
    );
    const { t1c, t2 } = await inspectCase(files);
    expect(t1c.selection).toMatchObject({ kind: "series", folder: "T1C", bytes: 800 });
    expect(t2.selection).toMatchObject({ kind: "series", folder: "T2", bytes: 800 });
  });

  it("says so when the file it found is too large", async () => {
    const files = [sized(at("c/t1c.nii.gz"), MAX_3D_BYTES + 1), at("c/t2.nii.gz")];
    expect(await picked(files)).toEqual(["File is larger than 500 MB. Upload a smaller series.", "t2.nii.gz"]);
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
