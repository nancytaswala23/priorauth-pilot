#!/usr/bin/env python3
"""
check_groq_limit.py -- see how much of your Groq limit is left (owner: Rekha).

    python3 check_groq_limit.py

It sends ONE tiny request (about 10 tokens, 1 request) and prints the limits Groq reports back. It does not
draft a letter and is not counted in analysis/llm_usage_log.csv. The key is read from the GROQ_API_KEY
environment variable or from .env in the repo root. Nothing is ever printed that contains the key.

If you are already over a limit, Groq refuses the request (HTTP 429) and says which limit and how much is used;
this script prints that message, which is the answer you wanted.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "https://api.groq.com/openai/v1/chat/completions"
HEADERS = ["x-ratelimit-limit-requests", "x-ratelimit-remaining-requests", "x-ratelimit-reset-requests",
           "x-ratelimit-limit-tokens", "x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens"]


def load_env():
    """KEY=VALUE lines from .env in the repo root (the same file letter.py reads)."""
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def format_limits(headers, used_tokens=None):
    """Turn Groq's rate-limit headers into plain sentences. `headers` is any dict-like (case-insensitive get)."""
    get = lambda name: headers.get(name) if headers else None   # noqa: E731
    lines = []
    if get("x-ratelimit-remaining-requests") is not None:
        lines.append(f"Requests today:   {get('x-ratelimit-remaining-requests')} left of {get('x-ratelimit-limit-requests')}"
                     f"   (resets in {get('x-ratelimit-reset-requests')})")
    if get("x-ratelimit-remaining-tokens") is not None:
        lines.append(f"Tokens this minute: {get('x-ratelimit-remaining-tokens')} left of {get('x-ratelimit-limit-tokens')}"
                     f"   (resets in {get('x-ratelimit-reset-tokens')})")
    if not lines:
        lines.append("Groq did not send limit headers for this request. Open the Groq console: Settings -> Limits, "
                     "and Dashboard -> Usage.")
    if used_tokens is not None:
        lines.append(f"This check used {used_tokens} tokens.")
    lines.append("The DAILY token limit is not in these headers: see the Groq console (Dashboard -> Usage) for it.")
    return lines


def main():
    load_env()
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        print("No GROQ_API_KEY found. Put this line in a file named .env in the repo root:\n  GROQ_API_KEY=your_key_here")
        return 1
    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
    body = json.dumps({"model": model, "max_tokens": 8, "temperature": 0,
                       "messages": [{"role": "user", "content": "Reply with the word ok."}]}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": "PriorAuthPilot/1.0"})
    print(f"Sending 1 tiny request to Groq (model {model}) ...")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
            print("Key works.\n")
            print("\n".join(format_limits(resp.headers, (data.get("usage") or {}).get("total_tokens"))))
            return 0
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", {}).get("message", detail)
        except ValueError:
            pass
        if e.code == 401:
            print("Groq says the key is not valid (HTTP 401). Check that you copied all of it, with no spaces.")
        elif e.code == 429:
            print("You are at a Groq limit right now (HTTP 429). Groq says:\n  " + detail[:500])
            print("\n".join(["", *format_limits(e.headers)]))
        else:
            print(f"Groq returned HTTP {e.code}: {detail[:300]}")
        return 1
    except urllib.error.URLError as e:
        if "CERTIFICATE_VERIFY_FAILED" in str(e.reason):
            v = f"{sys.version_info.major}.{sys.version_info.minor}"
            print("Your Python cannot verify Groq's security certificate. This is a common Mac problem with Python "
                  "installed from python.org.\nThe request never reached Groq, so nothing was used.\n\n"
                  "Fix, either one:\n"
                  "  A) for this terminal window only:   export SSL_CERT_FILE=$(python3 -m certifi)\n"
                  f"  B) once and for all:                 open \"/Applications/Python {v}/Install Certificates.command\"\n"
                  "If certifi is missing, first run:      python3 -m pip install certifi")
        else:
            print(f"Could not reach Groq: {e.reason}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
