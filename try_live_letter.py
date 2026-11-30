#!/usr/bin/env python3
"""
try_live_letter.py -- ONE real LLM letter through the agent graph, on a throwaway claim that has ALL its data.

    python3 try_live_letter.py                 # shows the plan, sends NOTHING
    python3 try_live_letter.py --go            # sends ONE request to Groq (about 3-4K tokens)
    python3 try_live_letter.py --claim missing --go     # a claim with a missing field (the letter lists what is missing)
    python3 try_live_letter.py --provider none --go     # same run with the free template letter, no API call

Why a throwaway claim: the real data has no place_of_service yet, so a real LLM letter would fail that one
check and be thrown away (the call would still be spent). This knee claim is built in memory with
place_of_service and its clinical fields, so the LLM letter can pass all 10 checks. The real database is not touched.

Every real attempt is counted in analysis/llm_usage_log.csv and capped (default 13, PA_LLM_CAP).
Wait about a minute between runs: the Groq free tier allows 8,000 tokens a minute.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for p in (ROOT / "src" / "agent", ROOT / "src" / "rag"):
    sys.path.insert(0, str(p))
import pandas as pd  # noqa: E402
import agent_graph as ag  # noqa: E402
import llm_guard  # noqa: E402
import letter as letter_mod  # noqa: E402


def scratch_with_knee_claims():
    con = sqlite3.connect(":memory:")
    pd.read_csv(ROOT / "data" / "patients_sample.csv").to_sql("patients", con, index=False)
    claims = pd.read_csv(ROOT / "data" / "claims_sample.csv")
    claims = claims[claims["claim_id"] <= "C10312"].drop(columns=["place_of_service"], errors="ignore")
    claims.to_sql("claims", con, index=False)
    con.execute("ALTER TABLE claims ADD COLUMN place_of_service TEXT")
    con.execute("CREATE TABLE claim_clinical (claim_id TEXT, xray_done INTEGER, acute_injury INTEGER, "
                "mechanical_symptoms INTEGER, xray_oa_severity TEXT)")
    for cid, mech in (("C99001", 1), ("C99003", None)):       # complete claim / mechanical symptoms not documented
        con.execute("INSERT INTO claims (claim_id, patient_id, procedure_code, diagnosis_code, date_of_service, "
                    "conservative_treatment_weeks, red_flag_present, created_at, place_of_service) VALUES (?,?,?,?,?,?,?,?,?)",
                    [cid, "P1000", 73721, "M25.561", "2026-06-01", 2, 0, "2026-06-01T00:00:00", "outpatient_imaging"])
        con.execute("INSERT INTO claim_clinical VALUES (?,?,?,?,?)", [cid, 1, 0, mech, "mild"])
    return con


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claim", choices=["meets", "missing"], default="meets")
    ap.add_argument("--provider", default="groq")
    ap.add_argument("--go", action="store_true", help="actually send the request")
    args = ap.parse_args()
    provider = args.provider.strip().lower()
    free = provider in llm_guard.FREE
    cid = {"meets": "C99001", "missing": "C99003"}[args.claim]
    used, cap = llm_guard.calls_used(), llm_guard.cap()

    print(f"Throwaway knee MRI claim {cid} ({'all data present' if args.claim == 'meets' else 'mechanical symptoms not documented'}),"
          f" place of service documented.")
    print(f"Provider: {provider}.  LLM calls logged so far: {used} of {cap}.")
    if not free and not args.go:
        print("\nNothing was sent. Add --go to send ONE request to Groq (about 3-4K tokens, counted in the usage log).")
        return 0
    if not free:
        try:
            letter_mod._load_dotenv()
        except Exception:  # noqa: BLE001
            pass
        import os
        if not os.environ.get("GROQ_API_KEY") and provider == "groq":
            print("\nNo GROQ_API_KEY found (.env in the repo root). Nothing was sent.")
            return 1

    state = ag.run_agent(cid, con=scratch_with_knee_claims(), llm_provider=provider, use_langgraph=False)
    L = state["letter"]
    print(f"\nDecision: {state['decision']} / {state['routing']}")
    if not L:
        print("No letter was drafted for this decision.")
        return 0
    print(f"Letter written by: {L['source']}" + (f"\n  note: {L['note']}" if L.get("note") else ""))
    checks = state["letter_checks"] or {}
    failing = [k for k, v in checks.items() if v is False and k != "all_passed"]
    print(f"Letter checks: {sum(1 for k, v in checks.items() if v is True and k != 'all_passed')} of 10 passed"
          + (f"; failing: {failing}" if failing else "; all passed"))
    info = state.get("llm_info", {})
    if info.get("llm_attempted"):
        print(f"LLM calls logged: {info['used']} of {info['cap']}  (the request reached {provider})")
    elif info.get("cap_reached"):
        print("The cap was reached, so the template letter was used and nothing was sent.")
    elif info.get("not_sent"):
        print("The request never reached Groq (no key, no network or a certificate problem), so it was not counted.")
    print("\n" + "=" * 60 + "\n" + letter_mod.letter_to_text(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
