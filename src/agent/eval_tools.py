"""
Evaluation tools (owner: Rekha): a labeling sheet, scoring against labeled claims, and a latency report.

    python3 src/agent/eval_tools.py sheet   [--per-group 5] [--seed 7] [--max 40] [--exclude-designed] [--exclude "C10001,C10003-C10065"]
                                            [--exclude-file seen.txt] [--out analysis/labeling_sheet.csv]
    python3 src/agent/eval_tools.py guide   [--out analysis/labeling_guide.md]
    python3 src/agent/eval_tools.py split   [--sheet analysis/labeling_sheet.csv]       (one file for Nancy, one for Yashasvi)
    python3 src/agent/eval_tools.py merge   nancy_done.csv yashasvi_done.csv [--out analysis/labeled_test_set.csv]
    python3 src/agent/eval_tools.py score   analysis/labeled_test_set.csv [--save] [--lock]
    python3 src/agent/eval_tools.py latency [--limit N] [--mcp] [--save]

None of these calls an LLM (letters, when timed, use the free template). Stop the Streamlit app first: it locks the
database file. The real database is only ever opened READ-ONLY.

THE LABELING RULE (Day 1, section 8): labels are written from the POLICY TEXT before the agent is run, a second
person reviews every label, and a label is never changed after seeing the agent's output. So:
  * `sheet` picks claims using the DATA only (never the agent's answer) and leaves every label column empty.
    Whoever labels must read the policy files in data/raw/policies/, not run the agent.
  * `score` checks the labeled file for problems (same person as labeler and reviewer, a label that contradicts
    the routing table, ...) and, with --lock, records a fingerprint so a later change to the labels is flagged.
"""
import argparse
import csv
import hashlib
import json
import os
import random
import re
import sqlite3
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (Path(__file__).resolve().parent, REPO_ROOT / "src" / "rag"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import agent_graph as ag  # noqa: E402
import evaluate_claim as ev  # noqa: E402
from letter import PROCEDURE_NAMES  # noqa: E402

DECISIONS = {ev.MEETS, ev.NEEDS_DOCS, ev.DOES_NOT_MEET, ev.NOT_ASSESSED}
ROUTINGS = {ev.READY_TO_SUBMIT, ev.REQUEST_DOCS, ev.HUMAN_REVIEW}
# Which routings are consistent with each decision (Day 1, section 4)
ALLOWED_ROUTING = {ev.MEETS: {ev.READY_TO_SUBMIT}, ev.NEEDS_DOCS: {ev.REQUEST_DOCS, ev.HUMAN_REVIEW},
                   ev.DOES_NOT_MEET: {ev.HUMAN_REVIEW}, ev.NOT_ASSESSED: {ev.HUMAN_REVIEW}}
REQUIRED_COLUMNS = ["claim_id", "expected_decision", "expected_routing", "expected_failed_rules", "labeled_by", "reviewed_by"]
LABEL_COLUMNS = ["expected_decision", "expected_routing", "expected_failed_rules", "expected_needs_judgment",
                 "rationale", "labeled_by", "reviewed_by"]
SHEET_FACT_COLUMNS = ["claim_id", "procedure_code", "procedure_name", "payer", "state", "patient_age", "diagnosis_code",
                      "conservative_treatment_weeks", "red_flag_present", "place_of_service", "clinical_fields",
                      "policy_found", "sections_to_read", "why_selected"]


# ================================================================== database
def csv_db():
    """The data CSVs loaded into an in-memory SQLite copy: patients, claims, claim_clinical and procedures if present."""
    import pandas as pd
    con = sqlite3.connect(":memory:")
    for table, name in (("patients", "patients_sample.csv"), ("claims", "claims_sample.csv"),
                        ("claim_clinical", "claim_clinical_sample.csv"), ("procedures", "procedures_sample.csv")):
        f = REPO_ROOT / "data" / name
        if f.exists():
            pd.read_csv(f).to_sql(table, con, index=False)
    return con


def open_db():
    """The real DuckDB file, READ-ONLY; otherwise the data CSVs in memory. Returns (con, kind).
    Set PA_USE_CSV=1 to read the CSVs even when the DuckDB file exists (useful when the database file is out of date)."""
    if os.environ.get("PA_USE_CSV") == "1":
        return csv_db(), "csv"
    try:
        import duckdb
        if ev.DB_PATH.exists():
            return duckdb.connect(str(ev.DB_PATH), read_only=True), "duckdb"
    except ImportError:
        pass
    return csv_db(), "sqlite"


def all_claims(con):
    """Every claim with its patient, plus place_of_service and the clinical fields if the data has them."""
    rows = con.execute("SELECT c.claim_id, c.patient_id, c.procedure_code, c.diagnosis_code, c.conservative_treatment_weeks, "
                       "c.red_flag_present, p.age, p.state, p.insurance FROM claims c "
                       "JOIN patients p ON p.patient_id = c.patient_id ORDER BY c.claim_id").fetchall()
    pos = {}
    try:
        pos = {r[0]: r[1] for r in con.execute("SELECT claim_id, place_of_service FROM claims").fetchall()}
    except Exception:  # noqa: BLE001
        pass
    clinical = {}
    try:
        cur = con.execute("SELECT * FROM claim_clinical")
        cols = [str(d[0]).lower() for d in cur.description]
        for r in cur.fetchall():
            clinical[r[0]] = {c: v for c, v in zip(cols, r) if c != "claim_id"}
    except Exception:  # noqa: BLE001
        pass
    out = []
    for cid, pid, code, dx, weeks, rf, age, state, payer in rows:
        out.append({"claim_id": cid, "patient_id": pid, "procedure_code": str(code), "diagnosis_code": dx,
                    "conservative_treatment_weeks": weeks, "red_flag_present": ev._to_bool(rf), "patient_age": age,
                    "state": state, "payer": payer, "place_of_service": pos.get(cid), "clinical": clinical.get(cid, {})})
    return out


def parse_exclusions(text):
    """'C10001, C10003-C10065' -> a set of claim ids. Ranges are inclusive and use the number after the letter."""
    out = set()
    for item in re.split(r"[,\s;]+", (text or "").strip()):
        if not item:
            continue
        if "-" in item:
            lo, hi = item.split("-", 1)
            prefix = re.match(r"[A-Za-z]*", lo).group(0)
            out |= {f"{prefix}{n}" for n in range(int(lo[len(prefix):]), int(hi.lstrip("Cc")) + 1)}
        else:
            out.add(item.upper())
    return out


def designed_ids(path=None):
    """The ids of the designed test claims (written by scripts/apply_designed_cases.py); empty if the file is missing."""
    path = Path(path or REPO_ROOT / "analysis" / "designed_cases.csv")
    if not path.exists():
        return set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        return {r["claim_id"] for r in csv.DictReader(f)}


# ================================================================== 1. the labeling sheet
def build_sheet(con, per_group=5, seed=7, cfg=None, max_claims=0, exclude=None):
    """Pick claims to label, using the DATA only (never the agent's answer). Returns (rows, notes)."""
    cfg = cfg or ev.load_rules()
    rng = random.Random(seed)
    exclude = set(exclude or ())
    every = all_claims(con)
    claims = [c for c in every if c["claim_id"] not in exclude]      # only these can be picked
    by_id = {c["claim_id"]: c for c in every}
    chosen, why, notes = [], {}, []
    if exclude:
        notes.append(f"{len(exclude & set(by_id))} claims were excluded (designed, or their agent output was already seen).")

    def add(claim, reason):
        if claim["claim_id"] not in why:
            chosen.append(claim["claim_id"])
            why[claim["claim_id"]] = [reason]
        elif reason not in why[claim["claim_id"]]:
            why[claim["claim_id"]].append(reason)

    group_of = {c["claim_id"]: ev.find_group(cfg, c["procedure_code"])[0] for c in every}
    for gname in cfg["procedures"]:
        pool = [c for c in claims if group_of[c["claim_id"]] == gname]
        if not pool:
            had = sum(1 for c in every if group_of[c["claim_id"]] == gname)
            notes.append(f"No independent claims for {gname}: all {had} were excluded." if had else f"No claims yet for {gname}: waiting for the new data.")
            continue
        for c in rng.sample(pool, min(per_group, len(pool))):
            add(c, f"sample of {gname}")
    in_library = [c for c in claims if group_of[c["claim_id"]]]

    def edge(label, pool, k):
        if not pool:
            notes.append(f"Edge case not available in the data yet: {label}.")
            return
        for c in rng.sample(pool, min(k, len(pool))):
            add(c, f"edge case: {label}")

    edge("office visit (not in the policy library)", [c for c in claims if not group_of[c["claim_id"]]], 2)
    edge("red flag documented", [c for c in in_library if c["red_flag_present"]], 3)
    edge("a required clinical field is empty",
         [c for c in in_library if c["clinical"] and any(
             v is None for k, v in c["clinical"].items()
             if k in {f for r in cfg["procedures"][group_of[c["claim_id"]]]["rules"] for f in ev.rule_fields(r["rule"])})], 3)
    edge("patient under 18 (the age assumption)", [c for c in in_library if c["patient_age"] is not None and c["patient_age"] < 18], 2)
    from rag_pipeline import jurisdiction_for_state
    edge("Medicare patient outside region JK",
         [c for c in in_library if c["payer"] == "Medicare" and jurisdiction_for_state(c["state"]) != "JK"], 2)

    if max_claims and len(chosen) > max_claims:           # trim ordinary samples from the end; edge cases are always kept
        sample_only = [cid for cid in chosen if all(r.startswith("sample of") for r in why[cid])]
        while len(chosen) > max_claims and sample_only:
            drop = sample_only.pop()
            chosen.remove(drop)
            why.pop(drop)
        if len(chosen) > max_claims:
            notes.append(f"The edge cases alone are {len(chosen)} claims, more than --max {max_claims}.")
    import agent_tools
    rows = []
    for cid in chosen:
        c = by_id[cid]
        pol = agent_tools.retrieve_policy(c["procedure_code"], c["payer"], c["state"], use_mcp=False)
        rows.append({
            "claim_id": cid, "procedure_code": c["procedure_code"], "procedure_name": PROCEDURE_NAMES.get(c["procedure_code"], ""),
            "payer": c["payer"], "state": c["state"], "patient_age": c["patient_age"], "diagnosis_code": c["diagnosis_code"],
            "conservative_treatment_weeks": c["conservative_treatment_weeks"],
            "red_flag_present": "yes" if c["red_flag_present"] else "no", "place_of_service": c["place_of_service"] or "",
            "clinical_fields": "; ".join(f"{k}={v}" for k, v in sorted(c["clinical"].items())),
            "policy_found": (pol["policy_id"] if pol.get("found") else f"NO POLICY ({pol.get('reason')})"),
            "sections_to_read": "; ".join(s["chunk_id"].split("::")[1] for s in pol.get("sections", [])),
            "why_selected": " | ".join(why[cid]), **{col: "" for col in LABEL_COLUMNS}})
    return rows, notes


def write_sheet(rows, path):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_FACT_COLUMNS + LABEL_COLUMNS)
        w.writeheader()
        w.writerows(rows)


def split_sheet(sheet, out_dir):
    """Two files, one per labeler, balanced in size. A whole procedure group goes to one person, so each reads fewer policies."""
    cfg = ev.load_rules()
    rows, cols = load_labels(sheet)
    group_of = lambda r: ev.find_group(cfg, str(r.get("procedure_code")))[0] or "(not in the policy library)"   # noqa: E731
    by_group = {}
    for r in rows:
        by_group.setdefault(group_of(r), []).append(r)
    mine, groups = {"nancy": [], "yashasvi": []}, {"nancy": [], "yashasvi": []}
    for g, part in sorted(by_group.items(), key=lambda kv: (-len(kv[1]), kv[0])):          # biggest groups first, to the smaller pile
        who = "nancy" if len(mine["nancy"]) <= len(mine["yashasvi"]) else "yashasvi"
        mine[who] += part
        groups[who].append(g)
    paths = {}
    for who, part in mine.items():
        paths[who] = Path(out_dir) / f"labeling_sheet_{who}.csv"
        with open(paths[who], "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(part)
    return paths, {k: len(v) for k, v in mine.items()}, groups


def merge_sheets(files, out):
    """Put the labeled files back together. Refuses different columns or a claim that appears twice."""
    merged, cols, seen = [], None, set()
    for fpath in files:
        rows, c = load_labels(fpath)
        if cols is None:
            cols = c
        elif c != cols:
            raise ValueError(f"{fpath} has different columns from the first file")
        for r in rows:
            if r["claim_id"] in seen:
                raise ValueError(f"claim {r['claim_id']} appears in more than one file")
            seen.add(r["claim_id"])
            merged.append(r)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(merged)
    empty = [r["claim_id"] for r in merged if not (r.get("expected_decision") and r.get("expected_routing") and r.get("labeled_by") and r.get("reviewed_by"))]
    return len(merged), empty


POLICY_FILES = {"lumbar_mri": ["medicare_lcd_lumbar_mri_SYNTHETIC.txt (Medicare)", "commercial_payer_lumbar_mri_SYNTHETIC.txt (commercial)"],
                "cervical_mri": ["commercial_cervical_mri_SYNTHETIC.txt"], "knee_mri": ["commercial_knee_mri_SYNTHETIC.txt"],
                "brain_mri": ["commercial_brain_mri_SYNTHETIC.txt"], "lumbar_esi": ["commercial_lumbar_esi_SYNTHETIC.txt"],
                "total_knee_arthroplasty": ["commercial_total_knee_arthroplasty_SYNTHETIC.txt"],
                "sleep_testing": ["commercial_sleep_apnea_SYNTHETIC.txt"], "cpap": ["commercial_sleep_apnea_SYNTHETIC.txt"]}


def make_guide(cfg=None):
    """A plain-language guide for whoever writes the labels: allowed values, how to decide, and the rule ids to name."""
    cfg = cfg or ev.load_rules()
    L = ["# How to label the claims", "",
         "You are writing the **expected answer for each claim, from the policy text**. You are NOT checking what the agent says.",
         "Please do not run the app or the agent on these claims before you finish. A second person will review every label, and a label",
         "is never changed after the agent has run.", "",
         "## What to fill in (the empty columns of the sheet)", "",
         "| Column | What to write |", "|---|---|",
         "| `expected_decision` | `MEETS_CRITERIA`, `NEEDS_DOCS`, `DOES_NOT_MEET_CRITERIA` or `NOT_ASSESSED` |",
         "| `expected_routing` | `READY_TO_SUBMIT`, `REQUEST_DOCUMENTATION` or `HUMAN_REVIEW` |",
         "| `expected_failed_rules` | the ids (below) of every rule the claim does NOT meet, separated by `;`. Leave empty if none. |",
         "| `expected_needs_judgment` | `yes` only if a doctor's judgment decides it (knee MRI with mechanical symptoms and moderate or severe arthritis). Otherwise empty. |",
         "| `rationale` | one sentence, **naming the policy section** you used (for example: \"Medical Necessity Criteria, item 2: only 3 weeks\") |",
         "| `labeled_by` | your name |", "| `reviewed_by` | leave empty; the reviewer fills it in |", "",
         "## How to decide", "",
         "0. **If you have already seen the agent's answer for a claim** (in a letter run, a check or the app), write `SAW AGENT OUTPUT:` at the start of the rationale. Those rows are reported separately and do not count as independent.",
         "1. **Is there a policy for this claim?** Policies exist for the payers and procedures listed below. Medicare has a policy only for lumbar MRI, and only for",
         "   patients in states of Medicare region JK (CT, ME, MA, NH, RI, VT, NY). A procedure with no policy (an office visit) or a payer or region with no policy",
         "   is `NOT_ASSESSED`, routing `HUMAN_REVIEW`, no failed rules.",
         "2. **Read the criteria in the policy** and compare them with the claim's facts in the sheet (`conservative_treatment_weeks`, `red_flag_present`, `clinical_fields`, age).",
         "3. **Every criterion is met:** `MEETS_CRITERIA`, `READY_TO_SUBMIT`.",
         "4. **A needed fact is empty (not written down):** that criterion is neither met nor failed; the claim is `NEEDS_DOCS`, `REQUEST_DOCUMENTATION`.",
         "   **Do not** put a rule that is only missing facts into `expected_failed_rules`. That column is only for rules the claim clearly does NOT meet.",
         "5. **A criterion is clearly not met** (and no exception in the policy applies, for example a red flag): `DOES_NOT_MEET_CRITERIA`, `HUMAN_REVIEW`, and name the rule id.",
         "6. **Under 18:** this is our team's own rule, not the policy's. Write `expected_failed_rules` = `age_18`, `NEEDS_DOCS`, `HUMAN_REVIEW` (if everything else is met).",
         "7. **Judgment case** (knee MRI, mechanical symptoms and moderate or severe arthritis, no red flag, nothing else failing): `NOT_ASSESSED`, `HUMAN_REVIEW`, `yes`.",
         "8. **Ignore** emergency or urgent exceptions and provisions our data cannot check (they are listed as 'not checked').", "",
         "## The rules, by procedure group", "",
         "The policy file is in `data/raw/policies/`. A rule id is only a name for one criterion; decide pass or fail from the policy text and the facts.", ""]
    for gname, g in cfg["procedures"].items():
        L += [f"### {gname.replace('_', ' ')}  (codes {', '.join(g['procedure_codes'])})", "",
              "Policy file: " + "; ".join(POLICY_FILES.get(gname, ["(see data/raw/policies/)"])), "",
              "| Rule id | Criterion | Applies to |", "|---|---|---|"]
        for r in g["rules"]:
            off = r.get("active") is False
            note = " *(the policy has this criterion, but the agent does not check it yet; name this id if the claim fails it)*" if off else ""
            L.append(f"| `{r['id']}` | {r.get('description') or r['rule']}{note} | {', '.join(r.get('applies_to', ['all payers'])) if isinstance(r.get('applies_to'), list) else 'all payers'} |")
        L.append("")
    L += ["## When you are done", "", "Send the file back unchanged except for the label columns. Do not reorder or delete rows."]
    return "\n".join(L) + "\n"


# ================================================================== 2. scoring against labels
def load_labels(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = [{k: (v or "").strip() for k, v in r.items() if k} for r in reader]
        return rows, list(reader.fieldnames or [])


def parse_list(cell):
    return sorted({x for x in re.split(r"[;,\s]+", (cell or "").strip()) if x})


def truthy(cell):
    return str(cell or "").strip().lower() in ("yes", "y", "true", "1")


def label_problems(rows, columns, db_index):
    """Problems with the labeled file itself. Returns a list of (level, message); level is ERROR or WARN."""
    out = [("ERROR", f"missing column: {c}") for c in REQUIRED_COLUMNS if c not in columns]
    seen = set()
    for i, r in enumerate(rows, 2):                                    # row 1 is the header
        cid = r.get("claim_id", "")
        where = f"row {i} ({cid or 'no claim id'})"
        if not cid:
            out.append(("ERROR", f"{where}: no claim_id"))
            continue
        if cid in seen:
            out.append(("ERROR", f"{where}: claim listed twice"))
        seen.add(cid)
        if cid not in db_index:
            out.append(("ERROR", f"{where}: claim not found in the database"))
        else:
            for col, key in (("procedure_code", "procedure_code"), ("payer", "payer")):
                if r.get(col) and str(r[col]) != str(db_index[cid][key]):
                    out.append(("WARN", f"{where}: {col} in the sheet is {r[col]} but the database says {db_index[cid][key]}"))
        d, rt = r.get("expected_decision", ""), r.get("expected_routing", "")
        if d not in DECISIONS:
            out.append(("ERROR", f"{where}: expected_decision {d!r} is not one of {sorted(DECISIONS)}"))
        if rt not in ROUTINGS:
            out.append(("ERROR", f"{where}: expected_routing {rt!r} is not one of {sorted(ROUTINGS)}"))
        if d in ALLOWED_ROUTING and rt in ROUTINGS and rt not in ALLOWED_ROUTING[d]:
            out.append(("WARN", f"{where}: {d} with routing {rt} contradicts the routing table (expected one of {sorted(ALLOWED_ROUTING[d])})"))
        lab, rev = r.get("labeled_by", ""), r.get("reviewed_by", "")
        if not lab or not rev:
            out.append(("WARN", f"{where}: labeled_by and reviewed_by must both be filled in (a second person reviews every label)"))
        elif lab.lower() == rev.lower():
            out.append(("WARN", f"{where}: labeled and reviewed by the same person ({lab}); a second reviewer is required"))
    return out


def score(rows, columns, con, cfg=None):
    """Run the agent (no letters) on every labeled claim and compare. Returns a summary dict."""
    cfg = cfg or ev.load_rules()
    check_judgment = "expected_needs_judgment" in columns
    results = []
    for r in rows:
        cid = r["claim_id"]
        st = ag.run_agent(cid, con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
        if st.get("error"):
            results.append({"claim_id": cid, "found": False})
            continue
        actual = {"decision": st["decision"], "routing": st["routing"],
                  "failed": sorted(x["rule_id"] for x in st["rules"] if x["result"] == "FAIL"),
                  "judgment": bool(st.get("review_flags"))}
        expected = {"decision": r["expected_decision"], "routing": r["expected_routing"],
                    "failed": parse_list(r["expected_failed_rules"]),
                    "judgment": truthy(r.get("expected_needs_judgment")) if check_judgment else None}
        checks = {"decision": actual["decision"] == expected["decision"], "routing": actual["routing"] == expected["routing"],
                  "failed_rules": actual["failed"] == expected["failed"]}
        if check_judgment:
            checks["judgment"] = actual["judgment"] == expected["judgment"]
        results.append({"claim_id": cid, "found": True, "group": st.get("rule_group") or "(not in library)",
                        "procedure_code": st["procedure_code"], "expected": expected, "actual": actual, "checks": checks,
                        "exact": all(checks.values()), "reason": st["decision_reason"]})
    scored = [x for x in results if x["found"]]
    n = len(scored)
    summary = {"n_labeled": len(rows), "n_scored": n, "n_not_found": len(results) - n, "check_judgment": check_judgment,
               "accuracy": {}, "by_group": {}, "confusion": {}, "mismatches": [x for x in scored if not x["exact"]]}
    for name in ("decision", "routing", "failed_rules", "judgment"):
        vals = [x["checks"][name] for x in scored if name in x["checks"]]
        if vals:
            summary["accuracy"][name] = (sum(vals), len(vals))
    summary["accuracy"]["exact"] = (sum(x["exact"] for x in scored), n)
    saw = {r["claim_id"] for r in rows if str(r.get("rationale", "")).strip().upper().startswith("SAW AGENT OUTPUT")}
    blind = [x for x in scored if x["claim_id"] not in saw]
    summary["blind"] = {"n": len(blind), "saw": len(scored) - len(blind), "exact": sum(x["exact"] for x in blind),
                        "decision": sum(x["checks"]["decision"] for x in blind)}
    for x in scored:
        g = summary["by_group"].setdefault(x["group"], [0, 0])
        g[0] += x["exact"]
        g[1] += 1
        row = summary["confusion"].setdefault(x["expected"]["decision"], {})
        row[x["actual"]["decision"]] = row.get(x["actual"]["decision"], 0) + 1
    return summary


def pct(a, b):
    return f"{a}/{b} ({a / b:.0%})" if b else "n/a"


def format_score(summary, problems, label_file):
    L = ["=" * 64, f"LABELED SET EVALUATION   {label_file}   {datetime.now():%Y-%m-%d %H:%M}", "=" * 64,
         f"Claims labeled: {summary['n_labeled']}   scored: {summary['n_scored']}   not found: {summary['n_not_found']}", ""]
    names = {"decision": "Decision correct", "routing": "Routing correct", "failed_rules": "Failed rules correct",
             "judgment": "Needs-judgment correct", "exact": "ALL checks correct"}
    for k, (a, b) in summary["accuracy"].items():
        L.append(f"  {names[k]:24} {pct(a, b)}")
    b = summary.get("blind")
    if b and b["saw"]:
        L += ["", f"  {b['saw']} rows were labeled AFTER the labeler saw the agent's output (rationale starts 'SAW AGENT OUTPUT') and are not independent.",
              f"  Rows labeled WITHOUT seeing it: {b['n']}.  Decision correct {pct(b['decision'], b['n'])}, all checks correct {pct(b['exact'], b['n'])}"]
    L += ["", "By procedure group (all checks correct):"]
    L += [f"  {g:28} {pct(a, b)}" for g, (a, b) in sorted(summary["by_group"].items())]
    L += ["", "Decision confusion (rows = expected, columns = actual):"]
    cols = sorted({a for row in summary["confusion"].values() for a in row} | set(summary["confusion"]))
    L.append("  " + " " * 24 + "".join(f"{c[:14]:>16}" for c in cols))
    for e in sorted(summary["confusion"]):
        L.append(f"  {e:24}" + "".join(f"{summary['confusion'][e].get(c, 0):>16}" for c in cols))
    if summary["mismatches"]:
        L += ["", f"Disagreements ({len(summary['mismatches'])}). Do NOT change a label to match the agent: decide who is right from the policy text.", ""]
        for x in summary["mismatches"]:
            bad = [k for k, v in x["checks"].items() if not v]
            L.append(f"  {x['claim_id']} ({x['procedure_code']}, {x['group']}): differs on {', '.join(bad)}")
            L.append(f"      expected: {x['expected']['decision']} / {x['expected']['routing']} / failed {x['expected']['failed'] or 'none'}"
                     + (f" / judgment {x['expected']['judgment']}" if x['expected']['judgment'] is not None else ""))
            L.append(f"      agent:    {x['actual']['decision']} / {x['actual']['routing']} / failed {x['actual']['failed'] or 'none'}"
                     + (f" / judgment {x['actual']['judgment']}" if x['expected']['judgment'] is not None else ""))
            L.append(f"      agent's reason: {x['reason'][:200]}")
    if problems:
        L += ["", "Problems with the labeled file:"] + [f"  [{lvl}] {msg}" for lvl, msg in problems]
    return "\n".join(L)


def check_lock(path, rows_text_hash, create):
    """The Day 1 rule: never change a label after seeing the agent's output. Returns a message or None."""
    lock = Path(path).with_suffix(".lock")
    if lock.exists():
        data = json.loads(lock.read_text(encoding="utf-8"))
        if data["sha256"] != rows_text_hash:
            return (f"WARNING: the labels CHANGED since they were locked on {data['locked_at']}. "
                    f"Labels must never change after the agent's output has been seen.")
        return f"Labels unchanged since they were locked on {data['locked_at']}."
    if create:
        lock.write_text(json.dumps({"sha256": rows_text_hash, "locked_at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
        return f"Labels locked now ({lock.name}): a later change will be flagged."
    return None


# ================================================================== 3. latency
def percentile(values, q):
    s = sorted(values)
    if not s:
        return 0.0
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def latency(con, claim_ids, with_letter=True, use_mcp=None, use_langgraph=None):
    """Time every step of the agent graph over many claims. No LLM: letters are the free template."""
    if claim_ids:
        ag.run_agent(claim_ids[0], con=con, with_letter=with_letter, use_mcp=use_mcp, use_langgraph=use_langgraph)   # warm-up
    per_node, totals, engine = {}, [], None
    for cid in claim_ids:
        st = ag.run_agent(cid, con=con, with_letter=with_letter, use_mcp=use_mcp, use_langgraph=use_langgraph)
        engine = st["engine"]
        totals.append(st["total_ms"])
        for t in st["trace"]:
            per_node.setdefault(t["node"], []).append(t["ms"])
    stat = lambda v: {"n": len(v), "median": statistics.median(v), "mean": statistics.fmean(v),   # noqa: E731
                      "p95": percentile(v, 0.95), "max": max(v)}
    return {"engine": engine, "claims": len(claim_ids), "with_letter": with_letter,
            "mcp": bool(use_mcp), "nodes": {n: stat(v) for n, v in per_node.items()}, "total": stat(totals) if totals else {}}


NODE_ORDER = ["ingest", "retrieve_policy", "evaluate_rules", "decide", "draft_letter", "check_letter", "route"]


def format_latency(r):
    L = ["=" * 64, f"LATENCY   {datetime.now():%Y-%m-%d %H:%M}   engine: {r['engine']}   claims: {r['claims']}   "
         f"tools: {'MCP (a server process is started per call, so this includes process start)' if r['mcp'] else 'direct calls'}", "=" * 64,
         "Letters are the free template (no LLM). A step only appears if some claims reach it.", "",
         f"{'step':18}{'claims':>8}{'median ms':>12}{'mean ms':>10}{'p95 ms':>10}{'max ms':>10}"]
    for n in NODE_ORDER:
        if n in r["nodes"]:
            s = r["nodes"][n]
            L.append(f"{n:18}{s['n']:>8}{s['median']:>12.2f}{s['mean']:>10.2f}{s['p95']:>10.2f}{s['max']:>10.2f}")
    t = r["total"]
    if t:
        L += ["-" * 58, f"{'whole assessment':18}{t['n']:>8}{t['median']:>12.2f}{t['mean']:>10.2f}{t['p95']:>10.2f}{t['max']:>10.2f}"]
    L += ["", "An LLM-written letter adds the model's response time. For the time of real Groq letters, see Yashasvi's results in analysis/letter_eval.txt and analysis/letter_eval_groq.txt."]
    return "\n".join(L)


# ================================================================== command line
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s1 = sub.add_parser("sheet", help="make the labeling sheet (claim facts, empty label columns)")
    s1.add_argument("--per-group", type=int, default=5)
    s1.add_argument("--seed", type=int, default=7)
    s1.add_argument("--out", default=str(REPO_ROOT / "analysis" / "labeling_sheet.csv"))
    s1.add_argument("--max", type=int, default=0, help="at most this many claims (edge cases are always kept)")
    s1.add_argument("--exclude-designed", action="store_true", help="leave out the designed test claims (analysis/designed_cases.csv)")
    s1.add_argument("--exclude", default="", help="claims whose agent output was already seen, e.g. 'C10001,C10003-C10065'")
    s1.add_argument("--exclude-file", default="", help="a text file with ids and ranges, one or more per line")
    sp = sub.add_parser("split", help="split the labeling sheet into one file for Nancy and one for Yashasvi")
    sp.add_argument("--sheet", default=str(REPO_ROOT / "analysis" / "labeling_sheet.csv"))
    mg = sub.add_parser("merge", help="put the labeled files back together into analysis/labeled_test_set.csv")
    mg.add_argument("files", nargs="+")
    mg.add_argument("--out", default=str(REPO_ROOT / "analysis" / "labeled_test_set.csv"))
    s0 = sub.add_parser("guide", help="write analysis/labeling_guide.md for the person who labels")
    s0.add_argument("--out", default=str(REPO_ROOT / "analysis" / "labeling_guide.md"))
    s2 = sub.add_parser("score", help="score the agent against the labeled file")
    s2.add_argument("file")
    s2.add_argument("--save", action="store_true", help="write analysis/evaluation_report.txt")
    s2.add_argument("--lock", action="store_true", help="fingerprint the labels so a later change is flagged")
    s3 = sub.add_parser("latency", help="time every step of the agent graph")
    s3.add_argument("--limit", type=int, default=0, help="only the first N claims in the policy library (default: all)")
    s3.add_argument("--mcp", action="store_true")
    s3.add_argument("--no-letter", action="store_true")
    s3.add_argument("--save", action="store_true", help="write analysis/latency_report.txt")
    args = ap.parse_args(argv)

    if args.cmd == "split":
        paths, counts, groups = split_sheet(args.sheet, Path(args.sheet).parent)
        for who, pth in paths.items():
            print(f"{who.capitalize():10} {counts[who]:3} claims -> {pth}")
            print(f"{'':10}     groups: {', '.join(groups[who]) or '-'}")
        print("Send each person their file and analysis/labeling_guide.md. Nancy and Yashasvi then review each other's file.")
        return 0
    if args.cmd == "merge":
        try:
            n, empty = merge_sheets(args.files, args.out)
        except ValueError as e:
            print("NOT MERGED:", e)
            return 1
        print(f"Merged {n} claims into {args.out}")
        if empty:
            print(f"  {len(empty)} claims still miss a decision, a routing, labeled_by or reviewed_by: {', '.join(empty[:10])}")
        return 0
    if args.cmd == "guide":
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(make_guide(), encoding="utf-8")
        print(f"Wrote {args.out}")
        return 0
    con, kind = open_db()
    print(f"(database: {kind})")
    if args.cmd == "sheet":
        skip = parse_exclusions(args.exclude)
        if args.exclude_file:
            skip |= parse_exclusions(Path(args.exclude_file).read_text(encoding="utf-8"))
        if args.exclude_designed:
            d = designed_ids()
            if not d:
                print("WARNING: --exclude-designed was given but analysis/designed_cases.csv was not found, so nothing was excluded for that reason.")
            skip |= d
        rows, notes = build_sheet(con, args.per_group, args.seed, max_claims=args.max, exclude=skip)
        write_sheet(rows, args.out)
        print(f"Wrote {len(rows)} claims to {args.out}")
        for n in notes:
            print("  note:", n)
        print("\nHOW TO LABEL: fill the empty columns from the POLICY TEXT in data/raw/policies/ (the columns 'policy_found' and "
              "'sections_to_read' say where to look). Do not run the agent first. A second person reviews every label, and a label "
              "is never changed after the agent's output has been seen.")
        return 0
    if args.cmd == "score":
        rows, columns = load_labels(args.file)
        index = {c["claim_id"]: c for c in all_claims(con)}
        problems = label_problems(rows, columns, index)
        if any(lvl == "ERROR" and msg.startswith("missing column") for lvl, msg in problems):
            print("\n".join(f"[{lvl}] {msg}" for lvl, msg in problems))
            return 1
        runnable = [r for r in rows if r.get("claim_id") in index]
        summary = score(runnable, columns, con)
        summary["n_labeled"], summary["n_not_found"] = len(rows), len(rows) - len(runnable)
        text = format_score(summary, problems, Path(args.file).name)
        digest = hashlib.sha256(Path(args.file).read_bytes()).hexdigest()
        lock_msg = check_lock(args.file, digest, args.lock)
        print(text + (f"\n\n{lock_msg}" if lock_msg else ""))
        if args.save:
            out = REPO_ROOT / "analysis" / "evaluation_report.txt"
            out.write_text(text + (f"\n\n{lock_msg}" if lock_msg else "") + "\n", encoding="utf-8")
            print(f"\nSaved {out}")
        return 0
    if args.cmd == "latency":
        cfg = ev.load_rules()
        ids = [c["claim_id"] for c in all_claims(con) if ev.find_group(cfg, c["procedure_code"])[0]]
        if args.limit:
            ids = ids[:args.limit]
        rep = latency(con, ids, with_letter=not args.no_letter, use_mcp=True if args.mcp else None)
        text = format_latency(rep)
        print(text)
        if args.save:
            out = REPO_ROOT / "analysis" / "latency_report.txt"
            out.write_text(text + "\n", encoding="utf-8")
            print(f"\nSaved {out}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
