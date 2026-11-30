# PriorAuthPilot — Day 1 Decisions (Proposal for Review)

**Purpose:** a ready-made proposal for every Day 1 decision in the two-week plan, so the meeting is about **checking and adjusting**, not starting from zero.
**How to review:** each section names an owner. Read your sections, then mark each item ✅ *agree* or ✏️ *change* (with the change). Everything here is a proposal until the team agrees.

All rules below are taken from the text of our **synthetic** policies in `data/raw/policies/`. Policy wording is paraphrased; chunk IDs are the real IDs from our index.

---

## 1. Summary of decisions

| # | Decision | Owner | Proposal |
|---|---|---|---|
| 1 | Data fields for the 6 new procedures | Nancy + Rekha | One new table `CLAIM_CLINICAL` (one row per claim, nullable fields) + `place_of_service` on CLAIMS |
| 2 | Rules per procedure | Rekha | 1–3 rules each, all citing policy chunk IDs; age stays a team assumption |
| 3 | Decision + routing logic | Rekha (all review) | Missing field → NEEDS_DOCS; failed policy rule → DOES_NOT_MEET_CRITERIA |
| 4 | LangGraph state + graph | Rekha | 7 nodes, built on direct function calls first |
| 5 | Letter format + checks | Yashasvi + Rekha | 7 fixed sections, facts only from claim + cited policy, automated checks |
| 6 | LLM API | All | Pick one provider; key in `.env`; template fallback when no key |
| 7 | Labeled test set | Nancy + Rekha | 40 claims, labeled from policy text before running the agent, second reviewer |

---

## 2. Data fields (Nancy + Rekha)

### 2.1 Structure
- **CLAIMS:** add `place_of_service` — one of `outpatient_imaging`, `hospital_outpatient`, `ambulatory_surgery_center`, `inpatient`, `home`.
- **New table `CLAIM_CLINICAL`:** one row per claim, keyed by `claim_id`. Only the fields relevant to that claim's procedure are filled; the rest are `NULL`.
- **`NULL` means "not documented."** The agent treats a missing required field as **NEEDS_DOCS**, which finally gives that decision a real use.

### 2.2 Fields

| Field | Type | Used by |
|---|---|---|
| `radiculopathy` | bool | Cervical MRI, ESI |
| `surgical_candidate` | bool | Lumbar MRI (commercial), Cervical MRI |
| `functional_limitation` | bool | ESI, TKA |
| `prior_imaging_within_12mo` | bool | Cervical MRI |
| `symptom_change` | bool | Cervical MRI |
| `myelopathy_signs` | bool | Cervical MRI |
| `xray_done` | bool | Knee MRI |
| `xray_oa_severity` | none / mild / moderate / severe | Knee MRI, TKA |
| `mechanical_symptoms` | bool | Knee MRI |
| `acute_injury` | bool | Knee MRI |
| `headache_warning_features` | bool | Brain MRI |
| `new_seizure` | bool | Brain MRI |
| `focal_deficit` | bool | Brain MRI |
| `imaging_guidance` | bool | ESI |
| `active_rehab` | bool | ESI |
| `esi_sessions_12mo` | int | ESI |
| `prior_esi_relief_pct` | int | ESI |
| `prior_esi_relief_months` | number | ESI |
| `bmi` | number | TKA |
| `weight_counseling_done` | bool | TKA |
| `active_infection` | bool | TKA |
| `osa_symptoms` | bool | Sleep testing |
| `inlab_indication` | bool | In-lab sleep study |
| `ahi` | number | CPAP |
| `daytime_sleepiness` | bool | CPAP |
| `cv_comorbidity` | bool | CPAP |
| `cpap_days` | int | CPAP |
| `cpap_adherent` | bool | CPAP |

Existing fields stay: `conservative_treatment_weeks`, `red_flag_present`, `diagnosis_code`, `procedure_code`.

### 2.3 Generation guidance (Nancy)
- About **30–40 claims per new procedure**, mixed so roughly half meet criteria and half don't.
- Leave a required field `NULL` in about **10%** of claims, so NEEDS_DOCS cases exist.
- Include **red-flag** cases for the procedures that allow a red-flag exception.
- Keep a few **Medicare patients outside region JK** (for the "no policy for this region" path).
- Keep values clinically plausible (e.g. `ahi` 0–60, `bmi` 18–50).

---

## 3. Rules per procedure (Rekha)

All rules cite real chunk IDs. `NULL` in any field a rule needs → the rule result is **MISSING** (not FAIL). The age rule (`patient_age >= 18`, team assumption) stays for every procedure.

| Procedure (codes) | Rule | Cites |
|---|---|---|
| **Lumbar MRI, commercial** (72148/72149/72158) | R1: `conservative_treatment_weeks >= 6 or red_flag_present` | `commercial_lumbar_mri::medical_necessity_criteria` |
| | R2: `surgical_candidate or red_flag_present` *(commercial requires a surgery/intervention candidate; it does not require radiculopathy)* | `commercial_lumbar_mri::medical_necessity_criteria` |
| **Lumbar MRI, Medicare** | Existing R1 + radiculopathy-code rule (applies to Medicare only) | `medicare_lcd_lumbar_mri::…` (unchanged) |
| **Cervical MRI** (72141) | R1: `(radiculopathy and conservative_treatment_weeks >= 6 and surgical_candidate) or myelopathy_signs or red_flag_present` | `commercial_cervical_mri::medical_necessity_criteria` |
| | R2: `not (prior_imaging_within_12mo and not symptom_change)` | `commercial_cervical_mri::not_medically_necessary` |
| **Knee MRI** (73721) | R1: `xray_done or acute_injury` | `commercial_knee_mri::precertification_requirements` |
| | R2: `mechanical_symptoms or (conservative_treatment_weeks >= 4 and xray_oa_severity in ['none','mild']) or red_flag_present` | `commercial_knee_mri::medical_necessity_criteria`, `::not_medically_necessary` |
| **Brain MRI** (70551/70553) | R1: `headache_warning_features or new_seizure or focal_deficit or red_flag_present` | `commercial_brain_mri::medical_necessity_criteria` |
| **Lumbar ESI** (62323/64483) | R1: `radiculopathy` | `commercial_lumbar_esi::medical_necessity_criteria` |
| | R2: `conservative_treatment_weeks >= 4 and functional_limitation and imaging_guidance and active_rehab` | `commercial_lumbar_esi::medical_necessity_criteria` |
| | R3: `esi_sessions_12mo == 0 or (prior_esi_relief_pct >= 50 and prior_esi_relief_months >= 3 and esi_sessions_12mo < 4)` | `commercial_lumbar_esi::medical_necessity_criteria` |
| **Total knee arthroplasty** (27447) | R1: `xray_oa_severity == 'severe'` | `commercial_total_knee_arthroplasty::medical_necessity_criteria` |
| | R2: `conservative_treatment_weeks >= 12 and functional_limitation and (bmi < 35 or weight_counseling_done)` | `commercial_total_knee_arthroplasty::medical_necessity_criteria` |
| | R3: `not active_infection` | `commercial_total_knee_arthroplasty::medical_necessity_criteria` |
| **Sleep testing** (95806/G0399/95810/95811) | R1: `osa_symptoms` *(snoring alone does not count)* | `commercial_sleep_apnea::medical_necessity_criteria`, `::not_medically_necessary` |
| | R2 (in-lab codes 95810/95811 only): `inlab_indication` | `commercial_sleep_apnea::medical_necessity_criteria` |
| **CPAP** (E0601) | R1: `ahi >= 15 or (ahi >= 5 and (daytime_sleepiness or cv_comorbidity))` | `commercial_sleep_apnea::medical_necessity_criteria` |
| | R2 (only if `cpap_days > 90`): `cpap_adherent` | `commercial_sleep_apnea::medical_necessity_criteria` |

**Example YAML (one procedure):**
```yaml
- id: tka_r1
  procedures: ["27447"]
  applies_to: [SampleCommercial]
  rule: "xray_oa_severity == 'severe'"
  basis: policy
  samplecommercial_cites_chunk: ["commercial_total_knee_arthroplasty::medical_necessity_criteria"]
  description: "Weight-bearing X-rays show severe (end-stage) arthritis"
```

After the rules are written: `python src/rag/rag_pipeline.py verify-citations` must pass.

---

## 4. Decision and routing logic (Rekha, all review)

| Situation | Decision | Routing |
|---|---|---|
| All policy rules PASS (and age passes) | `MEETS_CRITERIA` | `READY_TO_SUBMIT` |
| No rule FAILs, but at least one is MISSING (field `NULL`) | `NEEDS_DOCS` | `REQUEST_DOCUMENTATION` |
| At least one **policy** rule FAILs | `DOES_NOT_MEET_CRITERIA` | `HUMAN_REVIEW` |
| Only a **team-assumption** rule fails (e.g. age) | `NEEDS_DOCS` | `HUMAN_REVIEW` |
| No policy for this payer/region | — | `HUMAN_REVIEW` |
| Procedure not in our policy library (e.g. office visit) | — | Not assessed ("may not require prior authorization") |

`decision_reason` always names the failed or missing rule in plain language, e.g. *"Rule 1 failed: 3 weeks of conservative treatment (policy requires 6) and no red flag."*

---

## 5. LangGraph state and graph (Rekha)

### 5.1 State
```python
class PAState(TypedDict, total=False):
    claim_id: str
    claim: dict              # CLAIMS + CLAIM_CLINICAL row
    patient: dict            # PATIENTS row
    procedure_code: str
    payer: str
    state: str
    policy: dict             # retrieve_policy() output
    rule_results: list       # [{id, rule, basis, result: PASS|FAIL|MISSING, cites_chunk}]
    decision: str
    decision_reason: str
    routing: str
    admin: dict              # billing_code, place_of_service, auth_duration, follow_up_plan
    letter: dict | None      # drafted letter sections
    letter_checks: dict | None
    trace: list              # [{node, ms, note}] for the app and latency
    error: str | None
```

### 5.2 Graph
```
ingest ──▶ retrieve_policy ──(no policy / not in library)──▶ route ──▶ END
                 │
                 ▼
          evaluate_rules ──▶ decide ──(MEETS_CRITERIA or NEEDS_DOCS)──▶ draft_letter ──▶ check_letter ──▶ route ──▶ END
                                  └──(DOES_NOT_MEET_CRITERIA)──────────────────────────────────────────▶ route ──▶ END
```
- **Week 1:** each node calls our existing functions directly (`retrieve_policy`, rule evaluation, letter drafting).
- **Week 2 (optional):** swap direct calls for MCP tools without changing the graph.
- Every node appends to `trace` with its time in ms (this gives us latency per step).

---

## 6. Letter format and checks (Yashasvi + Rekha)

### 6.1 Sections (always in this order)
1. **Header:** date, payer, patient ID, provider placeholder
2. **Request:** procedure code + plain-language name, **place of service**, **requested authorization duration**
3. **Clinical summary:** diagnosis code, treatment history, red flags — only values from the claim
4. **Medical necessity:** one paragraph per passing rule, each citing its policy section
5. **Documentation enclosed:** items listed in that policy's *Documentation Requirements* section
6. **Follow-up plan**
7. **Signature placeholder** + footer: *"Synthetic draft for staff review. The insurer makes the final decision."*

### 6.2 Generation rules
- Draft letters only for `MEETS_CRITERIA` and `NEEDS_DOCS` (the latter lists what is missing).
- Input to the LLM: the claim values, the passing rules, and the **text of the cited policy sections** — nothing else.
- Temperature 0; output as JSON with the 7 sections plus `cited_chunks`.
- **No API key → template letter** filled from the same fields, so the app always works.

### 6.3 Automated checks (every letter)
| Check | Pass when |
|---|---|
| Billing code present | The claim's procedure code appears in section 2 |
| Place of service present | Section 2 contains it |
| Authorization duration present | Section 2 contains it |
| Follow-up plan present | Section 6 is not empty |
| Citations valid | Every `cited_chunk` was in the retrieved sections |
| No invented numbers | Every number in the letter appears in the input |
| No decision language | Never says "approved" or "denied" |

### 6.4 Default administrative values (team assumptions, labeled as such)

| Procedure | Authorization duration | Follow-up plan |
|---|---|---|
| MRI (lumbar, cervical, knee, brain) | 60 days | Review results with the patient and update the treatment plan |
| Lumbar ESI | 90 days | Reassess pain and function 2–4 weeks after the injection |
| Total knee arthroplasty | 90 days | Post-operative review and physical therapy plan |
| Sleep testing | 60 days | Review results; start therapy if indicated |
| CPAP | 90 days | Device usage download before day 90 (adherence) |

---

## 7. LLM API (all)

| Option | Pros | Cons |
|---|---|---|
| Hosted API (e.g. Anthropic, OpenAI) | Best letter quality, simple setup | Needs an API key and a small budget |
| Local open model (e.g. via Ollama) | Free, offline | Lower quality, heavier laptop setup |

**To decide:** which provider, **whose key**, and a **budget cap** (e.g. $10; a few hundred test letters is well under that).
**Key handling:** store in `.env` (`LLM_API_KEY=...`), add `.env` to `.gitignore`, never commit keys.
**Data point:** in the paper, Claude Sonnet 4.5 scored highest, but any of the three scored above 97% on clinical content; our automated checks matter more than the provider.

---

## 8. Labeled test set (Nancy + Rekha)

**File:** `analysis/labeled_test_set.csv`

| Column | Example |
|---|---|
| `claim_id` | C10001 |
| `procedure_code` | 72149 |
| `payer` | SampleCommercial |
| `expected_decision` | DOES_NOT_MEET_CRITERIA |
| `expected_routing` | HUMAN_REVIEW |
| `expected_failed_rules` | lumbar_r1 |
| `rationale` | 3 weeks of treatment, no red flag |
| `labeled_by` / `reviewed_by` | Nancy / Rekha |

**Composition (40 claims):** ~5 per procedure group, plus edge cases — red-flag exception passes, a missing field (NEEDS_DOCS), age assumption fail, Medicare outside JK, an office visit.
**Process:** label from the **policy text** before running the agent; a second person reviews every label. Never change a label after seeing the agent's output (same rule as our blind test).

---

## 9. Interfaces (for reference)

```python
retrieve_policy(procedure_code, payer, state, question=None) -> dict   # Yashasvi (exists)
evaluate_claim(claim_id) -> dict                                      # Rekha (extend to all procedures)
draft_letter(assessment: dict, policy: dict) -> dict                   # Yashasvi (new)
check_letter(letter: dict, assessment: dict, policy: dict) -> dict     # Yashasvi (new)
run_agent(claim_id) -> PAState                                        # Rekha (new, LangGraph)
```

---

## 10. Review checklist

**Nancy**
- [ ] `CLAIM_CLINICAL` fields and types (2.2)
- [ ] `place_of_service` values (2.1)
- [ ] Generation guidance (2.3)
- [ ] Labeled test set format and composition (8)

**Rekha**
- [ ] Rules per procedure (3), especially the commercial lumbar MRI R2 change
- [ ] Decision and routing logic (4)
- [ ] LangGraph state and graph (5)
- [ ] Labeled test set process (8)

**Yashasvi**
- [ ] Letter sections, generation rules and checks (6.1–6.3)
- [ ] Interfaces for `draft_letter` / `check_letter` (9)

**All three**
- [ ] Default authorization durations and follow-up plans (6.4)
- [ ] LLM provider, key owner, budget (7)