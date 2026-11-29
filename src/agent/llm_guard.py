"""
Credit guard for the optional LLM letter (owner: Rekha).

The agent graph always drafts the TEMPLATE letter (free) and runs the 10 checks. An LLM draft happens only
when a provider is passed in explicitly (state["llm_provider"], e.g. "groq"). This module sits in front of
that call and:
  * counts every API attempt in a local log file (analysis/llm_usage_log.csv, ignored by git),
  * refuses once the log reaches the cap (default 13, override with PA_LLM_CAP) and falls back to the
    template letter, so credits can never run away,
  * never counts or blocks the free providers: "none"/"template" and the local "ollama".

    letter, info = guarded_draft(draft_letter, assessment, claim, provider="groq")
"""
import csv
import os
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CAP = 13
FREE = {"", "none", "template", "ollama"}          # no API credits involved
FIELDS = ["timestamp", "claim_id", "provider", "source", "seconds", "note"]
# letter.py reports a failure to even connect like "groq unavailable (URLError: ...)" or "(... API_KEY not set)".
# Those requests never reached the provider, so they cost nothing and are NOT counted against the cap.
NEVER_SENT = ("URLError", "SSLError", "API_KEY not set")


def never_sent(letter):
    note = (letter or {}).get("note") or ""
    return "unavailable (" in note and any(marker in note for marker in NEVER_SENT)


def log_path():
    return Path(os.environ.get("PA_LLM_LOG", REPO_ROOT / "analysis" / "llm_usage_log.csv"))


def cap():
    try:
        return int(os.environ.get("PA_LLM_CAP", DEFAULT_CAP))
    except ValueError:
        return DEFAULT_CAP


def calls_used(path=None):
    p = Path(path) if path else log_path()
    if not p.exists():
        return 0
    with open(p, newline="", encoding="utf-8") as f:
        return max(sum(1 for _ in f) - 1, 0)          # minus the header row


def _record(path, row):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def guarded_draft(draft_fn, assessment, claim, provider=None, path=None, limit=None):
    """Draft a letter. Returns (letter_or_None, info). `draft_fn` is letter.draft_letter (or a stand-in)."""
    provider = (provider or "none").strip().lower()
    if provider in FREE:
        return draft_fn(assessment, claim=claim, provider="none" if provider != "ollama" else "ollama"), \
            {"llm_attempted": False, "provider": provider or "none"}
    path = path or log_path()
    limit = cap() if limit is None else limit
    used = calls_used(path)
    if used >= limit:
        letter = draft_fn(assessment, claim=claim, provider="none")
        if letter is not None:
            letter["note"] = (f"LLM cap reached ({used} of {limit} logged calls); using the template letter. "
                              f"Raise PA_LLM_CAP only if you really need more.")
        return letter, {"llm_attempted": False, "cap_reached": True, "used": used, "cap": limit, "provider": provider}
    t0 = time.perf_counter()
    letter = draft_fn(assessment, claim=claim, provider=provider)
    if letter is None:                                 # no letter for this decision: no call was made
        return None, {"llm_attempted": False, "used": used, "cap": limit, "provider": provider}
    if never_sent(letter):                             # no key, no network, bad certificate: nothing reached Groq
        return letter, {"llm_attempted": False, "not_sent": True, "used": used, "cap": limit, "provider": provider}
    _record(path, {"timestamp": datetime.now().isoformat(timespec="seconds"), "claim_id": assessment.get("claim_id"),
                   "provider": provider, "source": letter.get("source"), "seconds": round(time.perf_counter() - t0, 2),
                   "note": (letter.get("note") or "")[:120]})
    return letter, {"llm_attempted": True, "used": used + 1, "cap": limit, "provider": provider}
