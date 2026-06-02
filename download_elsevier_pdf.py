"""Batch download Elsevier full-text PDFs via the official Article Retrieval API.

.env (same directory) format:
    ELSEVIER_API_KEY=key1        # one per line
    ELSEVIER_API_KEY=key2
    ELSEVIER_API_KEYS=k1,k2,k3  # or comma-separated
"""

from __future__ import annotations

import csv
import itertools
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from tqdm import tqdm

# ── paths ─────────────────────────────────────────────────────────────────────
BASE_DIR     = Path(__file__).parent
DOI_CSV      = BASE_DIR / "input" / "elsevier-doi.csv"
OUTPUT_DIR   = BASE_DIR / "output" / "elsevier-pdf"
LOG_DIR      = BASE_DIR / "log"
LOCAL_ENV    = BASE_DIR / ".env"
FALLBACK_ENV = Path.home() / ".config/paper-fetch/.env"
RESULTS_FILE = LOG_DIR / "download-results.jsonl"

# ── tuning ────────────────────────────────────────────────────────────────────
CONCURRENCY     = 9
CHUNK_SIZE      = 65_536   # 64 KB
RETRY_DELAY     = 6
MAX_RETRIES     = 2
REQUEST_TIMEOUT = 90

API_URL      = "https://api.elsevier.com/content/article/doi/{doi}"
API_TEST_DOI = "10.1016/j.isprsjprs.2025.03.028"
# ─────────────────────────────────────────────────────────────────────────────


# ── API key helpers ───────────────────────────────────────────────────────────
def _parse_env(path: Path) -> list[str]:
    keys: list[str] = []
    if not path.exists():
        return keys
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r'^ELSEVIER_API_KEYS?\w*\s*=\s*["\']?([^"\'#\s]+)["\']?', line)
        if not m:
            continue
        for k in m.group(1).split(","):
            k = k.strip()
            if k:
                keys.append(k)
    return keys


def _mask(key: str) -> str:
    return f"{key[:4]}{'*' * (len(key) - 8)}{key[-4:]}" if len(key) > 8 else "****"


def test_key(key: str) -> tuple[bool, str]:
    """Probe one key with a lightweight JSON metadata request."""
    url = API_URL.format(doi=quote(API_TEST_DOI, safe=""))
    try:
        r = requests.get(url, headers={"X-ELS-APIKey": key, "Accept": "application/json"},
                         timeout=15)
        if r.status_code == 200:
            return True, "OK"
        if r.status_code == 401:
            return False, "401 Unauthorized — invalid key"
        if r.status_code == 403:
            return False, "403 Forbidden — no institutional access"
        return False, f"HTTP {r.status_code}"
    except requests.RequestException as exc:
        return False, f"network error: {exc}"


def load_and_test_keys() -> list[str]:
    candidates = _parse_env(LOCAL_ENV) or _parse_env(FALLBACK_ENV)
    if not candidates and (k := os.environ.get("ELSEVIER_API_KEY", "").strip()):
        candidates = [k]
    if not candidates:
        raise RuntimeError("No ELSEVIER_API_KEY found in .env")

    print(f"\nTesting {len(candidates)} API key(s)...")
    valid: list[str] = []
    for key in candidates:
        ok, msg = test_key(key)
        symbol = "✓" if ok else "✗"
        print(f"  {symbol} {_mask(key)}  →  {msg}")
        if ok:
            valid.append(key)

    if not valid:
        raise RuntimeError("No valid API keys available. Aborting.")
    print(f"  {len(valid)}/{len(candidates)} key(s) valid.\n")
    return valid


class ApiKeyPool:
    """Thread-safe round-robin rotation."""

    def __init__(self, keys: list[str]) -> None:
        self._cycle = itertools.cycle(keys)
        self._lock  = threading.Lock()
        self._count = len(keys)

    def next(self) -> str:
        with self._lock:
            return next(self._cycle)

    def __len__(self) -> int:
        return self._count


# ── DOI / filename helpers ────────────────────────────────────────────────────
def load_doi_map() -> dict[str, int]:
    """Return {doi: seq} sorted by seq."""
    mapping: dict[str, int] = {}
    with open(DOI_CSV, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            vals = list(row.values())
            mapping[str(vals[1]).strip()] = int(str(vals[0]).strip())
    return dict(sorted(mapping.items(), key=lambda x: x[1]))


def seq_path(seq: int) -> Path:
    return OUTPUT_DIR / f"{seq}.pdf"


def doi_to_old_name(doi: str) -> str:
    return re.sub(r"[^\w\-.]", "_", doi) + ".pdf"


def rename_existing(doi_map: dict[str, int]) -> None:
    renamed = 0
    for doi, seq in doi_map.items():
        old = OUTPUT_DIR / doi_to_old_name(doi)
        new = seq_path(seq)
        if old.exists() and not new.exists():
            old.rename(new)
            renamed += 1
    if renamed:
        tqdm.write(f"[rename] {renamed} file(s) renamed to sequence numbers.")


# ── tqdm progress manager ─────────────────────────────────────────────────────
class ProgressManager:
    """One overall bar (pos 0) + one bar per active download (pos 1..N)."""

    def __init__(self, total: int, start_n: int) -> None:
        self._lock = threading.Lock()
        self._slots: list[int] = list(range(1, CONCURRENCY + 1))
        self._bars:  dict[int, tuple[tqdm, int]] = {}   # seq -> (bar, slot)
        self._overall = tqdm(
            total=total, initial=start_n,
            desc="Progress", position=0, leave=True,
            unit="files", dynamic_ncols=True,
            bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt}  [{elapsed}<{remaining}  {rate_fmt}]",
        )

    def begin(self, seq: int, doi: str, total_bytes: int) -> None:
        short = (doi[7:] if doi.startswith("10.1016/") else doi)[:28]
        with self._lock:
            slot = self._slots.pop(0) if self._slots else CONCURRENCY + 1
        bar = tqdm(
            total=total_bytes or None,
            desc=f"{seq:>4}.pdf  {short}",
            position=slot, leave=False,
            unit="B", unit_scale=True, unit_divisor=1024,
            dynamic_ncols=True,
            bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt}  {rate_fmt}",
        )
        with self._lock:
            self._bars[seq] = (bar, slot)

    def update(self, seq: int, n: int) -> None:
        with self._lock:
            if seq in self._bars:
                self._bars[seq][0].update(n)

    def end(self, seq: int) -> None:
        with self._lock:
            if seq in self._bars:
                bar, slot = self._bars.pop(seq)
                bar.close()
                self._slots.append(slot)
                self._slots.sort()
        self._overall.update(1)

    def close(self) -> None:
        with self._lock:
            for bar, _ in self._bars.values():
                bar.close()
            self._bars.clear()
        self._overall.close()


# ── download one paper ────────────────────────────────────────────────────────
def download_one(doi: str, seq: int, pool: ApiKeyPool, pm: ProgressManager) -> dict:
    out = seq_path(seq)
    if out.exists():
        pm.end(seq)
        return {"seq": seq, "doi": doi, "status": "skipped",
                "path": str(out), "reason": "already exists", "ts": _ts()}

    url     = API_URL.format(doi=quote(doi, safe=""))
    headers = {"Accept": "application/pdf", "User-Agent": "paper-fetch-batch/1.0"}
    t0      = time.monotonic()

    for attempt in range(1, MAX_RETRIES + 2):
        headers["X-ELS-APIKey"] = pool.next()
        http_status = None
        try:
            resp = requests.get(url, headers=headers,
                                timeout=REQUEST_TIMEOUT, stream=True)
            http_status = resp.status_code
        except requests.RequestException as exc:
            if attempt > MAX_RETRIES:
                pm.end(seq)
                return _err(seq, doi, f"network: {exc}", None, t0)
            time.sleep(RETRY_DELAY)
            continue

        if resp.status_code == 429 and attempt <= MAX_RETRIES:
            resp.close()
            time.sleep(RETRY_DELAY * attempt)
            continue

        if resp.status_code != 200:
            resp.close()
            pm.end(seq)
            return _err(seq, doi, f"HTTP {resp.status_code}", http_status, t0)

        ct = resp.headers.get("Content-Type", "")
        if "pdf" not in ct.lower():
            resp.close()
            pm.end(seq)
            return _err(seq, doi, f"unexpected Content-Type: {ct}", http_status, t0)

        total_bytes = int(resp.headers.get("Content-Length", 0))
        pm.begin(seq, doi, total_bytes)

        chunks: list[bytes] = []
        try:
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if chunk:
                    chunks.append(chunk)
                    pm.update(seq, len(chunk))
        except Exception as exc:
            pm.end(seq)
            return _err(seq, doi, f"stream error: {exc}", http_status, t0)

        pm.end(seq)
        body = b"".join(chunks)
        out.write_bytes(body)
        return {"seq": seq, "doi": doi, "status": "ok",
                "path": str(out),
                "size_kb": round(len(body) / 1024, 1),
                "duration_s": round(time.monotonic() - t0, 1),
                "http_status": http_status, "ts": _ts()}

    pm.end(seq)
    return _err(seq, doi, "max retries exceeded", None, t0)


def _err(seq, doi, reason, http_status, t0) -> dict:
    return {"seq": seq, "doi": doi, "status": "error", "reason": reason,
            "http_status": http_status,
            "duration_s": round(time.monotonic() - t0, 1), "ts": _ts()}


def _ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _fmt(result: dict, done: int, total: int) -> str:
    seq    = result["seq"]
    short  = (result["doi"][7:] if result["doi"].startswith("10.1016/") else result["doi"])[:44]
    status = result["status"]
    tag    = f"[{done:3d}/{total}]"
    if status == "ok":
        sz  = result.get("size_kb", 0)
        dur = result.get("duration_s", 0)
        sz_str = f"{sz/1024:.1f} MB" if sz >= 1024 else f"{sz:.0f} KB"
        return f"{tag} ✓  {seq:>4}.pdf  {short:<44}  {sz_str:>8}  {dur:.1f}s"
    if status == "skipped":
        return f"{tag} –  {seq:>4}.pdf  {short:<44}  skipped"
    return f"{tag} ✗  {seq:>4}       {short:<44}  {result.get('reason', '')}"


# ── main ──────────────────────────────────────────────────────────────────────
def main() -> None:
    # ensure Unicode symbols display correctly on Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # 1. test API keys
    valid_keys = load_and_test_keys()
    pool = ApiKeyPool(valid_keys)
    print(f"Using {len(pool)} valid key(s)  |  concurrency = {CONCURRENCY}\n")

    # 2. load DOI map and rename legacy files
    doi_map = load_doi_map()
    rename_existing(doi_map)

    # 3. build pending list (sorted by seq)
    pending = [(doi, seq) for doi, seq in doi_map.items()
               if not seq_path(seq).exists()]
    already = len(doi_map) - len(pending)
    total   = len(doi_map)
    print(f"Total: {total}   Already done: {already}   To download: {len(pending)}\n")

    if not pending:
        print("Nothing to do.")
        return

    counts = {"ok": 0, "skipped": 0, "error": 0}
    done   = already
    pm     = ProgressManager(total, already)

    with RESULTS_FILE.open("a", encoding="utf-8") as log, \
         ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:

        futures = {ex.submit(download_one, doi, seq, pool, pm): seq
                   for doi, seq in pending}

        for future in as_completed(futures):
            result = future.result()
            done  += 1
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            log.write(json.dumps(result, ensure_ascii=False) + "\n")
            log.flush()
            tqdm.write(_fmt(result, done, total))

    pm.close()
    print(f"\n{'─' * 72}")
    print(f"Done  ✓ ok: {counts['ok']}   – skipped: {counts['skipped']}   ✗ error: {counts['error']}")
    print(f"Log: {RESULTS_FILE}")

    if counts["error"]:
        print("\nFailed:")
        with RESULTS_FILE.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("status") == "error":
                    print(f"  [{r['seq']:>3}] {r['doi']}  →  {r.get('reason', '')}")


if __name__ == "__main__":
    main()
