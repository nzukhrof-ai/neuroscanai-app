# ml/atlas/

Builds the 12-region map the real checker (CGVM) measures masks against. The built map is committed in
`backend/app/cgvm/atlas/` (with its README: source, licence, what is defined by hand); the SRI24 source
files are not, they are fetched into `raw/` (git-ignored).

Run from the repository root:

| Step | Command | What it does |
|---|---|---|
| 1 | `uv run --project backend python ml/atlas/download_sri24.py` | Fetches the 6 SRI24 files at a pinned commit and the 2 files of the MNI head, checks each SHA-256 |
| 2 | `uv run --project backend python ml/atlas/build_regions.py` | Builds the map, flags and label table; the same input gives the same bytes |
| 3 | `uv run --project backend python ml/atlas/render_figures.py` | Draws the slices in `docs/figures/` |
| 4 | `uv run --project backend python ml/atlas/build_template.py` | Builds the tissue map that scans are aligned to (D240); the same input gives the same bytes |
| 5 | `uv run --project backend python ml/atlas/build_sella_template.py` | Cuts out the MNI head round the sella, with its skull, and finds its place on the region map (D242) |
| - | `uv run --project backend python ml/atlas/check_alignment.py` | By hand, on one real BraTS case from `BRATS_DIR` in `.env`: does it line up with the map? Prints numbers only |

No real patient data is ever written here or committed.
