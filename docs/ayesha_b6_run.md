# B6 run on Ayesha's laptop: the 38 cards through the app's report writer (D168)

Why you: on the owner's laptop (CPU only) a tumor report takes about 6 minutes, so 32 of 38 cards ran out of
time (D167). Your laptop has an RTX GPU (4 GB); the earlier ml/rag run took about 20 s per report there. This run
gives the real numbers for the app's writer: what the model wrote, what the app's rules kept or dropped, and the
time per card.

What runs: 38 synthetic facts cards (`ml/rag/cards.json`, no patient data) through exactly the app's report path
(search, frozen prompt, local model, the app's rules, the checker). Nothing leaves your laptop: Ollama runs
locally and the app refuses any model host that is not 127.0.0.1.

Do not change the prompt, the rules, the model or the settings below to improve the numbers. If something fails,
stop and send what you see.

Commands are for PowerShell on Windows. Allow about 1 hour in total (installs, index, run).

## 1. Get the branch

```
git fetch origin
git switch phase3-rag-integration
git pull
```

If you already had this branch from before 2026-12-23: its history was rewritten (D166, paper text removed), so
`git pull` will fail or merge the old history back. Then, after checking that `git status` shows nothing of yours
to keep, run:

```
git switch -C phase3-rag-integration origin/phase3-rag-integration
```

Never push an old copy of this branch: it still holds the rating files with paper text.

Check: `git log --oneline -1` shows the commit named "Background qualifiers ... (D169)" or later. In step 5
the printed settings must show `"prompt_fingerprint": "52d919ef151c"` and `"timeout_s": 600.0`; if not, stop.

## 2. Install Ollama and the two models

1. Install Ollama from https://ollama.com/download (Windows installer). Leave its address as it is
   (127.0.0.1:11434). Do not set `OLLAMA_HOST` to 0.0.0.0.
2. Pull the models:
   ```
   ollama pull llama3.1:8b
   ollama pull nomic-embed-text
   ollama -v
   ```
   Note the version `ollama -v` prints; you send it back.

## 3. Backend environment

You need `uv` (https://docs.astral.sh/uv/) and Python 3.11.

```
cd backend
uv sync
cd ..
copy .env.example .env
```

Open `.env` and replace the two example secrets (the app refuses to start with them). Generate each value with:

```
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

The first goes into `SESSION_SECRET`, the second into `MASTER_KEY`. Leave everything else as it is, in particular
`REPORT_WRITER=rag-report-1`, `REPORT_LLM_MODEL=llama3.1:8b`, `EMBED_MODEL=nomic-embed-text` and
`REPORT_LLM_TIMEOUT_S=600`. No database, Redis or Docker is needed for this run. Never commit `.env`.

## 4. Build the library index from your own PDF copies

The PDFs are not in the repo (copyright). Download each paper listed in `ml/rag/sources_library.csv` (column
`link`; keep the rows whose `keep` is yes or maybe) into `ml/rag/LIBRARY/`, named exactly as in the `file`
column.

```
cd ml\rag
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python build_index.py --dry-run
python build_index.py
deactivate
cd ..\..
```

Expected: 40 papers, 614 chunks. Your library must match the rated one: if `build_index.py` reports another
number, stop here and send its whole output to the owner (usually a PDF is missing, named differently, or another
version). `real_run.py` checks this too: it prints `library: 614 chunks` and stops with a message if the number
differs. `chunks.jsonl` and `vectors.npz` hold paper text: they are git-ignored; never commit them.

## 5. Quick check: one card

```
cd backend
uv run python ..\ml\rag\real_run.py --card c01 --out ..\ml\rag\real_run\gpu_check
```

The first line says `model loaded: True` and how long loading took. Then one line for c01: it should say
`model` (not `fallback`). If it says `fallback model_unavailable`, check that Ollama is running
(`ollama list`) and stop here.

## 6. The run: all 38 cards

Close other heavy programs (browser tabs with video, games). Then, still in `backend`:

```
uv run python ..\ml\rag\real_run.py --out ..\ml\rag\real_run\gpu
```

It prints one line per card. While it runs (around card 10), open a second PowerShell window and run:

```
ollama ps
nvidia-smi
```

Copy both outputs: `ollama ps` shows how much of the model is on the GPU (llama3.1:8b is about 4.9 GB, so on a
4 GB card part of it stays on the CPU; that is expected), `nvidia-smi` shows the GPU memory used.

If the run stops in the middle (an error, the laptop sleeps), send the output you have and say at which card it
stopped; do not change anything and do not run it again before we talk.

## 7. What to send back

Send these to the owner (by message, not in a commit):

1. The whole folder `ml\rag\real_run\gpu` as one zip (`summary.json` and the 38 card files). The card files keep
   the model's raw replies, which the owner re-checks offline against the app's rules (`ml/rag/recheck_replies.py`,
   D170); `summary.json` alone does not have them.
2. The printed table: the 38 card lines and the summary at the end (copy from the PowerShell window).
3. Seconds per card: already in `summary.json` (`seconds`, `chat_seconds` per row, `median_seconds`,
   `max_seconds`); nothing extra to do.
4. GPU memory used: the `ollama ps` and `nvidia-smi` outputs from step 6.
5. Your machine: CPU, GPU model, RAM, Windows version, the Ollama version (`ollama -v`), and the chunk count from
   step 4.

Send the zip only to the owner, privately: the card files may echo paper text. Do not commit or upload anything
from this run anywhere else; the owner records the result.

Decision support only. Not a diagnosis. Review by a qualified specialist is required.
