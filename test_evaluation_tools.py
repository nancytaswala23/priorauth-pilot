"""
Tests for src/agent/eval_tools.py: the labeling sheet, scoring, the lock and the latency report (Rekha).
    python test_evaluation_tools.py
No LLM, and the real database is only ever opened read-only (and checked to be unchanged).
"""
import csv
import io
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

os.environ["LLM_PROVIDER"] = "none"
ROOT = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="pa_eval_"))
os.environ["PA_LLM_LOG"] = str(TMP / "llm.csv")
sys.path.insert(0, str(ROOT / "src" / "agent"))
sys.path.insert(0, str(ROOT / "src" / "rag"))
import eval_tools as et  # noqa: E402
import evaluate_claim as ev  # noqa: E402

FAILED = []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILED.append(label)


DB_STAMP = (ev.DB_PATH.stat().st_mtime_ns, ev.DB_PATH.stat().st_size) if ev.DB_PATH.exists() else None


def scratch():
    """In-memory copy of the data plus every case the tools must handle."""
    import sqlite3
    import pandas as pd
    con = sqlite3.connect(":memory:")
    pat = pd.read_csv(ROOT / "data" / "patients_sample.csv")
    clm = pd.read_csv(ROOT / "data" / "claims_sample.csv")
    clm = clm[clm["claim_id"] <= "C10312"]          # only the original 313 claims, so the tests do not change when the data grows
    pat = pd.concat([pat, pd.DataFrame([
        {"patient_id": "P9000", "age": 16, "gender": "F", "state": "CA", "insurance": "SampleCommercial", "created_at": "2026-01-01"},
        {"patient_id": "P9001", "age": 60, "gender": "M", "state": "CA", "insurance": "Medicare", "created_at": "2026-01-01"}])], ignore_index=True)
    new = [("C99001", "P1000", 73721, "M25.561", 2, False), ("C99002", "P1000", 73721, "M25.561", 2, False),
           ("C99003", "P1000", 73721, "M25.561", 2, False), ("C99010", "P9000", 72148, "M54.16", 8, False),
           ("C99011", "P9001", 72148, "M54.16", 8, False)]
    clm = pd.concat([clm, pd.DataFrame([{"claim_id": c, "patient_id": p, "procedure_code": code, "diagnosis_code": dx,
                                         "date_of_service": "2026-06-01", "conservative_treatment_weeks": w, "red_flag_present": rf,
                                         "created_at": "2026-06-01T00:00:00"} for c, p, code, dx, w, rf in new])], ignore_index=True)
    clm["place_of_service"] = [("outpatient_imaging" if c.startswith("C99") else None) for c in clm["claim_id"]]
    pat.to_sql("patients", con, index=False)
    clm.to_sql("claims", con, index=False)
    pd.DataFrame([{"claim_id": "C99001", "xray_done": 1, "acute_injury": 0, "mechanical_symptoms": 1, "xray_oa_severity": "mild"},
                  {"claim_id": "C99002", "xray_done": 1, "acute_injury": 0, "mechanical_symptoms": 1, "xray_oa_severity": "moderate"},
                  {"claim_id": "C99003", "xray_done": 1, "acute_injury": 0, "mechanical_symptoms": None, "xray_oa_severity": "mild"}
                  ]).to_sql("claim_clinical", con, index=False)
    return con


con = scratch()

# ------------------------------------------------------------------ the labeling sheet
print("\n== The labeling sheet picks claims from the DATA only and leaves every label empty")
real_run_agent = et.ag.run_agent
et.ag.run_agent = lambda *a, **k: (_ for _ in ()).throw(AssertionError("the sheet must never run the agent"))
try:
    rows, notes = et.build_sheet(con, per_group=2, seed=1)
    never_ran_agent = True
except AssertionError:
    rows, notes, never_ran_agent = [], [], False
finally:
    et.ag.run_agent = real_run_agent
check("building the sheet never runs the agent (labels cannot be influenced by its answers)", never_ran_agent and rows)
check("every label column is empty", all(r[c] == "" for r in rows for c in et.LABEL_COLUMNS))
check("the columns are exactly the facts plus the empty labels (no agent verdict column)",
      list(rows[0]) == et.SHEET_FACT_COLUMNS + et.LABEL_COLUMNS)
why = " | ".join(r["why_selected"] for r in rows)
for label, key in [("office visit", "office visit"), ("red flag", "red flag documented"), ("under 18", "patient under 18"),
                   ("Medicare outside JK", "Medicare patient outside region JK"), ("empty clinical field", "a required clinical field is empty")]:
    check(f"edge case present: {label}", key in why)
check("2 sampled claims per group that has data (lumbar, knee)",
      sum("sample of lumbar_mri" in r["why_selected"] for r in rows) == 2 and sum("sample of knee_mri" in r["why_selected"] for r in rows) == 2)
check("groups with no claims yet are reported, not silently skipped", any("No claims yet for cervical_mri" in n for n in notes))
check("each row says where to read: the policy, and the sections", all(r["policy_found"] and "sections_to_read" in r for r in rows)
      and any(r["policy_found"].startswith("NO POLICY") for r in rows))
check("claim ids are not repeated", len({r["claim_id"] for r in rows}) == len(rows))
check("the same seed gives the same sheet", [r["claim_id"] for r in et.build_sheet(con, 2, 1)[0]] == [r["claim_id"] for r in rows])
check("a different seed gives a different sample", [r["claim_id"] for r in et.build_sheet(con, 2, 2)[0]] != [r["claim_id"] for r in rows])
sheet_path = TMP / "sheet.csv"
et.write_sheet(rows, sheet_path)
back, cols = et.load_labels(sheet_path)
check("the sheet is a valid CSV that load_labels can read back", len(back) == len(rows) and cols == et.SHEET_FACT_COLUMNS + et.LABEL_COLUMNS)

# ------------------------------------------------------------------ scoring
print("\n== Scoring against labels written by hand from the policy text")
cols = ["claim_id", "procedure_code", "payer", "expected_decision", "expected_routing", "expected_failed_rules",
        "expected_needs_judgment", "rationale", "labeled_by", "reviewed_by"]
GOOD = [("C10001", "72149", "SampleCommercial", "DOES_NOT_MEET_CRITERIA", "HUMAN_REVIEW", "lumbar_r1", "", "3 weeks, no red flag"),
        ("C10286", "72148", "SampleCommercial", "MEETS_CRITERIA", "READY_TO_SUBMIT", "", "", "red-flag exception"),
        ("C10006", "72148", "SampleCommercial", "MEETS_CRITERIA", "READY_TO_SUBMIT", "", "", "12 weeks"),
        ("C10203", "72148", "Medicare", "DOES_NOT_MEET_CRITERIA", "HUMAN_REVIEW", "lumbar_r1", "", "3 weeks"),
        ("C10000", "99214", "SampleCommercial", "NOT_ASSESSED", "HUMAN_REVIEW", "", "", "office visit"),
        ("C99001", "73721", "SampleCommercial", "MEETS_CRITERIA", "READY_TO_SUBMIT", "", "no", "mechanical symptoms, mild arthritis"),
        ("C99002", "73721", "SampleCommercial", "NOT_ASSESSED", "HUMAN_REVIEW", "", "yes", "arthritis may explain the symptoms"),
        ("C99003", "73721", "SampleCommercial", "NEEDS_DOCS", "REQUEST_DOCUMENTATION", "", "no", "mechanical symptoms not documented"),
        ("C99010", "72148", "SampleCommercial", "NEEDS_DOCS", "HUMAN_REVIEW", "age_18", "", "16 years old, the age assumption"),
        ("C99011", "72148", "Medicare", "NOT_ASSESSED", "HUMAN_REVIEW", "", "", "no policy for Medicare region JE")]


def mk(rows_, columns=cols, labeler="Nancy", reviewer="Rekha"):
    return [dict(zip(columns, list(r[:7]) + [r[7], labeler, reviewer])) for r in rows_]


rows_ok = mk(GOOD)
s = et.score(rows_ok, cols, con)
check("every label that is right is scored right (10 claims, all checks)", s["accuracy"]["exact"] == (10, 10) and not s["mismatches"])
check("each check is reported (decision, routing, failed rules, needs-judgment)", set(s["accuracy"]) == {"decision", "routing", "failed_rules", "judgment", "exact"})
check("results are grouped by procedure group", {"lumbar_mri", "knee_mri", "(not in library)"} <= set(s["by_group"]))
bad = mk(GOOD)
bad[0]["expected_decision"], bad[0]["expected_routing"], bad[0]["expected_failed_rules"] = "MEETS_CRITERIA", "READY_TO_SUBMIT", ""
s2 = et.score(bad, cols, con)
check("a wrong label is caught: 1 disagreement, decision 9 of 10", len(s2["mismatches"]) == 1 and s2["accuracy"]["decision"] == (9, 10)
      and s2["mismatches"][0]["claim_id"] == "C10001")
check("the confusion matrix shows expected MEETS vs the agent's DOES_NOT_MEET", s2["confusion"]["MEETS_CRITERIA"].get("DOES_NOT_MEET_CRITERIA") == 1)
text = et.format_score(s2, [], "x.csv")
check("the report warns never to change a label to match the agent", "Do NOT change a label to match the agent" in text and "C10001" in text)
w = mk(GOOD)
w[0]["expected_failed_rules"] = ""
check("only the failed-rules label wrong: decision right, failed rules wrong",
      (lambda m: m["checks"]["decision"] and not m["checks"]["failed_rules"])(et.score(w, cols, con)["mismatches"][0]))
j = mk(GOOD)
j[6]["expected_needs_judgment"] = "no"
check("a wrong needs-judgment label is caught", not et.score(j, cols, con)["mismatches"][0]["checks"]["judgment"])
no_j = [c for c in cols if c != "expected_needs_judgment"]
sj = et.score([{k: v for k, v in r.items() if k != "expected_needs_judgment"} for r in rows_ok], no_j, con)
check("without a needs-judgment column that check is skipped", "judgment" not in sj["accuracy"] and sj["accuracy"]["exact"] == (10, 10))
sx = et.score([{**rows_ok[0], "claim_id": "C00000"}], cols, con)
check("a claim that is not in the database is not scored, and is counted as not found", sx["n_scored"] == 0 and sx["n_not_found"] == 1)
check("lists are read leniently: 'lumbar_r1; age_18, tka_r2'", et.parse_list("lumbar_r1; age_18, tka_r2") == ["age_18", "lumbar_r1", "tka_r2"])

# ------------------------------------------------------------------ problems with the labeled file
print("\n== Problems with the labeled file itself")
index = {c["claim_id"]: c for c in et.all_claims(con)}
msgs = lambda r, c=cols: [m for _l, m in et.label_problems(r, c, index)]   # noqa: E731
check("a clean file has no problems", not et.label_problems(rows_ok, cols, index))
check("the same person labeling and reviewing is flagged", any("same person" in m for m in msgs(mk(GOOD, labeler="Nancy", reviewer="nancy"))))
check("a blank reviewer is flagged", any("must both be filled" in m for m in msgs(mk(GOOD, reviewer=""))))
dup = mk(GOOD) + [mk(GOOD)[0]]
check("a claim listed twice is an error", any("listed twice" in m for m in msgs(dup)))
check("an unknown claim is an error", any("not found" in m for m in msgs([{**rows_ok[0], "claim_id": "C00000"}])))
check("an invalid decision value is an error", any("expected_decision" in m for m in msgs([{**rows_ok[0], "expected_decision": "APPROVED"}])))
check("an invalid routing value is an error", any("expected_routing" in m for m in msgs([{**rows_ok[0], "expected_routing": "AUTO"}])))
check("a label that contradicts the routing table is flagged (MEETS with HUMAN_REVIEW)",
      any("contradicts the routing table" in m for m in msgs([{**rows_ok[1], "expected_routing": "HUMAN_REVIEW"}])))
check("a procedure code that disagrees with the database is flagged", any("procedure_code" in m for m in msgs([{**rows_ok[0], "procedure_code": "72148"}])))
check("a missing required column is an error", any("missing column" in m for m in msgs(rows_ok, [c for c in cols if c != "labeled_by"])))

# ------------------------------------------------------------------ the lock (Day 1: never change a label after seeing the output)
print("\n== The lock: a label must not change after the agent's output has been seen")
lf = TMP / "labels.csv"
lf.write_text("claim_id,expected_decision\nC10001,DOES_NOT_MEET_CRITERIA\n", encoding="utf-8")
import hashlib
h1 = hashlib.sha256(lf.read_bytes()).hexdigest()
check("with no lock and no --lock, nothing happens", et.check_lock(lf, h1, create=False) is None)
check("--lock records a fingerprint", "locked" in et.check_lock(lf, h1, create=True) and lf.with_suffix(".lock").exists())
check("unchanged labels are reported as unchanged", "unchanged" in et.check_lock(lf, h1, create=False))
lf.write_text("claim_id,expected_decision\nC10001,MEETS_CRITERIA\n", encoding="utf-8")
h2 = hashlib.sha256(lf.read_bytes()).hexdigest()
check("a changed label is flagged loudly", "CHANGED" in et.check_lock(lf, h2, create=False))

# ------------------------------------------------------------------ latency
print("\n== Latency report")
ids = [r["claim_id"] for r in rows][:12]
rep = et.latency(con, ids, with_letter=True, use_langgraph=False)
check("every step is timed, and the whole assessment too", {"ingest", "retrieve_policy", "route"} <= set(rep["nodes"]) and rep["total"]["n"] == len(ids))
check("the numbers are sane (median <= p95 <= max, none negative)",
      all(0 <= s_["median"] <= s_["p95"] <= s_["max"] for s_ in list(rep["nodes"].values()) + [rep["total"]]))
check("every claim reaches 'route'", rep["nodes"]["route"]["n"] == len(ids))
rep2 = et.latency(con, ids, with_letter=False, use_langgraph=False)
check("with letters off there are no letter steps", "draft_letter" not in rep2["nodes"])
out = et.format_latency(rep)
check("the report prints a table with median and p95 and points to Yashasvi's measured LLM letter times",
      "median ms" in out and "whole assessment" in out and "letter_eval.txt" in out)
check("percentile is right", et.percentile([1, 2, 3, 4, 5], 0.5) == 3 and abs(et.percentile([1, 2, 3, 4, 5], 0.95) - 4.8) < 1e-9)

# ------------------------------------------------------------------ CSV mode (when the database file is out of date)
print("\n== PA_USE_CSV=1 reads the data CSVs instead of the database file")
os.environ["PA_USE_CSV"] = "1"
try:
    csv_con, csv_kind = et.open_db()
    n_csv = sum(1 for _ in open(ROOT / "data" / "claims_sample.csv", encoding="utf-8-sig")) - 1
    check("open_db() reads the CSVs and says so", csv_kind == "csv" and csv_con.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == n_csv)
    has_cc = (ROOT / "data" / "claim_clinical_sample.csv").exists()
    try:
        csv_con.execute("SELECT COUNT(*) FROM claim_clinical")
        loaded = True
    except Exception:  # noqa: BLE001
        loaded = False
    check("claim_clinical is loaded when its CSV exists", loaded == has_cc)
finally:
    del os.environ["PA_USE_CSV"]

# ------------------------------------------------------------------ the command line, on the real data (read-only)
print("\n== Command line")
sheet_out = TMP / "cli_sheet.csv"
buf = io.StringIO()
with redirect_stdout(buf):
    c1 = et.main(["sheet", "--per-group", "2", "--out", str(sheet_out)])
check("`sheet` writes a file and explains how to label", c1 == 0 and sheet_out.exists() and "HOW TO LABEL" in buf.getvalue())
sm = TMP / "mini_labels.csv"
with open(sm, "w", newline="", encoding="utf-8") as f:
    w_ = csv.writer(f)
    w_.writerow(cols)
    for r in GOOD[:4]:
        w_.writerow(list(r[:7]) + [r[7], "Nancy", "Rekha"])
buf = io.StringIO()
with redirect_stdout(buf):
    c2 = et.main(["score", str(sm)])
check("`score` prints the report: 4 of 4 correct", c2 == 0 and "4/4 (100%)" in buf.getvalue())
buf = io.StringIO()
with redirect_stdout(buf):
    c3 = et.main(["latency", "--limit", "6"])
check("`latency` prints the table", c3 == 0 and "whole assessment" in buf.getvalue())
if DB_STAMP is not None and (ev.DB_PATH.stat().st_mtime_ns, ev.DB_PATH.stat().st_size) != DB_STAMP:
    check("the real database was not changed", False)
elif DB_STAMP is not None:
    check("the real database was not changed (read-only)", True)

print("\nFAILED:" if FAILED else "\nALL CHECKS PASSED")
for f in FAILED:
    print("  -", f)
sys.exit(1 if FAILED else 0)
