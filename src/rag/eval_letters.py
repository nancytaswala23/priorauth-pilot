"""
Measure letter drafting on many claims (owner: Yashasvi).

For each claim whose procedure is in our policy library:
  1. run the agent's assessment (Rekha's evaluate_claim)
  2. if the decision is MEETS_CRITERIA or NEEDS_DOCS, draft a letter (Groq or template)
  3. record which checks passed, whether the LLM letter was used or fell back, and the time taken

Usage (from the repo root; stop the Streamlit app first, it locks the database):
    python src/rag/eval_letters.py                    # provider from .env, first 20 letters
    python src/rag/eval_letters.py --limit 50 --sleep 2
    python src/rag/eval_letters.py --provider template  # no API calls, quick baseline

Writes:
    analysis/letter_eval.csv   one row per claim
    analysis/letter_eval.txt   the summary printed below
"""

import argparse
import csv
import os
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for p in (REPO_ROOT, REPO_ROOT / "src" / "rag"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from letter import DRAFT_FOR, draft_letter, _load_dotenv  # noqa: E402
from rag_pipeline import load_config  # noqa: E402

CHECKS = ["billing_code_present", "place_of_service_present", "auth_duration_present", "follow_up_present",
          "citations_valid", "no_invented_numbers", "no_decision_language", "assumptions_labeled",
          "policy_sections_cited", "documentation_complete"]


def policy_codes():
    codes = set()
    for p in load_config()["policies"]:
        codes.update(str(c) for c in (p.get("procedure_codes") or [p["procedure_code"]]))
    return codes


def load_claims():
    """Claims joined with patients, read from the same CSVs the database is built from."""
    data = REPO_ROOT / "data"
    with open(data / "patients_sample.csv", newline="", encoding="utf-8") as f:
        patients = {r["patient_id"]: r for r in csv.DictReader(f)}
    claims = []
    with open(data / "claims_sample.csv", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if "place_of_service" not in (reader.fieldnames or []):
            print("NOTE: data/claims_sample.csv has no place_of_service column; letters will read it from the "
                  "agent's assessment only. Check that this CSV is the current export.\n")
        for r in reader:
            p = patients.get(r["patient_id"], {})
            claims.append({**r, "age": p.get("age"), "gender": p.get("gender"),
                           "state": p.get("state"), "insurance": p.get("insurance")})
    return claims


def pct(n, d):
    return f"{n}/{d} ({n / d:.0%})" if d else "0/0"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default=None, help="groq | gemini | ollama | template (default: LLM_PROVIDER from .env)")
    ap.add_argument("--limit", type=int, default=20, help="max letters to draft (protects the free-tier limit)")
    ap.add_argument("--sleep", type=float, default=2.0, help="seconds to wait between LLM calls")
    ap.add_argument("--groups", default="",
                    help="only these procedure groups, comma-separated, e.g. \"knee replacement,lumbar ESI,CPAP\"")
    ap.add_argument("--per-procedure", type=int, default=0,
                    help="draft at most N letters per procedure group, so every procedure is covered "
                         "(the overall --limit still applies)")
    args = ap.parse_args()

    _load_dotenv()
    provider = (args.provider or os.environ.get("LLM_PROVIDER", "none")).lower()
    use_llm = provider in ("groq", "gemini", "ollama")

    from src.agent.evaluate_claim import evaluate_claim  # Rekha's agent

    codes = policy_codes()
    claims = [c for c in load_claims() if str(c["procedure_code"]) in codes]
    print(f"{len(claims)} claims with procedures in our policy library. Provider: {provider}. Limit: {args.limit} letters.\n")

    GROUPS = {"72148": "lumbar MRI", "72149": "lumbar MRI", "72158": "lumbar MRI", "72141": "cervical MRI",
              "73721": "knee MRI", "70551": "brain MRI", "70553": "brain MRI", "62323": "lumbar ESI",
              "64483": "lumbar ESI", "27447": "knee replacement", "95806": "sleep testing", "G0399": "sleep testing",
              "95810": "sleep testing", "95811": "sleep testing", "E0601": "CPAP"}
    per_group = Counter()
    only_groups = {g.strip().lower() for g in args.groups.split(",") if g.strip()}
    rows, decisions = [], Counter()
    eval_times, letter_times = [], []
    drafted = 0
    for c in claims:
        if drafted >= args.limit:
            break
        t0 = time.perf_counter()
        try:
            ev = evaluate_claim(c["claim_id"])
        except Exception as e:
            rows.append({"claim_id": c["claim_id"], "error": f"evaluate_claim: {e}"})
            continue
        eval_times.append(time.perf_counter() - t0)
        decision = ev.get("decision")
        decisions[decision] += 1
        if decision not in DRAFT_FOR:
            continue
        group = GROUPS.get(str(c["procedure_code"]), str(c["procedure_code"]))
        if only_groups and group.lower() not in only_groups:
            continue
        if args.per_procedure and per_group[group] >= args.per_procedure:
            continue
        per_group[group] += 1

        t1 = time.perf_counter()
        letter = draft_letter(ev, claim=c, provider=provider if use_llm else "none")
        letter_times.append(time.perf_counter() - t1)
        drafted += 1

        accepted = use_llm and letter["source"].startswith(provider + ":")
        llm_attempt = letter if accepted else letter.get("rejected_llm_letter")
        note = letter.get("note", "")
        row = {"claim_id": c["claim_id"], "procedure_code": c["procedure_code"], "group": group, "decision": decision,
               "source": letter["source"],
               "outcome": ("template" if not use_llm else
                           "llm_accepted" if accepted else
                           "llm_failed_checks" if "failed checks" in note else
                           "llm_unavailable" if "unavailable" in note else "template"),
               "seconds": round(letter_times[-1], 2), "note": note}
        for k in CHECKS:
            row[f"final_{k}"] = letter["checks"].get(k)
            row[f"llm_{k}"] = llm_attempt["checks"].get(k) if llm_attempt else None
        rows.append(row)
        print(f"  {c['claim_id']} {c['procedure_code']} {decision:<22} {row['outcome']:<18} {row['seconds']}s")
        if use_llm:
            time.sleep(args.sleep)

    letters = [r for r in rows if "outcome" in r]
    outcomes = Counter(r["outcome"] for r in letters)
    llm_rows = [r for r in letters if r.get(f"llm_{CHECKS[0]}") is not None]

    lines = ["", "=" * 60, "LETTER EVALUATION", "=" * 60,
             f"Claims assessed: {sum(decisions.values())}   decisions: " +
             ", ".join(f"{k}={v}" for k, v in decisions.most_common()),
             f"Letters drafted: {len(letters)} (MEETS_CRITERIA / NEEDS_DOCS only)", ""]
    if use_llm:
        lines += [f"LLM letter accepted (passed all checks): {pct(outcomes['llm_accepted'], len(letters))}",
                  f"LLM letter rejected (failed a check):    {pct(outcomes['llm_failed_checks'], len(letters))}",
                  f"LLM unavailable (key/limit/network):     {pct(outcomes['llm_unavailable'], len(letters))}", ""]
    lines.append("Check pass rate              final letter" + ("    LLM attempt" if use_llm else ""))
    for k in CHECKS:
        fin = sum(1 for r in letters if r.get(f"final_{k}"))
        line = f"  {k:<28} {pct(fin, len(letters)):<16}"
        if use_llm:
            line += pct(sum(1 for r in llm_rows if r.get(f"llm_{k}")), len(llm_rows))
        lines.append(line)
    if args.per_procedure or len({r.get("group") for r in letters}) > 1:
        lines += ["", "All checks passed, by procedure group (final letter)"]
        for g in sorted({r["group"] for r in letters}):
            grp = [r for r in letters if r["group"] == g]
            ok = sum(1 for r in grp if all(r.get(f"final_{k}") for k in CHECKS))
            lines.append(f"  {g:<18} {pct(ok, len(grp))}")
    if letter_times:
        lines += ["", f"Time per letter:     mean {statistics.mean(letter_times):.2f}s  "
                      f"median {statistics.median(letter_times):.2f}s  max {max(letter_times):.2f}s"]
    if eval_times:
        lines.append(f"Time per assessment: mean {statistics.mean(eval_times):.3f}s  median {statistics.median(eval_times):.3f}s")
    errors = [r for r in rows if "error" in r]
    if errors:
        lines.append(f"\n{len(errors)} claims failed in evaluate_claim (first: {errors[0]['error'][:100]})")
    summary = "\n".join(lines)
    print(summary)

    out = REPO_ROOT / "analysis"
    out.mkdir(exist_ok=True)
    fields = sorted({k for r in rows for k in r}, key=lambda k: (k not in ("claim_id", "procedure_code", "decision",
                                                                          "source", "outcome", "seconds"), k))
    with open(out / "letter_eval.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    (out / "letter_eval.txt").write_text(summary.strip() + "\n", encoding="utf-8")
    print(f"\nSaved analysis/letter_eval.csv and analysis/letter_eval.txt")


if __name__ == "__main__":
    main()