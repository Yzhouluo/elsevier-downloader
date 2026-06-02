# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project does

Single-script batch downloader for Elsevier full-text PDFs via the [Elsevier Article Retrieval API](https://dev.elsevier.com/). It reads a DOI list from `input/elsevier-doi.csv`, downloads PDFs in parallel, and names each output file by its sequence number (`output/elsevier-pdf/{seq}.pdf`).

## Commands

```powershell
# Set up environment (first time)
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Run the downloader
python download_elsevier_pdf.py
```

## Directory layout

```
input/                       # DOI CSV goes here (not committed)
output/elsevier-pdf/         # downloaded PDFs (auto-created)
log/                         # download-results.jsonl (auto-created)
doc/Elsevier-API.md          # API reference
```

## Configuration

Copy `.env.example` to `.env` and add API keys (obtain at https://dev.elsevier.com/):

```
ELSEVIER_API_KEY=key1
ELSEVIER_API_KEY=key2
# or: ELSEVIER_API_KEYS=key1,key2,key3
```

Key lookup order: local `.env` → `~/.config/paper-fetch/.env` → `ELSEVIER_API_KEY` env var.

## Input format

`input/elsevier-doi.csv` — first column is the sequence integer, second column is the DOI string. Column header names don't matter; values are read positionally via `list(row.values())`.

## Architecture

All logic lives in `download_elsevier_pdf.py`:

- **`load_and_test_keys`** — probes each key with a lightweight JSON metadata request before any batch work starts; aborts if none are valid.
- **`ApiKeyPool`** — thread-safe `itertools.cycle` wrapper that distributes keys round-robin across concurrent workers.
- **`ProgressManager`** — manages a tqdm overall bar (position 0) plus one per-file bar per active download (positions 1–N), with slot recycling as downloads complete.
- **`download_one`** — downloads one PDF with up to `MAX_RETRIES` retries; handles 429 rate-limit back-off, Content-Type validation, and streams content to avoid large memory allocation.
- **`main`** — wires everything together: validates keys → loads CSV → renames legacy files (old DOI-mangled names → seq numbers) → submits all pending DOIs to a `ThreadPoolExecutor` → appends each result to `log/download-results.jsonl`.

Key tunables at the top of the file: `CONCURRENCY` (default 9), `CHUNK_SIZE`, `RETRY_DELAY`, `MAX_RETRIES`, `REQUEST_TIMEOUT`.

## Output

- PDFs land in `output/elsevier-pdf/{seq}.pdf`
- Results are appended (not overwritten) to `log/download-results.jsonl` — each line is a JSON object with `seq`, `doi`, `status` (`ok`/`skipped`/`error`), and metadata.
- Re-running is safe: already-downloaded files are skipped automatically.
