import { rememberPath } from "./case-files";
import { MAX_CHOSEN_FILES, SelectionError, TOO_MANY_CHOSEN } from "./selection";

function fileOf(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject));
}

function nextEntries(reader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => reader.readEntries(resolve, reject));
}

async function collect(entry: FileSystemEntry, files: File[]): Promise<void> {
  if (entry.isFile) {
    if (files.length >= MAX_CHOSEN_FILES) throw new SelectionError(TOO_MANY_CHOSEN);
    const file = await fileOf(entry as FileSystemFileEntry);
    rememberPath(file, entry.fullPath);
    files.push(file);
    return;
  }
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  // Browsers return a folder in parts (100 at a time in Chrome), so ask until nothing is left.
  for (let part = await nextEntries(reader); part.length > 0; part = await nextEntries(reader)) {
    for (const child of part) await collect(child, files);
  }
}

/** What is dropped on the 2D zone: files only, a folder is refused (D192). */
export async function droppedImage(data: DataTransfer): Promise<File[]> {
  const folder = hasFolder(data);
  const files = Array.from(data.files); // before anything is awaited: the drop's data is emptied
  if (folder) throw new SelectionError("Drop one PNG or JPEG image, not a folder.");
  return files;
}

/** Whether a drop holds a folder. Like droppedFiles: only during the drop event. */
export const hasFolder = (data: DataTransfer) =>
  Array.from(data.items).some((item) => item.kind === "file" && item.webkitGetAsEntry()?.isDirectory);

/**
 * Every file in a drop, folders included. Call it directly in the drop event: the browser
 * empties the drop's data as soon as that event is over, so the entries are taken at once.
 */
export async function droppedFiles(data: DataTransfer): Promise<File[]> {
  const entries = Array.from(data.items)
    .filter((item) => item.kind === "file")
    .map((item) => item.webkitGetAsEntry())
    .filter((entry) => entry !== null);
  if (entries.length === 0) return Array.from(data.files);

  const files: File[] = [];
  try {
    for (const entry of entries) await collect(entry, files);
  } catch (error) {
    if (error instanceof SelectionError) throw error;
    throw new SelectionError("The folder could not be read. Try the Choose folder button.");
  }
  return files;
}
