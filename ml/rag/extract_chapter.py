"""
extract_chapter.py - cut one chapter out of a big PDF book using its bookmarks (table of contents).

Example (OpenStax Anatomy and Physiology 2e, chapter 13):
    python extract_chapter.py "AnatomyAndPhysiology2e.pdf" "Anatomy of the Nervous System" LIBRARY/anatomy_04.pdf

Steps: it finds the top-level bookmark whose title contains the words you give, takes its pages
up to the next top-level bookmark, and saves just those pages. It prints what it found so you can check.
If the title is not found it lists every top-level bookmark so you can pick the right words.
"""
import sys
import pymupdf

if len(sys.argv) != 4:
    sys.exit('Usage: python extract_chapter.py "book.pdf" "words in chapter title" output.pdf')

book_path, words, out_path = sys.argv[1:]
doc = pymupdf.open(book_path)
toc = doc.get_toc()                      # [level, title, page]
top = [t for t in toc if t[0] == 1]
if not top:
    sys.exit("This PDF has no bookmarks. Tell Claude and we will find the pages another way.")

hits = [i for i, t in enumerate(top) if words.lower() in t[1].lower()]
if not hits:
    print("Chapter not found. Top-level bookmarks in this PDF:")
    for t in top:
        print(f"  page {t[2]:5d}  {t[1]}")
    sys.exit(1)

i = hits[0]
start = top[i][2]
end = (top[i + 1][2] - 1) if i + 1 < len(top) else doc.page_count
print(f'Found: "{top[i][1]}"  pages {start}-{end}  ({end - start + 1} pages)')
out = pymupdf.open()
out.insert_pdf(doc, from_page=start - 1, to_page=end - 1)
out.save(out_path)
print(f"Saved {out_path}")
