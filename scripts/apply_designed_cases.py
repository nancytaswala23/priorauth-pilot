#!/usr/bin/env python3
"""
apply_designed_cases.py -- set the 74 designed test claims to explicit values (owner: Rekha; data owner: Nancy).

    python3 scripts/apply_designed_cases.py --dry-run      # show what would change, write nothing
    python3 scripts/apply_designed_cases.py                # write data/claims_sample.csv and data/claim_clinical_sample.csv
    python3 setup_duckdb.py                                # then rebuild the database
    python3 check_new_data.py --designed                   # then check: every group should say OK

WHAT IT DOES. The claims added after C10529 are 22 total knee, 36 back injection (62323 / 64483) and 16 CPAP (E0601).
For each group, in claim-id order, the first half are PASS claims and the second half are FAIL claims that differ from a
passing claim in exactly ONE field. Every value is set explicitly (nothing random). The values were verified against the
policy text and the rules: every PASS claim meets the criteria and every FAIL claim fails exactly the rule named in
analysis/designed_cases.csv, which this script also writes.

IT TOUCHES ONLY those 74 claims, and only the fields the group's rules read (plus conservative_treatment_weeks). It stops
without changing anything if the counts are not 22 / 36 / 16 or if one of those claims is on a Medicare patient or a minor
(the policies are commercial only, and the age rule would hide the designed effect). Running it twice changes nothing more.

THESE CLAIMS ARE A REGRESSION TEST OF THE RULES, NOT THE INDEPENDENT EVALUATION. The 40-claim labeled set is labeled by a
person from the policy text, never from this file.
"""
import argparse
import csv
import io
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAIMS = ROOT / "data" / "claims_sample.csv"
CLINICAL = ROOT / "data" / "claim_clinical_sample.csv"
PATIENTS = ROOT / "data" / "patients_sample.csv"
OUT = ROOT / "analysis" / "designed_cases.csv"
FIRST_ADDED = "C10529"                       # designed claims are the ones after this id

GROUPS = {"tka": ("total knee", {"27447"}, 22), "esi": ("back injection", {"62323", "64483"}, 36), "cpap": ("CPAP", {"E0601"}, 16)}
FIELDS = {
    "tka": ["xray_oa_severity", "functional_limitation", "active_infection", "bmi", "weight_counseling_done"],
    "esi": ["radiculopathy", "functional_limitation", "imaging_guidance", "active_rehab", "esi_sessions_12mo",
            "prior_esi_relief_pct", "prior_esi_relief_months"],
    "cpap": ["ahi", "daytime_sleepiness", "cv_comorbidity", "cpap_days", "cpap_adherent"],
}


# ----------------------------------------------------------------------------------------------- the specification
def tka_cases():
    """22 claims: 11 pass, then 11 that change exactly one field of a passing claim."""
    out = []
    for i in range(11):
        bmi = 38 if i % 4 == 3 else 30                                    # a few pass through weight counseling instead
        out.append(dict(kind="PASS", note="meets all three rules" + (" (BMI 38 with counseling)" if bmi == 38 else ""),
                        weeks=14 + (i % 5), xray_oa_severity="severe", functional_limitation=True, active_infection=False,
                        bmi=bmi, weight_counseling_done=bmi >= 35))
    changes = [("xray_oa_severity", "moderate", "tka_r1"), ("xray_oa_severity", "mild", "tka_r1"),
               ("weeks", 10, "tka_r2"), ("weeks", 5, "tka_r2"),
               ("functional_limitation", False, "tka_r2"), ("functional_limitation", False, "tka_r2"),
               ("bmi", 38, "tka_r2"), ("bmi", 42, "tka_r2"),
               ("active_infection", True, "tka_r3"), ("active_infection", True, "tka_r3"), ("active_infection", True, "tka_r3")]
    for j, (field, value, rule) in enumerate(changes):
        c = dict(kind=rule, note=f"changes only {field} to {value}", weeks=14 + (j % 5), xray_oa_severity="severe",
                 functional_limitation=True, active_infection=False, bmi=30, weight_counseling_done=False)
        c[field] = value
        out.append(c)
    return out


def esi_cases():
    """36 claims: 9 first-injection passes, 9 repeat passes, then 18 one-field failures (3 of each of 6 kinds)."""
    base = dict(weeks=8, radiculopathy=True, functional_limitation=True, imaging_guidance=True, active_rehab=True,
                esi_sessions_12mo=0, prior_esi_relief_pct=None, prior_esi_relief_months=None)
    out = []
    for i in range(9):
        out.append(dict(base, kind="PASS", note="meets all three rules (first injection)", weeks=8 + (i % 3)))
    for i in range(9):
        out.append(dict(base, kind="PASS", note="meets all three rules (repeat after 50%+ relief for 3+ months)", weeks=8 + (i % 3),
                        esi_sessions_12mo=1 + (i % 3), prior_esi_relief_pct=60 + 10 * (i % 3), prior_esi_relief_months=4 + (i % 3)))
    kinds = [("radiculopathy", False, "esi_r1"), ("weeks", 2, "esi_r2"), ("functional_limitation", False, "esi_r2"),
             ("imaging_guidance", False, "esi_r2"), ("active_rehab", False, "esi_r2"), ("repeat", None, "esi_r3")]
    for j in range(18):
        field, value, rule = kinds[j % 6]
        occ = j // 6
        if field == "repeat":                                              # a repeat injection that the policy does not allow
            c = dict(base, kind=rule, esi_sessions_12mo=2, prior_esi_relief_pct=60, prior_esi_relief_months=4)
            if occ % 2 == 0:
                c.update(prior_esi_relief_pct=30, note="repeat injection after only 30% relief")
            else:
                c.update(esi_sessions_12mo=4, note="repeat injection with 4 sessions already in 12 months")
        else:
            c = dict(base, kind=rule, note=f"changes only {field} to {value}")
            c[field] = value
        out.append(c)
    return out


def cpap_cases():
    """16 claims: 8 passes (4 kinds x 2), then 8 one-field failures."""
    base = dict(weeks=4, ahi=22, daytime_sleepiness=False, cv_comorbidity=False, cpap_days=30, cpap_adherent=None)
    passes = [dict(note="AHI 22 (15 or more)"),
              dict(note="AHI 10 with daytime sleepiness", ahi=10, daytime_sleepiness=True),
              dict(note="AHI 22, day 120, adherent", cpap_days=120, cpap_adherent=True),
              dict(note="AHI 12 with a heart or blood-pressure condition", ahi=12, cv_comorbidity=True)]
    out = [dict(base, kind="PASS", **p) for p in passes * 2]
    fails = [dict(note="AHI 3 even with sleepiness (changes only AHI)", ahi=3, daytime_sleepiness=True, kind="cpap_r1")] * 3 + \
            [dict(note="AHI 10 without sleepiness or a heart condition", ahi=10, kind="cpap_r1")] * 3 + \
            [dict(note="AHI 22, day 120, not adherent", cpap_days=120, cpap_adherent=False, kind="cpap_r2")] * 2
    out += [dict(base, **f) for f in fails]
    return out


CASES = {"tka": tka_cases, "esi": esi_cases, "cpap": cpap_cases}


# ----------------------------------------------------------------------------------------------- csv helpers
def read_csv(path):
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in text else "\n"
    reader = csv.DictReader(io.StringIO(text, newline=""))
    return list(reader), reader.fieldnames, bom, eol


def write_csv(path, rows, fields, bom, eol):
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator=eol)
    w.writeheader()
    w.writerows(rows)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + buf.getvalue().encode("utf-8"))


def bool_style(rows, fields):
    """Match the file's existing spelling of yes/no values (True/False or true/false)."""
    for r in rows:
        for f in fields:
            v = (r.get(f) or "").strip()
            if v in ("True", "False"):
                return ("True", "False")
            if v in ("true", "false"):
                return ("true", "false")
    return ("true", "false")


def cell(value, kind, style):
    if value is None:
        return ""
    if kind == "bool":
        return style[0] if value else style[1]
    return str(value)


BOOL_FIELDS = {"functional_limitation", "active_infection", "weight_counseling_done", "radiculopathy", "imaging_guidance",
               "active_rehab", "daytime_sleepiness", "cv_comorbidity", "cpap_adherent"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    claims, claim_fields, claims_bom, claims_eol = read_csv(CLAIMS)
    clinical, clinical_fields, clin_bom, clin_eol = read_csv(CLINICAL)
    patients = {p["patient_id"]: p for p in read_csv(PATIENTS)[0]}
    style = bool_style(clinical, sorted(BOOL_FIELDS & set(clinical_fields)))
    clin_by_id = {r["claim_id"]: r for r in clinical}
    claim_by_id = {r["claim_id"]: r for r in claims}

    plan, problems = [], []
    for key, (label, codes, expected) in GROUPS.items():
        ids = sorted(r["claim_id"] for r in claims if r["claim_id"] > FIRST_ADDED and str(r["procedure_code"]).strip() in codes)
        if len(ids) != expected:
            problems.append(f"{label}: found {len(ids)} claims after {FIRST_ADDED} with code(s) {sorted(codes)}, expected {expected}")
            continue
        for cid in ids:
            pt = patients.get(claim_by_id[cid]["patient_id"], {})
            if pt.get("insurance") != "SampleCommercial" or int(float(pt.get("age", 0) or 0)) < 18:
                problems.append(f"{cid} ({label}) is on {pt.get('insurance')} patient {claim_by_id[cid]['patient_id']} age {pt.get('age')}: "
                                "designed claims must be on SampleCommercial adults")
            if cid not in clin_by_id:
                problems.append(f"{cid} ({label}) has no row in claim_clinical_sample.csv")
        plan += [(key, label, cid, case) for cid, case in zip(ids, CASES[key]())]
    if problems:
        print("NOTHING WAS CHANGED. Problems:")
        for p in problems:
            print("  -", p)
        return 1

    changed = 0
    spec_rows = []
    for key, label, cid, case in plan:
        before = (dict(claim_by_id[cid]), dict(clin_by_id[cid]))
        if "weeks" in case:
            claim_by_id[cid]["conservative_treatment_weeks"] = str(case["weeks"])
        for f in FIELDS[key]:
            if f in case or f in ("prior_esi_relief_pct", "prior_esi_relief_months", "cpap_adherent"):
                clin_by_id[cid][f] = cell(case.get(f), "bool" if f in BOOL_FIELDS else "num", style)
        # numbers that the group needs but a case did not set explicitly stay as they are only if present in the case
        changed += (before != (claim_by_id[cid], clin_by_id[cid]))
        spec_rows.append({"claim_id": cid, "group": label, "expected": "MEETS_CRITERIA" if case["kind"] == "PASS" else f"fails only {case['kind']}",
                          "what_it_tests": case["note"]})

    print(f"{len(plan)} designed claims (22 total knee, 36 back injection, 16 CPAP); {changed} of them needed a change"
          f"{'  (dry run: nothing written)' if args.dry_run else ''}")
    by_group = {}
    for r in spec_rows:
        by_group.setdefault(r["group"], []).append(r["expected"])
    for g, v in by_group.items():
        print(f"  {g}: {sum(1 for e in v if e == 'MEETS_CRITERIA')} meet the criteria, {sum(1 for e in v if e != 'MEETS_CRITERIA')} fail exactly one rule")
    if args.dry_run:
        return 0
    for path in (CLAIMS, CLINICAL):
        bak = path.with_suffix(".csv.bak")
        if not bak.exists():
            shutil.copy2(path, bak)                              # the .bak files are git-ignored
    write_csv(CLAIMS, claims, claim_fields, claims_bom, claims_eol)
    write_csv(CLINICAL, clinical, clinical_fields, clin_bom, clin_eol)
    OUT.parent.mkdir(exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["claim_id", "group", "expected", "what_it_tests"])
        w.writeheader()
        w.writerows(spec_rows)
    print(f"\nWrote {CLAIMS.name}, {CLINICAL.name} and {OUT.relative_to(ROOT)}.")
    print("Next: python3 setup_duckdb.py   then   python3 check_new_data.py --designed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
