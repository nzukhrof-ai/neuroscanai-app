// Which file of a folder is the T1C, and which the T2 (D194). Names only choose the box a file goes
// in, and the page shows the choice before anything is sent. What a file really is, is judged by its
// content, here and on the server.

export type Sequence = "t1c" | "t2";

// A sequence name must stand on its own: "t1c" in "case-t1c.nii.gz", not in "att1cus.nii.gz".
const word = (names: string) => new RegExp(`(?:^|[^a-z0-9])(?:${names})(?:[^a-z0-9]|$)`);
const T1C = word("t1c|t1ce|t1gd|t1[ _-]?contrast");
const T2 = word("t2|t2w");
/** Other sequences that also say "T2", and outlines drawn on a sequence. */
const OTHER = word("t2f|flair|star|seg|mask|labels?");

const EXTENSION = /(?:\.nii)?(?:\.gz)?$|\.zip$/;
const baseName = (path: string) => path.slice(path.lastIndexOf("/") + 1);
const stemOf = (file: File) => file.name.toLowerCase().replace(EXTENSION, "");

/** The sequence a file or folder name states; null when it states none, or both. */
export function sequenceOf(name: string): Sequence | null {
  const text = name.toLowerCase();
  if (OTHER.test(text)) return null;
  const [t1c, t2] = [T1C.test(text), T2.test(text)];
  return t1c === t2 ? null : t1c ? "t1c" : "t2";
}

const droppedPaths = new WeakMap<File, string>();

/** Remembers where in a dropped folder a file was; the browser does not keep it on the file. */
export function rememberPath(file: File, fullPath: string | undefined) {
  if (fullPath) droppedPaths.set(file, fullPath.replace(/^\//, ""));
}

/** "case/T2/IM1" for a file from a folder, otherwise the file's name. Only used on this computer. */
export const pathOf = (file: File) => droppedPaths.get(file) ?? (file.webkitRelativePath || file.name);
export const folderOf = (file: File) => pathOf(file).split("/").slice(0, -1).join("/");
export const fromFolder = (files: readonly File[]) => files.some((file) => folderOf(file) !== "");

/** The top folder when every file is in it, with its slash; otherwise "". */
export function commonTop(files: readonly File[]): string {
  const [first] = files;
  if (!first || folderOf(first) === "") return "";
  const top = `${pathOf(first).split("/")[0]!}/`;
  return files.every((file) => pathOf(file).startsWith(top)) ? top : "";
}

const NOT_A_SCAN = /\.(?:csv|tsv|txt|json|xml|html?|md|pdf|docx?|xlsx?|pptx?)(?:\.gz)?$/i;

/** Hidden files, and tables and notes: some of these are zip files inside, like a DICOM zip. */
export function neverAScan(file: File): boolean {
  return (
    NOT_A_SCAN.test(file.name) ||
    pathOf(file)
      .split("/")
      .some((part) => /^\.|^__MACOSX$/.test(part))
  );
}

/**
 * nnU-Net names files by number: `<case>_0000` and `<case>_0001`, and `<case>` for the outline. In
 * this project's data they are the T1C and the T2 (channel_names in ml/training/nnunet3d_kaggle.py).
 * Other sets number other sequences, usually four, so only a pair without a third file counts.
 */
function numberedPairs(files: readonly File[]): Record<Sequence, File[]> {
  const byName = new Map(files.map((file) => [`${folderOf(file)}/${stemOf(file)}`, file]));
  const pairs: Record<Sequence, File[]> = { t1c: [], t2: [] };
  for (const [name, t1c] of byName) {
    if (!name.endsWith("_0000")) continue;
    const start = name.slice(0, -4);
    const t2 = byName.get(`${start}0001`);
    if (!t2 || byName.has(`${start}0002`)) continue;
    pairs.t1c.push(t1c);
    pairs.t2.push(t2);
  }
  return pairs;
}

/** The files whose names say T1C, and those that say T2; numbers count only when no name says either. */
export function matchFiles(files: readonly File[]): Record<Sequence, File[]> {
  const named = (which: Sequence) => files.filter((file) => sequenceOf(stemOf(file)) === which);
  const found = { t1c: named("t1c"), t2: named("t2") };
  return found.t1c.length + found.t2.length > 0 ? found : numberedPairs(files);
}

/** DICOM files have no telling names, but their folders may: the files under each folder named `which`. */
export function matchFolders(which: Sequence, files: readonly File[]): Map<string, File[]> {
  const top = commonTop(files);
  const found = new Map<string, File[]>();
  for (const file of files) {
    let folder = folderOf(file);
    // The nearest folder that names any sequence decides, so T2/FLAIR is not a T2.
    while (folder.length >= top.length && folder !== "") {
      const name = baseName(folder).toLowerCase();
      if (sequenceOf(name) === which) {
        const files = found.get(folder);
        if (files) files.push(file);
        else found.set(folder, [file]);
      }
      if (sequenceOf(name) || OTHER.test(name)) break;
      folder = folder.includes("/") ? folder.slice(0, folder.lastIndexOf("/")) : "";
    }
  }
  return found;
}
