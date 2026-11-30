#!/usr/bin/env python3
"""
check_new_data.py -- a read-only look at the data after Nancy's push (owner: Rekha).

    python3 check_new_data.py

It prints the table sizes, whether the original 313 claims are unchanged, anything the rules cannot read
(for example a procedure code that is not in any rule group), and what the agent says for each procedure
group. It never writes to the database and never calls an LLM. Stop the Streamlit app first.
"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src" / "agent"))
sys.path.insert(0, str(ROOT / "src" / "rag"))
import evaluate_claim as ev  # noqa: E402
import eval_tools as et  # noqa: E402
import agent_graph as ag  # noqa: E402

ORIGINAL_CODES = {"72148": 73, "72149": 65, "72158": 61, "99213": 59, "99214": 55}     # the first 313 claims, verified earlier

con, kind = et.open_db()
cfg = ev.load_rules()
print(f"(database: {kind})\n")


def count(sql):
    try:
        return con.execute(sql).fetchone()[0]
    except Exception:  # noqa: BLE001
        return None


def columns(table):
    try:
        cur = con.execute(f"SELECT * FROM {table} LIMIT 0")
        return [str(d[0]) for d in cur.description]
    except Exception:  # noqa: BLE001
        return None


# ---- `python3 check_new_data.py --designed` compares the claims Nancy DESIGNED to pass or to fail one rule with what the agent says
if "--designed" in sys.argv:
    # Nancy's design for the claims added after C10529: half of each group meets the criteria, the other half fails exactly ONE rule.
    EXPECT = [("total knee (27447)", ["27447"], 22, 11), ("back injection (62323, 64483)", ["62323", "64483"], 36, 18), ("CPAP (E0601)", ["E0601"], 16, 8)]
    added = [c for c in et.all_claims(con) if c["claim_id"] > "C10529"]
    print(f"Claims added after C10529: {len(added)}   (the design adds 74: 22 total knee, 36 back injection, 16 CPAP)\n")
    all_ok = True
    for label, codes, n_total, n_pass in EXPECT:
        members = [c for c in added if c["procedure_code"] in codes]
        kinds, single, several, medicare = Counter(), Counter(), Counter(), 0
        example = {}
        for c in members:
            st = ag.run_agent(c["claim_id"], con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
            bad = [f"{r['rule_id']} {r['result']}" for r in st["rules"] if r["result"] in ("FAIL", "MISSING")]
            medicare += c["payer"] == "Medicare"
            if st["decision"] == ev.MEETS:
                kinds["meet the criteria"] += 1
            elif st["decision"] == ev.NOT_ASSESSED:
                kinds["not assessed"] += 1
            elif len(bad) == 1:
                kinds["fail exactly one rule"] += 1
                single[bad[0]] += 1
                example.setdefault(bad[0], []).append(c["claim_id"])
            else:
                kinds["fail several rules or miss documents"] += 1
                several[", ".join(bad)] += 1
                example.setdefault(", ".join(bad), []).append(c["claim_id"])
        ok = (len(members) == n_total and kinds["meet the criteria"] == n_pass and kinds["fail exactly one rule"] == n_total - n_pass)
        all_ok &= ok
        print(f"{label}: {len(members)} claims (designed: {n_total}).  Designed: {n_pass} meet, {n_total - n_pass} fail exactly one rule.  -> {'OK' if ok else 'DOES NOT MATCH THE DESIGN'}")
        print("   actual: " + (", ".join(f"{n} {k}" for k, n in kinds.items()) or "no claims"))
        if single:
            print("   the one rule that fails: " + ", ".join(f"{k} x{n} (e.g. {', '.join(example[k][:3])})" for k, n in sorted(single.items())))
        for k, n in several.most_common(4):
            print(f"   {n} claims fail or miss several rules at once: {k} (e.g. {', '.join(example[k][:3])})")
        if members:                                          # the actual values, so the data can be compared with the design
            gname = ev.find_group(cfg, members[0]["procedure_code"])[0]
            skip = {"patient_age", "diagnosis_codes", "red_flag_present", "place_of_service", "conservative_treatment_weeks"}
            fields = sorted({f for r in cfg["procedures"][gname]["rules"]
                             for f in ev.rule_fields(r["rule"]) + (ev.rule_fields(r["when"]) if r.get("when") else []) if f not in skip})
            print("   the actual values in these claims:")
            wk = sorted(float(m["conservative_treatment_weeks"]) for m in members if m["conservative_treatment_weeks"] is not None)
            if wk:
                print(f"      conservative_treatment_weeks: lowest {wk[0]:g}, middle {wk[len(wk) // 2]:g}, highest {wk[-1]:g}")
            for f in fields:
                got = [m["clinical"].get(f) for m in members]
                known = [v for v in got if v is not None]
                kind = cfg["fields"].get(f, {}).get("type")
                if kind == "bool":
                    n_true = sum(1 for v in known if ev._to_bool(v))
                    text = f"{n_true} true, {len(known) - n_true} false"
                elif kind in ("int", "number") and known:
                    nums = sorted(float(v) for v in known)
                    text = f"lowest {nums[0]:g}, middle {nums[len(nums) // 2]:g}, highest {nums[-1]:g}"
                else:
                    text = ", ".join(f"{k} x{n}" for k, n in Counter(str(v) for v in known).items()) or "-"
                blanks = len(got) - len(known)
                print(f"      {f}: {text}" + (f", {blanks} blank" if blanks else ""))
        if medicare:
            print(f"   {medicare} of these claims are on Medicare patients, so they are always 'not assessed' (the policies are commercial only)")
        print()
    spec = ROOT / "analysis" / "designed_cases.csv"           # written by scripts/apply_designed_cases.py: what each claim must do
    if spec.exists():
        import csv as _csv
        rows = list(_csv.DictReader(open(spec, encoding="utf-8")))
        wrong = []
        for r in rows:
            if r["claim_id"] not in {c["claim_id"] for c in added}:
                wrong.append(f"{r['claim_id']}: not in this database")
                continue
            st = ag.run_agent(r["claim_id"], con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
            bad = [x["rule_id"] for x in st["rules"] if x["result"] in ("FAIL", "MISSING")]
            want = r["expected"]
            ok = st["decision"] == ev.MEETS if want == "MEETS_CRITERIA" else bad == [want.replace("fails only ", "")]
            if not ok:
                wrong.append(f"{r['claim_id']}: expected {want}, got {st['decision']} {bad or ''}   ({r['what_it_tests']})")
        print(f"Per-claim check against analysis/designed_cases.csv: {len(rows) - len(wrong)} of {len(rows)} claims do exactly what they were designed to do")
        for w in wrong[:12]:
            print("   ", w)
        all_ok &= not wrong
        print()
    print("RESULT:", "the designed claims behave as designed." if all_ok else "the data does not match Nancy's design yet. The lines above say where.")
    sys.exit(0)

# ---- `python3 check_new_data.py --dump` prints, for every claim added after C10529, the values the rules read and what the agent says
if "--dump" in sys.argv:
    ABBR = {"xray_oa_severity": "sev", "functional_limitation": "func", "active_infection": "inf", "bmi": "bmi", "weight_counseling_done": "couns",
            "radiculopathy": "rad", "imaging_guidance": "img", "active_rehab": "rehab", "esi_sessions_12mo": "sess", "prior_esi_relief_pct": "rel%",
            "prior_esi_relief_months": "relmo", "ahi": "ahi", "daytime_sleepiness": "sleepy", "cv_comorbidity": "cv", "cpap_days": "days", "cpap_adherent": "adh"}
    GROUPS = [("TOTAL KNEE", ["27447"], ["sev", "func", "inf", "bmi", "couns"]),
              ("BACK INJECTION", ["62323", "64483"], ["rad", "func", "img", "rehab", "sess", "rel%", "relmo"]),
              ("CPAP", ["E0601"], ["ahi", "sleepy", "cv", "days", "adh"])]
    inv = {v: k for k, v in ABBR.items()}

    def show(v):
        if v is None or (isinstance(v, float) and v != v):
            return "-"
        if isinstance(v, bool) or type(v).__name__ == "bool_":
            return "T" if v else "F"
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(int(v)) if float(v).is_integer() else f"{v:.1f}"
        return str(v)[:8]
    bool_fields = {"func", "inf", "couns", "rad", "img", "rehab", "sleepy", "cv", "adh"}
    added = [c for c in et.all_claims(con) if c["claim_id"] > "C10529"]
    for label, codes, cols in GROUPS:
        members = [c for c in added if c["procedure_code"] in codes]
        print(f"\n== {label}: {len(members)} claims    (T = true, F = false, - = empty; weeks come from the claims table)")
        print(f"{'claim':8}{'payer':6}{'weeks':>6}  " + " ".join(f"{k:>7}" for k in cols) + "   result")
        for c in members:
            st = ag.run_agent(c["claim_id"], con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
            vals = []
            for k in cols:
                v = c["clinical"].get(inv[k])
                vals.append(show(ev._to_bool(v) if (k in bool_fields and v is not None) else v))
            bad = ", ".join(f"{r['rule_id']} {r['result']}" for r in st["rules"] if r["result"] in ("FAIL", "MISSING"))
            res = "MEETS" if st["decision"] == ev.MEETS else (st["decision"].split("_")[0] + ("  " + bad if bad else ""))
            print(f"{c['claim_id']:8}{c['payer'][:4]:6}{show(c['conservative_treatment_weeks']):>6}  " + " ".join(f"{v:>7}" for v in vals) + "   " + res)
    sys.exit(0)

# ---- `python3 check_new_data.py --claims C10720-C10741 C10704` shows what the agent says for those claims, rule by rule
if "--claims" in sys.argv:
    wanted = []
    for arg in sys.argv[sys.argv.index("--claims") + 1:]:
        if "-" in arg and arg.upper().startswith("C"):
            lo, hi = arg.upper().split("-", 1)
            wanted += [f"C{n}" for n in range(int(lo[1:]), int(hi.lstrip("Cc")) + 1)]
        else:
            wanted.append(arg.upper())
    outcome, failing = Counter(), Counter()
    known = {c["claim_id"] for c in et.all_claims(con)}
    for cid in wanted:
        if cid not in known:
            print(f"{cid}: NOT FOUND in this database")
            continue
        st = ag.run_agent(cid, con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
        outcome[(st["decision"], st["routing"])] += 1
        rules = "  ".join(f"{r['rule_id']} {r['result']}" for r in st["rules"])
        print(f"{cid}  code {st['procedure_code']}  {st['payer']:16}  {st['decision']} / {st['routing']}")
        print(f"        {rules if rules else '(no rules ran)'}")
        for r in st["rules"]:
            if r["result"] in ("FAIL", "MISSING"):
                failing[f"{r['rule_id']} {r['result']}"] += 1
                print(f"        {r['rule_id']} {r['result']}: " + str(r.get("why") or f"saw {r.get('observed')}"))
        if st.get("review_flags"):
            print("        needs a person's judgment:", st["review_flags"][0]["text"])
    print("\nSummary:", {f"{d} / {r}": n for (d, r), n in sorted(outcome.items())})
    print("Rules that failed or were missing:", dict(failing) if failing else "none")
    sys.exit(0)

print("== Tables")
for t in ("patients", "claims", "procedures", "policies", "claim_clinical"):
    n = count(f"SELECT COUNT(*) FROM {t}")
    print(f"  {t:15} " + (f"{n} rows" if n is not None else "MISSING"))
print("  claims columns:        ", columns("claims"))
cc = columns("claim_clinical")
print("  claim_clinical columns:", cc if cc else "(table missing)")
if kind == "duckdb":
    print("  type of claims.procedure_code:", count("SELECT typeof(procedure_code) FROM claims LIMIT 1"))
if kind == "duckdb":                                   # is the database file older than the CSVs it is built from?
    for table, name in (("claims", "claims_sample.csv"), ("claim_clinical", "claim_clinical_sample.csv"), ("patients", "patients_sample.csv")):
        f = ROOT / "data" / name
        n_db = count(f"SELECT COUNT(*) FROM {table}")
        if f.exists() and n_db is not None:
            n_csv = sum(1 for _ in open(f, encoding="utf-8-sig")) - 1
            if n_csv != n_db:
                print(f"  !! the DATABASE has {n_db} rows in {table} but data/{name} has {n_csv}: the database file is out of date."
                      f" (Run this checker with PA_USE_CSV=1 to see the CSV data instead.)")

claims = et.all_claims(con)
by_id = {c["claim_id"]: c for c in claims}
print(f"\n== Claims by procedure code ({len(claims)} claims)")
codes = Counter(c["procedure_code"] for c in claims)
for code, n in sorted(codes.items()):
    g = ev.find_group(cfg, code)[0]
    print(f"  {code:8} {n:4} claims   rule group: {g or '(none: the agent will say not assessed)'}")

print("\n== The original 313 claims (C10000 to C10312)")
orig = [c for c in claims if c["claim_id"].startswith("C1") and "C10000" <= c["claim_id"] <= "C10312"]
oc = Counter(c["procedure_code"] for c in orig)
print(f"  found {len(orig)} of 313; code counts match the original: {dict(oc) == ORIGINAL_CODES}")
if dict(oc) != ORIGINAL_CODES:
    print(f"  now: {dict(oc)}\n  was: {ORIGINAL_CODES}")
j = by_id.get("C10001")
print("  John C10001:", {k: j[k] for k in ("patient_id", "procedure_code", "diagnosis_code", "conservative_treatment_weeks", "red_flag_present", "payer", "state")} if j else "MISSING")

print("\n== Things the rules cannot read, or that look wrong")
problems = 0
ids = [c["claim_id"] for c in claims]
dups = [i for i, n in Counter(ids).items() if n > 1]
no_group = {c["procedure_code"] for c in claims if not ev.find_group(cfg, c["procedure_code"])[0]} - {"99213", "99214"}
if dups:
    problems += 1
    print(f"  duplicate claim ids: {dups[:10]}")
if no_group:
    problems += 1
    print(f"  procedure codes in no rule group (these will be 'not assessed'): {sorted(no_group)}")
    print("    the rules use codes such as 72141, 73721, 27447, 62323, 64483, 95806, G0399, 95810, 95811, E0601")
clinical_ids = {c["claim_id"] for c in claims if c["clinical"]}
new_group_claims = [c for c in claims if (ev.find_group(cfg, c["procedure_code"])[0] or "lumbar_mri") != "lumbar_mri"]
missing_clin = [c["claim_id"] for c in new_group_claims if c["claim_id"] not in clinical_ids]
if cc is None and new_group_claims:
    problems += 1
    print(f"  there are {len(new_group_claims)} claims for the newer groups but NO claim_clinical table")
elif missing_clin:
    problems += 1
    print(f"  {len(missing_clin)} claims for the newer groups have no claim_clinical row, e.g. {missing_clin[:5]}")
pos_n = sum(1 for c in claims if c["place_of_service"])
print(f"  place_of_service filled on {pos_n} of {len(claims)} claims" + ("" if pos_n else "  (column missing or empty)"))
print(f"  patients under 18 with a claim: {sum(1 for c in claims if c['patient_age'] is not None and c['patient_age'] < 18)}")
print(f"  claims with a red flag: {sum(1 for c in claims if c['red_flag_present'])}")
if not problems:
    print("  nothing wrong found")

wanted_codes = {code: g for g, d in cfg["procedures"].items() for code in d["procedure_codes"]}
absent = sorted(code for code in wanted_codes if code not in codes)
print(f"  rule codes with NO claims at all: {absent if absent else 'none'}"
      + ("   <- check how these codes were stored (E0601 and G0399 are not numbers)" if absent else ""))
no_pos = Counter(c["procedure_code"] for c in claims if not c["place_of_service"])
if no_pos:
    print(f"  claims without place_of_service, by code: {dict(sorted(no_pos.items()))}")

print("\n== Clinical fields filled, per group (how many claims have the value the rules need)")
SKIP = {"conservative_treatment_weeks", "red_flag_present", "place_of_service", "patient_age", "diagnosis_codes"}
for g, d in cfg["procedures"].items():
    members = [c for c in claims if ev.find_group(cfg, c["procedure_code"])[0] == g]
    if not members:
        continue
    fields = sorted({f for r in d["rules"] for f in ev.rule_fields(r["rule"]) + (ev.rule_fields(r["when"]) if r.get("when") else []) if f not in SKIP})
    def cell(f):
        vals = [c["clinical"].get(f) for c in members if c["clinical"].get(f) is not None]
        text = f"{f} {len(vals)}/{len(members)}"
        if cfg["fields"].get(f, {}).get("type") == "bool" and len(vals) >= 10:
            text += f" ({sum(1 for v in vals if ev._to_bool(v)) / len(vals):.0%} true)"      # an odd share is worth a look
        return text
    cells = ", ".join(cell(f) for f in fields)
    no_row = sum(1 for c in members if not c["clinical"])
    print(f"  {g}: {cells if cells else '(no clinical fields needed)'}" + (f"   [{no_row} claims have NO clinical row at all]" if no_row else ""))
lum = [c for c in claims if ev.find_group(cfg, c["procedure_code"])[0] == "lumbar_mri" and c["payer"] == "SampleCommercial"]
print(f"  commercial lumbar claims with surgical_candidate filled: {sum(1 for c in lum if c['clinical'].get('surgical_candidate') is not None)}/{len(lum)}"
      "   (the commercial lumbar surgery rule can be switched on when this is complete)")

print("\n== What the agent says, per procedure group (no letters, no LLM)")
tally, why = {}, {}
for c in claims:
    st = ag.run_agent(c["claim_id"], con=con, with_letter=False, use_langgraph=False, rules_cfg=cfg)
    g = ev.find_group(cfg, c["procedure_code"])[0] or "(not in the policy library)"
    row = tally.setdefault(g, Counter())
    row[st["decision"]] += 1
    if st.get("review_flags"):
        row["needs judgment"] += 1
    for r in st["rules"]:
        if r["result"] in ("FAIL", "MISSING"):
            why.setdefault(g, Counter())[f"{r['rule_id']} {r['result']}"] += 1
print(f"  {'group':26}{'claims':>7}{'MEETS':>8}{'NEEDS_DOCS':>12}{'DOES_NOT':>10}{'NOT_ASSESSED':>14}{'judgment':>10}")
for g, row in sorted(tally.items()):
    total = sum(v for k, v in row.items() if k != "needs judgment")
    print(f"  {g:26}{total:>7}{row[ev.MEETS]:>8}{row[ev.NEEDS_DOCS]:>12}{row[ev.DOES_NOT_MEET]:>10}{row[ev.NOT_ASSESSED]:>14}{row['needs judgment']:>10}")
print("\n== Which rules fail or are missing, per group (this shows WHY claims do not pass)")
for g, row in sorted(why.items()):
    print(f"  {g}: " + ", ".join(f"{k} x{n}" for k, n in sorted(row.items(), key=lambda kv: -kv[1])))
print("\nThis is the rules engine on the data as it stands. It is a check that the rules fire as designed,\n"
      "NOT the independent evaluation: that needs labels written from the policy text.")
