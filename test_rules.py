"""
Tests for the rule engine across ALL procedure groups (Rekha).   Run from the repo root:
    python test_rules.py

No database and NO API CALLS: cases are plain dictionaries, policies come from retrieve_policy()'s
direct lookup, and every letter is drafted with provider="none" (the template), so this never spends
Groq credits even if .env says LLM_PROVIDER=groq.
"""
import copy
import os
import re
import sys
from pathlib import Path

os.environ["LLM_PROVIDER"] = "none"          # belt and braces: nothing here may call an LLM
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src" / "agent"))
sys.path.insert(0, str(ROOT / "src" / "rag"))
import evaluate_claim as ev  # noqa: E402
from retrieve_policy import retrieve_policy  # noqa: E402

FAILED = []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILED.append(label)


CFG = ev.load_rules()


def mk(code, payer="SampleCommercial", state="TX", **kw):
    case = {"claim_id": "T", "patient_id": "PT", "procedure_code": code, "payer": payer, "state": state,
            "patient_age": 50, "diagnosis_codes": ["M54.16"], "red_flag_present": False,
            "place_of_service": "outpatient_imaging"}
    case.update(kw)
    return case


def run(code, payer="SampleCommercial", state="TX", cfg=None, **kw):
    case = mk(code, payer, state, **kw)
    return ev.evaluate_case(case, retrieve_policy(code, payer, state), cfg)


def res(r, rid):
    x = next((x for x in r["rules"] if x["rule_id"] == rid), None)
    return x["result"] if x else None


def ids(r):
    return [x["rule_id"] for x in r["rules"]]


def draft_letter_for(r):
    from letter import draft_letter as _d
    return _d(r, claim={}, provider="none")


# ------------------------------------------------------------------ three-valued logic
print("\n== Three-valued logic (NULL = 'not documented')")
E = {"a": True, "b": False, "n": None, "w": 8, "codes": ["M54.16"], "none_list": None, "sev": "mild"}
T = lambda s: ev.eval_expr(s, E)   # noqa: E731
check("true OR NULL is true (a red flag decides even when another field is empty)", T("a or n") is True)
check("false OR NULL is NULL", T("b or n") is None)
check("false AND NULL is false", T("b and n") is False)
check("true AND NULL is NULL", T("a and n") is None)
check("NOT NULL is NULL", T("not n") is None)
check("NOT (false AND NULL) is true", T("not (b and n)") is True)
check("comparison with NULL is NULL", T("n >= 6") is None)
check("comparison works", T("w >= 6") is True and T("w < 6") is False)
check("'in' a list works", T("sev in ['none', 'mild']") is True and T("sev in ['moderate']") is False)
check("any(...) finds a code", T("any(c in codes for c in ['M54.16', 'M51.16'])") is True)
check("any(...) over a missing list is NULL", T("any(c in none_list for c in ['M54.16'])") is None)
check("rule_fields lists fields in order and ignores the loop variable",
      ev.rule_fields("any(code in diagnosis_codes for code in ['M54.16']) or red_flag_present")
      == ["diagnosis_codes", "red_flag_present"])
try:
    ev.eval_expr("__import__('os')", E)
    check("unsafe expressions are rejected", False)
except Exception:  # noqa: BLE001
    check("unsafe expressions are rejected", True)

# ------------------------------------------------------------------ the rules file itself
print("\n== criteria_rules.yaml integrity")
groups = CFG["procedures"]
check("8 procedure groups, covering all 15 codes",
      len(groups) == 8 and sum(len(g["procedure_codes"]) for g in groups.values()) == 15)
check("every rule has an id, description and fail_text; ids are unique within a group",
      all(r.get("id") and r.get("description") and r.get("fail_text") and r.get("basis")
          for g in groups.values() for r in g["rules"])
      and all(len({r["id"] for r in g["rules"]}) == len(g["rules"]) for g in groups.values()))
unknown = {f for g in groups.values() for r in g["rules"]
           for f in ev.rule_fields(r["rule"] + (" and " + r["when"] if r.get("when") else "")
                                   + (" and " + r["review_when"] if r.get("review_when") else ""))
           if f not in CFG["fields"]}
check("every field a rule reads is declared under `fields`", not unknown)
check("every group has admin defaults with a number and unit",
      all(re.fullmatch(r"\d+ (day|days|week|weeks|month|months)", g["admin"]["auth_duration"])
          and g["admin"]["follow_up_plan"] for g in groups.values()))
bad = []
for gname, g in groups.items():
    for code in g["procedure_codes"]:
        pol = retrieve_policy(code, "SampleCommercial", "TX") if gname != "lumbar_mri" else retrieve_policy(code, "SampleCommercial", "TX")
        have = {s["chunk_id"] for s in pol["sections"]}
        if not pol["found"]:
            bad.append((code, "no policy"))
        for r in g["rules"]:
            if "SampleCommercial" in r.get("applies_to", []):
                bad += [(code, c) for c in r.get("samplecommercial_cites_chunk") or [] if c not in have]
check("every code has a policy, and every chunk its rules cite is returned by retrieve_policy", not bad)

# ------------------------------------------------------------------ admin values (Day 1, section 6.4)
print("\n== Administrative defaults (team assumptions, Day 1 section 6.4)")
expect = {"72148": ("60 days", "Review results with the patient and update the treatment plan"),
          "72141": ("60 days", None), "73721": ("60 days", None), "70551": ("60 days", None),
          "62323": ("90 days", "Reassess pain and function 2-4 weeks after the injection"),
          "27447": ("90 days", "Post-operative review and physical therapy plan"),
          "95806": ("60 days", "Review results; start therapy if indicated"),
          "E0601": ("90 days", "Device usage download before day 90 (adherence)")}
for code, (dur, fu) in expect.items():
    a = run(code)["admin"]
    check(f"{code}: {dur}" + (", follow-up text" if fu else ""),
          a["auth_duration"] == {"value": dur, "basis": "team_assumption"}
          and a["follow_up_plan"]["basis"] == "team_assumption" and (fu is None or a["follow_up_plan"]["value"] == fu))
check("place_of_service flows through as a plain string", run("72148")["admin"]["place_of_service"] == "outpatient_imaging")
check("no place_of_service in the data -> None, not a crash", run("72148", place_of_service=None)["admin"]["place_of_service"] is None)

# ------------------------------------------------------------------ lumbar MRI
print("\n== Lumbar MRI (72148/72149/72158)")
r = run("72148", conservative_treatment_weeks=8)
check("commercial, 8 weeks -> MEETS; the surgery-candidate rule is off until Nancy's data", r["decision"] == ev.MEETS and ids(r) == ["lumbar_r1", "age_18"])
r = run("72148", conservative_treatment_weeks=3)
check("commercial, 3 weeks, no red flag -> DOES_NOT_MEET", r["decision"] == ev.DOES_NOT_MEET and res(r, "lumbar_r1") == "FAIL")
r = run("72148", conservative_treatment_weeks=3, red_flag_present=True)
check("commercial, 3 weeks + red flag -> PASS via the red-flag exception", res(r, "lumbar_r1") == "PASS" and r["rules"][0]["via"] == "red_flag_exception")
on = copy.deepcopy(CFG)
next(x for x in on["procedures"]["lumbar_mri"]["rules"] if x["id"] == "lumbar_r2")["active"] = True
r = run("72148", cfg=on, conservative_treatment_weeks=8)
check("[rule switched on] no surgical_candidate -> lumbar_r2 MISSING -> NEEDS_DOCS + REQUEST_DOCUMENTATION",
      res(r, "lumbar_r2") == "MISSING" and r["decision"] == ev.NEEDS_DOCS and r["routing"] == ev.REQUEST_DOCS)
r = run("72148", cfg=on, conservative_treatment_weeks=8, surgical_candidate=True)
check("[rule switched on] surgical candidate + 8 weeks -> MEETS", r["decision"] == ev.MEETS)
r = run("72148", cfg=on, conservative_treatment_weeks=8, surgical_candidate=False)
check("[rule switched on] not a surgical candidate -> DOES_NOT_MEET", res(r, "lumbar_r2") == "FAIL" and r["decision"] == ev.DOES_NOT_MEET)
r = run("72148", cfg=on, conservative_treatment_weeks=3, red_flag_present=True)
check("[rule switched on] red flag passes both rules even with surgical_candidate empty",
      res(r, "lumbar_r1") == "PASS" and res(r, "lumbar_r2") == "PASS" and r["decision"] == ev.MEETS)
r = run("72148", cfg=on, conservative_treatment_weeks=3)
check("[rule switched on] a failed policy rule beats a missing one -> DOES_NOT_MEET", r["decision"] == ev.DOES_NOT_MEET)
r = run("72148", "Medicare", "MA", conservative_treatment_weeks=8, diagnosis_codes=["M51.16"])
check("Medicare, 8 weeks + radiculopathy code -> MEETS (3 rules)", r["decision"] == ev.MEETS and ids(r) == ["lumbar_r1", "lumbar_med_r2", "age_18"])
r = run("72148", "Medicare", "MA", conservative_treatment_weeks=8, diagnosis_codes=["M53.0"])
check("Medicare, no radiculopathy code -> lumbar_med_r2 FAIL", res(r, "lumbar_med_r2") == "FAIL" and r["decision"] == ev.DOES_NOT_MEET)
r = run("72149")
check("72149 carries the contrast assumption, labeled team_assumption",
      any("contrast" in n["item"] and n["basis"] == "team_assumption" for n in r["not_evaluated"]))

# ------------------------------------------------------------------ cervical MRI
print("\n== Cervical MRI (72141)")
good = dict(radiculopathy=True, conservative_treatment_weeks=8, surgical_candidate=True,
            myelopathy_signs=False, prior_imaging_within_12mo=False, symptom_change=False)
r = run("72141", **good)
check("radiculopathy + 8 weeks + candidate -> MEETS", r["decision"] == ev.MEETS and ids(r) == ["cervical_r1", "cervical_r2", "age_18"])
r = run("72141", **{**good, "radiculopathy": False, "myelopathy_signs": True, "conservative_treatment_weeks": 1})
check("myelopathy signs pass with no wait", res(r, "cervical_r1") == "PASS")
r = run("72141", **{**good, "conservative_treatment_weeks": 3})
check("only 3 weeks, no red flag -> cervical_r1 FAIL", res(r, "cervical_r1") == "FAIL" and r["decision"] == ev.DOES_NOT_MEET)
r = run("72141", **{**good, "prior_imaging_within_12mo": True})
check("repeat scan within 12 months, no change -> cervical_r2 FAIL", res(r, "cervical_r2") == "FAIL")
r = run("72141", **{**good, "prior_imaging_within_12mo": True, "symptom_change": True})
check("repeat scan WITH a change in symptoms -> cervical_r2 PASS", res(r, "cervical_r2") == "PASS")
r = run("72141", **{**good, "surgical_candidate": None})
check("surgical_candidate empty -> MISSING -> NEEDS_DOCS", res(r, "cervical_r1") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)
r = run("72141", **{**good, "surgical_candidate": None, "red_flag_present": True})
check("a red flag decides it even when surgical_candidate is empty", res(r, "cervical_r1") == "PASS")
r = run("72141", "Medicare", "MA", **good)
check("Medicare has no cervical policy -> NOT_ASSESSED, routed to a human",
      r["decision"] == ev.NOT_ASSESSED and r["routing"] == ev.HUMAN_REVIEW and r["rules"] == [])

# ------------------------------------------------------------------ knee MRI
print("\n== Knee MRI (73721)")
good = dict(xray_done=True, acute_injury=False, mechanical_symptoms=True, conservative_treatment_weeks=2, xray_oa_severity="mild")
check("X-ray done + mechanical symptoms -> MEETS", run("73721", **good)["decision"] == ev.MEETS)
r = run("73721", **{**good, "xray_done": False})
check("no X-ray, no acute injury -> knee_r1 FAIL", res(r, "knee_r1") == "FAIL")
r = run("73721", **{**good, "xray_done": False, "acute_injury": True})
check("no X-ray but a suspected acute injury -> knee_r1 PASS", res(r, "knee_r1") == "PASS")
r = run("73721", **{**good, "mechanical_symptoms": False, "conservative_treatment_weeks": 5, "xray_oa_severity": "mild"})
check("no mechanical symptoms, 5 weeks, mild arthritis -> knee_r2 PASS", res(r, "knee_r2") == "PASS")
r = run("73721", **{**good, "mechanical_symptoms": False, "conservative_treatment_weeks": 5, "xray_oa_severity": "severe"})
check("severe arthritis already explains the pain -> knee_r2 FAIL", res(r, "knee_r2") == "FAIL")
r = run("73721", **{**good, "mechanical_symptoms": False, "conservative_treatment_weeks": 2, "xray_oa_severity": "none"})
check("only 2 weeks of treatment -> knee_r2 FAIL", res(r, "knee_r2") == "FAIL")
r = run("73721", **{**good, "mechanical_symptoms": None, "conservative_treatment_weeks": 6, "xray_oa_severity": None})
check("mechanical_symptoms and X-ray severity empty -> MISSING", res(r, "knee_r2") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)
check("MISSING names the empty fields in plain language",
      "mechanical symptoms" in r["decision_reason"] and "X-ray arthritis severity" in r["decision_reason"])

print("\n== Knee MRI gray zone: arthritis that may explain the symptoms needs a person, everything else stays automatic")
kb = dict(xray_done=True, acute_injury=False, conservative_treatment_weeks=2)
for sev in ("moderate", "severe"):
    r = run("73721", **kb, mechanical_symptoms=True, xray_oa_severity=sev)
    check(f"mechanical symptoms + {sev} arthritis -> NOT_ASSESSED / HUMAN_REVIEW, reason says a person decides",
          (r["decision"], r["routing"]) == (ev.NOT_ASSESSED, ev.HUMAN_REVIEW) and "clinical judgment" in r["decision_reason"]
          and "Needs a person's judgment" in r["decision_reason"])
    check(f"  ... {sev}: the rule still shows PASS, is marked needs_judgment, and the flag names it",
          res(r, "knee_r2") == "PASS" and r["rules"][1]["needs_judgment"] is True and r["review_flags"][0]["rule_id"] == "knee_r2")
    check(f"  ... {sev}: no letter is drafted", draft_letter_for(r) is None)
for sev in ("mild", "none"):
    check(f"mechanical symptoms + {sev} arthritis stays automatic -> MEETS",
          run("73721", **kb, mechanical_symptoms=True, xray_oa_severity=sev)["decision"] == ev.MEETS)
r = run("73721", **kb, mechanical_symptoms=True, xray_oa_severity="moderate", red_flag_present=True)
check("with a red flag the arthritis question does not apply (infection / tumor / fracture are separate criteria) -> MEETS",
      r["decision"] == ev.MEETS and not r["review_flags"])
r = run("73721", **kb, mechanical_symptoms=True, xray_oa_severity=None)
check("arthritis severity not documented never triggers the review (an empty field is not a judgment call) -> MEETS",
      r["decision"] == ev.MEETS and not r["review_flags"])
r = run("73721", **{**kb, "mechanical_symptoms": False, "xray_oa_severity": "moderate", "conservative_treatment_weeks": 8})
check("no mechanical symptoms + moderate arthritis is not the gray zone: knee_r2 FAIL -> DOES_NOT_MEET",
      res(r, "knee_r2") == "FAIL" and r["decision"] == ev.DOES_NOT_MEET and not r["review_flags"])
r = run("73721", xray_done=False, acute_injury=False, conservative_treatment_weeks=2, mechanical_symptoms=True, xray_oa_severity="moderate")
check("a failed policy rule (no X-ray) still wins over the review -> DOES_NOT_MEET", r["decision"] == ev.DOES_NOT_MEET)
r = run("73721", xray_done=None, acute_injury=None, conservative_treatment_weeks=2, mechanical_symptoms=True, xray_oa_severity="moderate")
check("missing documentation still comes first -> NEEDS_DOCS / REQUEST_DOCUMENTATION", (r["decision"], r["routing"]) == (ev.NEEDS_DOCS, ev.REQUEST_DOCS))
r = run("73721", **kb, mechanical_symptoms=True, xray_oa_severity="severe", patient_age=16)
check("if the age assumption also fails, the reason mentions both",
      r["decision"] == ev.NOT_ASSESSED and "clinical judgment" in r["decision_reason"] and "team-assumption rule also failed" in r["decision_reason"])
others = [run("72148", conservative_treatment_weeks=8), run("72141", radiculopathy=True, conservative_treatment_weeks=8, surgical_candidate=True,
          myelopathy_signs=False, prior_imaging_within_12mo=False, symptom_change=False), run("27447", xray_oa_severity="severe",
          conservative_treatment_weeks=14, functional_limitation=True, bmi=30.0, active_infection=False)]
check("no other procedure group is affected: no review flags, still MEETS", all(not o["review_flags"] and o["decision"] == ev.MEETS for o in others))
check("knee's 'will guide a surgical decision' criterion is listed under 'not checked'",
      any("surgical decision" in n["item"] for n in run("73721", **kb, mechanical_symptoms=True, xray_oa_severity="mild")["not_evaluated"]))

# ------------------------------------------------------------------ brain MRI
print("\n== Brain MRI (70551/70553)")
none_ = dict(headache_warning_features=False, new_seizure=False, focal_deficit=False)
check("a warning feature -> MEETS (both codes)", all(run(c, **{**none_, "headache_warning_features": True})["decision"] == ev.MEETS for c in ("70551", "70553")))
check("new seizure -> MEETS", run("70551", **{**none_, "new_seizure": True})["decision"] == ev.MEETS)
check("none of the four -> DOES_NOT_MEET", run("70551", **none_)["decision"] == ev.DOES_NOT_MEET)
r = run("70551", **{**none_, "headache_warning_features": None})
check("warning feature empty, the rest false -> MISSING -> NEEDS_DOCS", res(r, "brain_r1") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)
r = run("70551", headache_warning_features=None, new_seizure=None, focal_deficit=None, red_flag_present=True)
check("red flag passes even with every other field empty", res(r, "brain_r1") == "PASS")

# ------------------------------------------------------------------ lumbar ESI
print("\n== Lumbar ESI (62323/64483)")
first = dict(radiculopathy=True, conservative_treatment_weeks=5, functional_limitation=True, imaging_guidance=True,
             active_rehab=True, esi_sessions_12mo=0)
check("first injection, everything documented -> MEETS (both codes)", all(run(c, **first)["decision"] == ev.MEETS for c in ("62323", "64483")))
r = run("62323", **{**first, "imaging_guidance": False})
check("no imaging guidance -> esi_r2 FAIL", res(r, "esi_r2") == "FAIL")
r = run("62323", **{**first, "radiculopathy": False})
check("no radiculopathy -> esi_r1 FAIL", res(r, "esi_r1") == "FAIL")
rep = dict(first, esi_sessions_12mo=2, prior_esi_relief_pct=60, prior_esi_relief_months=4)
check("repeat after 60% relief for 4 months, 2 sessions -> MEETS", run("62323", **rep)["decision"] == ev.MEETS)
check("repeat with only 30% relief -> esi_r3 FAIL", res(run("62323", **{**rep, "prior_esi_relief_pct": 30}), "esi_r3") == "FAIL")
check("repeat with 2 months of relief -> esi_r3 FAIL", res(run("62323", **{**rep, "prior_esi_relief_months": 2}), "esi_r3") == "FAIL")
check("4 sessions already in 12 months -> esi_r3 FAIL", res(run("62323", **{**rep, "esi_sessions_12mo": 4}), "esi_r3") == "FAIL")
r = run("62323", **{**rep, "prior_esi_relief_pct": None})
check("repeat with the relief not documented -> MISSING -> NEEDS_DOCS", res(r, "esi_r3") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)
check("a FIRST injection needs no relief data (true OR NULL)", res(run("62323", **first), "esi_r3") == "PASS")

# ------------------------------------------------------------------ total knee arthroplasty
print("\n== Total knee arthroplasty (27447)")
tka = dict(xray_oa_severity="severe", conservative_treatment_weeks=14, functional_limitation=True, bmi=30.0,
           weight_counseling_done=False, active_infection=False)
check("severe, 14 weeks, BMI 30, no infection -> MEETS", run("27447", **tka)["decision"] == ev.MEETS)
check("moderate arthritis -> tka_r1 FAIL", res(run("27447", **{**tka, "xray_oa_severity": "moderate"}), "tka_r1") == "FAIL")
check("12 weeks is under 3 months -> tka_r2 FAIL", res(run("27447", **{**tka, "conservative_treatment_weeks": 12}), "tka_r2") == "FAIL")
check("BMI 38 without weight counseling -> tka_r2 FAIL", res(run("27447", **{**tka, "bmi": 38.0}), "tka_r2") == "FAIL")
check("BMI 38 WITH weight counseling -> tka_r2 PASS", res(run("27447", **{**tka, "bmi": 38.0, "weight_counseling_done": True}), "tka_r2") == "PASS")
check("active infection -> tka_r3 FAIL", res(run("27447", **{**tka, "active_infection": True}), "tka_r3") == "FAIL")
r = run("27447", **{**tka, "bmi": None})
check("BMI empty and no counseling documented -> MISSING", res(r, "tka_r2") == "MISSING")

# ------------------------------------------------------------------ sleep testing and CPAP
print("\n== Sleep testing (95806/G0399/95810/95811)")
r = run("95806", osa_symptoms=True)
check("home test: symptoms -> MEETS, and no in-lab rule applies", r["decision"] == ev.MEETS and ids(r) == ["sleep_r1", "age_18"])
check("home test: snoring alone (no symptoms) -> DOES_NOT_MEET", run("G0399", osa_symptoms=False)["decision"] == ev.DOES_NOT_MEET)
r = run("95810", osa_symptoms=True, inlab_indication=True)
check("in-lab: symptoms + an indication -> MEETS, in-lab rule applies", r["decision"] == ev.MEETS and "sleep_r2" in ids(r))
check("in-lab: no indication -> sleep_r2 FAIL", res(run("95811", osa_symptoms=True, inlab_indication=False), "sleep_r2") == "FAIL")
r = run("95810", osa_symptoms=True, inlab_indication=None)
check("in-lab: indication not documented -> MISSING -> NEEDS_DOCS", res(r, "sleep_r2") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)

print("\n== CPAP (E0601)")
r = run("E0601", ahi=22.0, cpap_days=0)
check("AHI 22, first request -> MEETS; the adherence rule does not apply", r["decision"] == ev.MEETS and ids(r) == ["cpap_r1", "age_18"])
check("AHI 8 with sleepiness -> MEETS", run("E0601", ahi=8.0, daytime_sleepiness=True, cv_comorbidity=False, cpap_days=0)["decision"] == ev.MEETS)
check("AHI 8 with a heart condition -> MEETS", run("E0601", ahi=8.0, daytime_sleepiness=False, cv_comorbidity=True, cpap_days=0)["decision"] == ev.MEETS)
check("AHI 8, neither -> DOES_NOT_MEET", run("E0601", ahi=8.0, daytime_sleepiness=False, cv_comorbidity=False, cpap_days=0)["decision"] == ev.DOES_NOT_MEET)
check("AHI 3 -> cpap_r1 FAIL", res(run("E0601", ahi=3.0, daytime_sleepiness=True, cv_comorbidity=True, cpap_days=0), "cpap_r1") == "FAIL")
r = run("E0601", ahi=8.0, daytime_sleepiness=None, cv_comorbidity=False, cpap_days=0)
check("AHI 8, sleepiness not documented -> MISSING", res(r, "cpap_r1") == "MISSING" and r["decision"] == ev.NEEDS_DOCS)
r = run("E0601", ahi=22.0, cpap_days=120, cpap_adherent=True)
check("day 120, adherent -> the adherence rule applies and PASSES", r["decision"] == ev.MEETS and "cpap_r2" in ids(r))
check("day 120, not adherent -> cpap_r2 FAIL", res(run("E0601", ahi=22.0, cpap_days=120, cpap_adherent=False), "cpap_r2") == "FAIL")
r = run("E0601", ahi=22.0, cpap_days=None)
check("days on CPAP not documented -> cannot tell if adherence applies -> MISSING", res(r, "cpap_r2") == "MISSING")

# ------------------------------------------------------------------ red-flag exception and emergencies
print("\n== Red-flag exception (a suspected emergency such as cauda equina must never be blocked by the wait)")
# The original verified scenario: a Medicare patient at 2 weeks, no radiculopathy code, with a red flag.
r = run("72148", "Medicare", "MA", conservative_treatment_weeks=2, diagnosis_codes=["M53.0"], red_flag_present=True)
check("Medicare, 2 weeks, no radiculopathy code, RED FLAG -> both rules PASS via the exception -> MEETS",
      res(r, "lumbar_r1") == "PASS" and res(r, "lumbar_med_r2") == "PASS" and r["decision"] == ev.MEETS
      and all(x["via"] == "red_flag_exception" for x in r["rules"] if x["rule_id"] != "age_18"))
r = run("72148", "Medicare", "MA", conservative_treatment_weeks=2, diagnosis_codes=["M53.0"], red_flag_present=False)
check("the same Medicare patient WITHOUT a red flag -> DOES_NOT_MEET (the exception is what makes the difference)",
      r["decision"] == ev.DOES_NOT_MEET)
r = run("72148", conservative_treatment_weeks=1, red_flag_present=True)
check("commercial lumbar, 1 week + red flag -> MEETS via the exception", r["decision"] == ev.MEETS and r["rules"][0]["via"] == "red_flag_exception")
r = run("73721", xray_done=True, mechanical_symptoms=False, conservative_treatment_weeks=1, xray_oa_severity="severe", red_flag_present=True)
check("knee MRI, no mechanical symptoms, severe arthritis, 1 week + red flag -> knee_r2 PASS via the exception",
      res(r, "knee_r2") == "PASS" and r["rules"][1]["via"] == "red_flag_exception")
r = run("72141", radiculopathy=False, conservative_treatment_weeks=1, myelopathy_signs=False,
        prior_imaging_within_12mo=False, symptom_change=False, red_flag_present=True)
check("cervical MRI, 1 week + red flag -> cervical_r1 PASS via the exception", res(r, "cervical_r1") == "PASS" and r["rules"][0]["via"] == "red_flag_exception")
r = run("70551", headache_warning_features=False, new_seizure=False, focal_deficit=False, red_flag_present=True)
check("brain MRI, nothing else, + red flag -> brain_r1 PASS via the exception", res(r, "brain_r1") == "PASS" and r["rules"][0]["via"] == "red_flag_exception")
check("an emergency with NO policy (Medicare / CA) is never dropped: NOT_ASSESSED, routed to a human",
      run("72148", "Medicare", "CA", conservative_treatment_weeks=1, red_flag_present=True)["routing"] == ev.HUMAN_REVIEW)
# Day 1 and the policies give ESI, total knee, sleep testing and CPAP no red-flag exception, so none is invented.
no_exc = [("62323", dict(radiculopathy=False, esi_sessions_12mo=0)), ("27447", dict(xray_oa_severity="mild", bmi=30.0)),
          ("95806", dict(osa_symptoms=False)), ("E0601", dict(ahi=2.0))]
check("ESI / total knee / sleep testing / CPAP: a red flag does NOT rescue a failed rule (their policies have no such exception)",
      all(run(code, **extra, red_flag_present=True)["decision"] == ev.DOES_NOT_MEET for code, extra in no_exc))
groups_with = sorted({g for g, grp in CFG["procedures"].items() for x in grp["rules"] if "red_flag_present" in x["rule"]})
check("the exception lives in exactly the groups Day 1 lists: lumbar, cervical, knee, brain", groups_with == ["brain_mri", "cervical_mri", "knee_mri", "lumbar_mri"])
check("knee MRI's acute-injury exception (X-ray not needed) is modeled", res(run("73721", xray_done=False, acute_injury=True, mechanical_symptoms=True), "knee_r1") == "PASS")
for code, word in (("72148", "emergency department"), ("72141", "Urgent requests"), ("70551", "emergency department"),
                   ("72148", "Repeat MRI within 12 months"), ("73721", "clinical judgment"),
                   ("73721", "routine step before a planned knee replacement"), ("62323", "fixed series")):
    check(f"{code}: a policy provision we cannot check is shown under 'not checked' ('{word}')",
          any(word in n["item"] for n in run(code)["not_evaluated"]))

print("\n== The age rule: a labeled team assumption, on by default, switchable off by the team")
r = run("72141", **dict(radiculopathy=True, conservative_treatment_weeks=8, surgical_candidate=True, myelopathy_signs=False,
                        prior_imaging_within_12mo=False, symptom_change=False))
check("age rule is on by default for every group and labeled team_assumption",
      "age_18" in ids(run("72148", conservative_treatment_weeks=8)) and r["rules"][-1]["rule_id"] == "age_18"
      and r["rules"][-1]["basis"] == "team_assumption" and r["rules"][-1]["cites_chunk"] == [])
check("every group carries the age rule",
      all(any(x["id"] == "age_18" for x in grp["rules"]) for grp in CFG["procedures"].values()))
off = copy.deepcopy(CFG)
next(x for x in off["procedures"]["lumbar_mri"]["rules"] if x["id"] == "age_18")["active"] = False
check("[age switched off] a 16-year-old is no longer held back, in every group",
      all(run(c, cfg=off, patient_age=16, **kw)["decision"] == ev.MEETS for c, kw in (
          ("72148", dict(conservative_treatment_weeks=8)), ("95806", dict(osa_symptoms=True)))))
r = run("72148", cfg=off, patient_age=16, conservative_treatment_weeks=8)
check("[age switched off] the screen says so: 'switched off by the team; not a policy requirement'",
      "age_18" not in ids(r) and any("18 or older" in n["item"] and "switched off by the team" in n["item"] for n in r["not_evaluated"]))
r = run("72148", patient_age=16, conservative_treatment_weeks=2)
check("[age on] a failed POLICY rule is still reported as DOES_NOT_MEET even for a minor", r["decision"] == ev.DOES_NOT_MEET)

# ------------------------------------------------------------------ decisions and routing (Day 1, section 4)
print("\n== Decisions and routing (Day 1, section 4)")
base = dict(conservative_treatment_weeks=8)
r = run("72148", **base)
check("all pass -> MEETS_CRITERIA / READY_TO_SUBMIT", (r["decision"], r["routing"]) == (ev.MEETS, ev.READY_TO_SUBMIT))
r = run("72148", **dict(base, conservative_treatment_weeks=None))
check("a missing field -> NEEDS_DOCS / REQUEST_DOCUMENTATION", (r["decision"], r["routing"]) == (ev.NEEDS_DOCS, ev.REQUEST_DOCS))
r = run("72148", **dict(base, conservative_treatment_weeks=2))
check("a failed policy rule -> DOES_NOT_MEET_CRITERIA / HUMAN_REVIEW", (r["decision"], r["routing"]) == (ev.DOES_NOT_MEET, ev.HUMAN_REVIEW))
r = run("72148", **dict(base, patient_age=16))
check("only the age assumption fails -> NEEDS_DOCS / HUMAN_REVIEW", (r["decision"], r["routing"]) == (ev.NEEDS_DOCS, ev.HUMAN_REVIEW))
r = run("72148", **dict(base, patient_age=None))
check("age not documented -> NEEDS_DOCS / REQUEST_DOCUMENTATION", (r["decision"], r["routing"]) == (ev.NEEDS_DOCS, ev.REQUEST_DOCS))
r = run("72148", "Medicare", "CA", **base)
check("no policy for the region -> NOT_ASSESSED / HUMAN_REVIEW, never 'no requirements'",
      (r["decision"], r["routing"]) == (ev.NOT_ASSESSED, ev.HUMAN_REVIEW) and "never read as 'no requirements'" in r["decision_reason"])
r = run("99214", **base)
check("procedure not in the library -> NOT_ASSESSED / HUMAN_REVIEW, hedged wording, a person confirms",
      (r["decision"], r["routing"]) == (ev.NOT_ASSESSED, ev.HUMAN_REVIEW) and "may not require prior authorization" in r["decision_reason"]
      and "Routed to a person to confirm" in r["decision_reason"])

# ------------------------------------------------------------------ the letter's 10 checks, offline
print("\n== Drafted letters pass all 10 checks for every procedure (template only, 0 credits)")
try:
    from letter import draft_letter
except ImportError as e:  # pragma: no cover
    draft_letter = None
    print("  [SKIP] letter module not importable:", e)
if draft_letter:
    meets = {
        "72148": dict(conservative_treatment_weeks=8), "72141": dict(radiculopathy=True, conservative_treatment_weeks=8,
        surgical_candidate=True, myelopathy_signs=False, prior_imaging_within_12mo=False, symptom_change=False),
        "73721": dict(xray_done=True, mechanical_symptoms=True), "70551": dict(headache_warning_features=True, new_seizure=False, focal_deficit=False),
        "62323": dict(radiculopathy=True, conservative_treatment_weeks=5, functional_limitation=True, imaging_guidance=True, active_rehab=True, esi_sessions_12mo=0),
        "27447": dict(xray_oa_severity="severe", conservative_treatment_weeks=14, functional_limitation=True, bmi=30.0, active_infection=False),
        "95806": dict(osa_symptoms=True), "95810": dict(osa_symptoms=True, inlab_indication=True), "E0601": dict(ahi=22.0, cpap_days=0)}
    for code, extra in meets.items():
        a = run(code, **extra)
        claim = {"patient_id": "PT", "procedure_code": code, "diagnosis_code": "M54.16",
                 "conservative_treatment_weeks": extra.get("conservative_treatment_weeks"), "red_flag_present": False,
                 "insurance": "SampleCommercial", "place_of_service": "outpatient_imaging"}
        L = draft_letter(a, claim=claim, provider="none")
        failing = [k for k, v in (L or {"checks": {"x": False}})["checks"].items() if v is False and k != "all_passed"]
        check(f"{code} ({a['decision']}): letter source=template, checks failing: {failing or 'none'}",
              a["decision"] == ev.MEETS and L is not None and L["source"] == "template" and not failing)
    a = run("72148", conservative_treatment_weeks=None)
    L = draft_letter(a, claim={"patient_id": "PT", "procedure_code": "72148", "insurance": "SampleCommercial",
                               "place_of_service": "outpatient_imaging"}, provider="none")
    check("a NEEDS_DOCS claim still gets a letter that lists what is missing",
          L is not None and "Documentation is still needed" in L["sections"]["medical_necessity"])
    check("a DOES_NOT_MEET claim gets no letter", draft_letter(run("72148", conservative_treatment_weeks=2), claim={}, provider="none") is None)
    check("a NOT_ASSESSED claim gets no letter", draft_letter(run("99214"), claim={}, provider="none") is None)

print("\nFAILED:" if FAILED else "\nALL CHECKS PASSED")
for f in FAILED:
    print("  -", f)
sys.exit(1 if FAILED else 0)
