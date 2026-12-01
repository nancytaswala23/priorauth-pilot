v **Nancy** (data) and **Yashasvi** (policy search, letters, app) built the layers my part sits between. I checked my rules against their real tables and policies and reported what I found.
- **Yashasvi** built the citation checker that exposed a wrong rule, and flagged that the designed and already-seen claims did not belong in the independent test.
- **Nancy** raised the independence question for the evaluation, which led to the final process: teammates label, teammates cross-review, I only score.
- The shared result keys (`decision`, `decision_reason`, `routing`) are a **contract**: they change only if all three of us agree, and a test fails if one changes.

### How the work is checked

| What | Result |
|---|---|
| Rules for all 8 groups (`test_rules.py`) | 147 checks pass |
| Result shape and test cases (`test_evaluate_claim.py`) | 50 checks pass |
| Agent graph, credit guard, MCP round trip (`test_agent_graph.py --mcp`) | 43 checks pass; the graph gives the same answers as the rules engine on every claim |
| Simulated submission server | 33 checks pass |
| Evaluation tools (`test_evaluation_tools.py`) | 79 checks pass |
| **Total** | **352 automated checks**; none calls an AI model or changes the database |
| Pre-demo check (`preflight_check.py`) | 0 failures; the remaining warnings are known data items |
| Designed claims (`check_new_data.py --designed`) | 74 of 74 behave as designed, and each failing claim fails the one rule it should |
| Time for one full assessment (`eval_tools.py latency --save`, 490 claims, template letters, MacBook Air) | median **7.0 ms**, 95th percentile 8.7 ms, slowest 14.7 ms; policy retrieval is 3.0 ms of it and evaluating the rules 0.06 ms |
| The same through MCP (20 claims) | median **353 ms**, because a server process starts for every call |

### The independent evaluation

Testing rules on data built from the rules would prove little, so the evaluation follows six rules:

1. **Claims are chosen from the data only**, about 4 per procedure group plus edge cases (a red flag, an empty value, a Medicare patient outside region JK, an office visit). The sheet never runs the agent.
2. **The 74 designed claims and every claim whose agent answer a labeler had seen are left out.**
3. **Teammates write every label from the policy text before the agent runs.** Nancy and Yashasvi each labeled a balanced share of whole procedure groups. I neither label nor review.
4. **Each labeler's rows are reviewed by the other**, and the reviewer's name is recorded in the file.
5. **Labels are locked with a fingerprint** before scoring. If a label changes afterwards, the tool says so.
6. **Scoring is mechanical.** For every disagreement, the labeler and the reviewer decide **from the policy text** whether the label or the rule is wrong. A wrong rule is fixed and the label stays; a wrong label is corrected with a record of who changed it and why, and both the original and the corrected score are reported.

**What happened.** 35 claims were labeled (18 by Nancy, 17 by Yashasvi), covering lumbar, cervical, brain and knee MRI, lumbar injection, total knee and sleep testing, Medicare claims without a policy, and office visits. I reviewed the labels against the policy text and sent two rounds of feedback on misreadings (wrong thresholds, a red-flag exception where the policy has none, weeks mixed up with months). The agent had not been run on these claims before the labels were written. The labels were then locked (`analysis/labeled_first_pass.lock`, `analysis/labeled_test_set.lock`) and scored.

**Results** (35 claims; `analysis/evaluation_first_pass.txt` and `analysis/evaluation_corrected.txt`, labels locked in `analysis/*.lock`)
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

| Measure | First-pass labels | Final labels (reported) |
|---|---|---|
| Decision correct | 28 of 35 (80%) | **30 of 35 (86%)** |
| Next step correct | 28 of 35 (80%) | **30 of 35 (86%)** |
<<<<<<< HEAD
| Failed rules correct | 28 of 35 (80%) | 35 of 35 (100%) |

12 of the 35 claims have no policy (all 12 correct); on the 23 claims with a policy, the agent matches 18 (78%). Four of the five disagreements are commercial lumbar MRI claims where the policy also needs a surgery-candidate fact that is empty: **a real gap the evaluation found** (that rule is switched off). The fifth (C10382) is proposed as a label error; the adjudication is recorded in `analysis/adjudication.md` and awaits confirmation by the labeler and reviewer. Results: `analysis/evaluation_first_pass.txt`, `analysis/evaluation_corrected.txt`.

**Read with care:** the labelers are teammates who received feedback from the rules owner, the sample is small, and the sampled claims have no clinical values, so this mainly tests missing-fact handling, treatment weeks, red flags and payer/region rules.
=======
| Failed rules correct | 28 of 35 (80%) | **35 of 35 (100%)** |
| All checks correct | 25 of 35 (71%) | **30 of 35 (86%)** |

**How to read it.** 12 of the 35 claims have no policy, and the agent got all 12 right; on the 23 claims that do have a policy, the final labels give **18 of 23 (78%)**. By group, the agent agrees with the final labels on brain MRI, cervical MRI, sleep testing, lumbar injection and total knee (all of their claims) and on the office visits; it disagrees on 4 of 8 lumbar MRI claims and 1 of 4 knee MRI claims.

**The five disagreements, and who was right** (full record in `analysis/adjudication.md`):
- **Four commercial lumbar MRI claims (C10187, C10120, C10305, C10204): the label is right.** The policy needs 6 weeks **and** that the member is a candidate for surgery or interventional treatment; that fact is empty, so the correct answer is "needs documentation". The agent reported "meets" because its surgery-candidate rule is written but switched off. **This is a real gap the evaluation found.** The fix is to switch the rule on.
- **One knee MRI claim (C10382): the agent is right.** The policy requires weight-bearing X-rays before every knee MRI request (except for a suspected acute ligament injury), and the label overlooked it. With that label corrected, the final decision score is **31 of 35 (89%)**.

**What the first pass showed.** The first-pass labels had 10 disagreements, and 9 of them were labeling mistakes (thresholds not in the policy, a red-flag exception where the policy has none, weeks mixed up with months). That is why the labels were re-checked against the policy text before the final score, and why both scores are reported.

### Check my part in 5 minutes

```bash
python setup_duckdb.py                               # builds the database; expect 604 claims
python src/agent/agent_graph.py C10001               # John: DOES_NOT_MEET_CRITERIA, HUMAN_REVIEW
python test_rules.py                                 # ALL CHECKS PASSED
python test_agent_graph.py --mcp                     # ALL CHECKS PASSED (servers 2 and 3 over MCP)
python check_new_data.py --designed                  # 74 of 74 behave as designed
python preflight_check.py                            # 0 failures
python src/agent/eval_tools.py latency               # time per step and per assessment
```

On macOS or Linux, write `python3` instead of `python`.

### Tools and assistance

I used Claude (Anthropic's AI assistant) as a pair-programming and writing assistant. I set the requirements and made the decisions listed above, ran and checked every command on my own laptop, reviewed the results, and caught and reported the problems in the table with my teammates. The code and tests in my part were written with that assistance.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

---

## Project structure

```
priorauth-pilot/
├── app.py                         # Streamlit app
├── app_panels/                    # ui.py (shared components), policy_panel.py, report_pdf.py
├── assets/                        # logo
├── .streamlit/config.toml         # app theme
<<<<<<< HEAD
├── config/
│   ├── criteria_rules.yaml        # the 26 rules
│   ├── chunking_strategy.yaml     # policy files and chunking settings
│   ├── state_jurisdiction.yaml    # state → Medicare region
│   └── *.yaml                     # blind and calibration question sets, "not covered" threshold
├── data/
│   ├── patients_sample.csv, claims_sample.csv, claim_clinical_sample.csv
│   ├── procedures_sample.csv, policies_sample.csv
│   └── raw/policies/              # 8 synthetic policy documents
├── src/
│   ├── setup_duckdb.py            # builds priorauth.duckdb from the CSVs
│   ├── rag/                       # rag_pipeline.py, retrieve_policy.py, letter.py, eval_letters.py
│   ├── agent/                     # evaluate_claim.py, agent_graph.py, agent_tools.py, llm_guard.py, eval_tools.py
│   ├── mcp_servers/               # policy_server.py (2), submission_server.py + submission_core.py (3), mini_mcp.py, tests
│   └── ui/data_panel.py           # DuckDB helpers
├── scripts/                       # data generators, apply_designed_cases.py
├── analysis/                      # results files, designed_cases.csv, adjudication.md, label locks
├── docs/                          # vector_db_choice.md, mcp_design.md, day1_decision.md, rekha_agent_rules_evaluation.md
├── preflight_check.py             # whole-project check
├── check_new_data.py              # data report and designed-claims check
├── test_*.py                      # test suites
└── requirements.txt
=======
├── src/
│   ├── setup_duckdb.py            # builds priorauth.duckdb from CSVs
│   ├── rag/
│   │   ├── rag_pipeline.py        # chunking, embeddings, FAISS, reranker, evaluation, checks
│   │   ├── retrieve_policy.py     # policy lookup used by the agent and the app
│   │   ├── letter.py              # letter drafting (template / Groq) + 10 automated checks
│   │   └── eval_letters.py        # letter evaluation over many claims
│   ├── agent/
│   │   ├── evaluate_claim.py      # rule evaluation and assessment
│   │   ├── agent_graph.py         # LangGraph agent (run_agent), timed steps
│   │   ├── agent_tools.py         # direct calls or MCP (PA_MCP=1); simulated submission
│   │   ├── llm_guard.py           # LLM call counter and cap
│   │   └── eval_tools.py          # labeling sheet, guide, split, merge, scoring with lock, timing
│   ├── ui/
│   │   └── data_panel.py          # DuckDB access helpers
│   ├── data_pipeline/             # Snowflake schema
│   └── mcp_servers/
│       ├── policy_server.py       # MCP server 2 (policy retrieval)
│       ├── submission_server.py   # MCP server 3 (simulated submission)
│       ├── submission_core.py     # submission logic used by server 3
│       ├── mini_mcp.py            # built-in minimal MCP server (fallback without the SDK)
│       └── test_*.py              # MCP server tests
├── data/
│   ├── patients_sample.csv        # 100 synthetic patients
│   ├── claims_sample.csv          # 530 original + 74 test claims
│   ├── claim_clinical_sample.csv  # 604 clinical rows
│   ├── procedures_sample.csv      # 17 procedure codes in this dataset
│   └── raw/policies/              # 8 synthetic policies (txt, 46 chunks)
├── config/
│   └── criteria_rules.yaml        # 26 rules: lumbar MRI, cervical, knee, brain, ESI, TKA, sleep, CPAP
├── scripts/
│   ├── generate_claims.py         # synthetic claim generator
│   ├── generate_patients.py       # synthetic patient generator
│   └── apply_designed_cases.py    # sets the 74 designed test claims explicitly
├── analysis/                      # results, test cases, evaluation CSVs
│   ├── designed_cases.csv         # what each designed claim must do
│   ├── latency_report.txt         # time per step and per assessment
│   └── labeling_guide.md          # instructions for the labelers
├── docs/                          # design decisions, MCP design, vector DB choice, day 1 decisions
├── logs/                          # assessment logs (created on first run)
├── requirements.txt               # pip dependencies
├── preflight_check.py             # ~110 system checks
├── check_new_data.py              # data report and designed-claims check
├── try_live_letter.py             # one real AI letter on a test claim (needs --go)
├── check_groq_limit.py            # shows the Groq free-tier limits
├── test_*.py                      # test suites (rules, result shape, agent graph, evaluation tools)
├── .gitignore                     # git ignore rules
└── README.md                      # this file
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9
```

---

## Data and policies

### Data
<<<<<<< HEAD
- **Patients:** 100 synthetic patients (P1000–P1099), ages 18–84, insured by `SampleCommercial` or Medicare.
- **Claims:** 604. 530 generated claims (C10000–C10529) across all procedure groups and office visits, plus 74 designed claims for total knee arthroplasty, lumbar injection and CPAP (half meet the criteria, half fail exactly one rule; set by `scripts/apply_designed_cases.py`).
- **Clinical data:** one row per claim with procedure-specific fields. The designed claims have explicit values; the clinical values of the 530 generated claims are empty in the final data.
- **Procedures:** 17 codes: the 15 policy-library codes and two office-visit codes.

### Policies
Eight synthetic policies, written by the team in their own words. Real payer policies are copyrighted and contain AMA-licensed CPT content, so none was copied.
=======
- **Patients:** 100 synthetic patients, ages 18–82, with IDs P1000–P1099. All belong to SampleCommercial or Medicare with varied MAC jurisdictions.
- **Claims:** 530 original claims (C10000–C10529) of various procedures and outcomes, plus 74 designed test claims (IDs after C10529) for the lumbar injection, total knee replacement and CPAP rules: half meet the criteria and half fail exactly one rule.
- **Clinical data:** 604 rows (one per claim), with procedure-specific fields (radiculopathy, functional_limitation, imaging_guidance, etc.). Most fields are empty; the designed test claims have explicit values. The values of the older claims are not in the final file (they remain in git history).
- **Procedures:** 17 codes in the dataset (lumbar MRI with/without contrast, lumbar injection interlaminar/transforaminal, knee MRI, total knee arthroplasty, brain MRI, sleep testing, CPAP, office visits).

### Policies
**Eight synthetic policies**, written in our own words. Real payer pages were used only as a structural reference, because real payer policies are copyrighted and contain AMA-licensed CPT content.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

| Policy | Payer | Procedure codes | Region |
|--------|-------|-----------------|--------|
| Lumbar spine MRI (LCD-style) | Medicare | 72148, 72149, 72158 | JK |
| Lumbar spine MRI | SampleCommercial | 72148, 72149, 72158 | national |
| Cervical spine MRI | SampleCommercial | 72141 | national |
| Knee MRI | SampleCommercial | 73721 | national |
| Brain MRI | SampleCommercial | 70551, 70553 | national |
| Lumbar epidural steroid injection | SampleCommercial | 62323, 64483 | national |
| Total knee arthroplasty | SampleCommercial | 27447 | national |
| Sleep apnea testing and CPAP | SampleCommercial | 95806, G0399, 95810, 95811, E0601 | national |

<<<<<<< HEAD
`SampleCommercial` is a fictional payer. The only Medicare policy is lumbar MRI in region JK (CT, ME, MA, NH, RI, VT, NY); every other Medicare request finds no policy and goes to a person. The policies are split into 46 sections; each rule cites one by its ID (for example `commercial_lumbar_mri::medical_necessity_criteria`).
=======
SampleCommercial is a fictional payer. The only Medicare policy is for lumbar MRI in region JK (CT, ME, MA, NH, RI, VT, NY); every other Medicare request correctly finds no policy and goes to a person.

- **46 sections (chunks):** the policies are split into sections for retrieval.
- **Rules:** Each rule cites a specific section. Example: `lumbar_r1` (6 weeks of treatment, or a red flag) cites `commercial_lumbar_mri::medical_necessity_criteria` for commercial claims and the Medicare policy's coverage and red-flag sections for Medicare claims.
- **Criteria YAML:** `config/criteria_rules.yaml` holds all 26 rules. Rule IDs (lumbar_r1, lumbar_r2, esi_r1, esi_r2, esi_r3, tka_r1, tka_r2, tka_r3, etc.) are the names used in assessments and in the labeling guide.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

---

## Limitations

<<<<<<< HEAD
- **Synthetic data and policies.** Nothing here says anything about a real payer or clinical outcome.
- **Narrow coverage.** 8 procedure groups; one Medicare policy (lumbar MRI, region JK).
- **Small, internal evaluations.** 22 own and 39 blind retrieval questions; 21 blind "not covered" questions; 35 labeled claims, labeled by teammates with feedback from the rules owner.
- **Missing clinical values** in the 530 generated claims; clinical rules are tested on the designed claims and in `test_rules.py`.
- **The LLM "not covered" check over-flags** about a third of answerable blind questions.
- **The commercial lumbar surgery-candidate rule is switched off**, which the independent evaluation identified as the main gap.
- **Simulated submission.** Real PA uses the X12 278 transaction; the real route would be Da Vinci PAS (FHIR).
- **No authentication or audit trail** in the app.
=======
### Known limitations
- **Medicare coverage is narrow:** Only lumbar MRI in region JK has a Medicare policy. Every other Medicare request is NOT_ASSESSED and goes to a person. Local Coverage Determinations (LCDs) are region-specific; a full system would need many region-specific policies.
- **Limited procedure coverage:** Only 8 procedure groups. A production system would cover 50+ procedures.
- **Synthetic data:** All patients, claims, policies and rules are synthetic for educational use. No real medical or payer data.
- **No real submission:** The "submit" button is simulated. No real payer integration, no status tracking.
- **Groq-only LLM:** Letter drafting uses Groq (openai/gpt-oss-120b, free tier). Production would need a licensed provider.
- **No authentication:** The app has no login or audit trail. Production would need HIPAA compliance (encryption, access logs, audit trail).
- **Clinical values of the older claims are empty in the final data.** All 35 sampled claims for the independent evaluation had none, so most labels test whether missing facts lead to a request for documents, plus the weeks, red-flag and payer rules. The clinical rules are tested on the 74 designed claims and in `test_rules.py`.
- **The independent evaluation is internal and small:** the labelers are teammates, not outside experts; they received two rounds of feedback on policy misreadings from the owner of the rules; the agent was never run on the claims before labeling.
- **The commercial lumbar surgery-candidate criterion** (`lumbar_r2`) is written but switched off, so the agent does not check it yet. The independent evaluation found this gap (four of its five disagreements); switching the rule on is the fix. **The independent evaluation found this gap:** four of its five disagreements are lumbar claims where the policy needs a surgery-candidate fact that is empty.
- **I did not build** the appeal-draft step (Day 1, step 7) or a real claims server (MCP server 1).

### Next steps for production
1. **Obtain real policies** from payers and encode them in YAML.
2. **Replace the simulated submission** (MCP server 3) with a real payer interface (Da Vinci PAS over FHIR, X12 278), and build MCP server 1 for claims data.
3. **Add authentication, encryption and audit logging** (HIPAA).
4. **Expand rule coverage** (50+ procedures, Medicare LCDs, edge cases).
5. **Integrate with EHR/billing systems** to fetch real claims.
6. **User research** with providers and payers to refine the UI and routing logic.
7. **A/B test** the system against manual review to measure time and accuracy gains.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

---

## Team contributions

<<<<<<< HEAD
### Nancy Taswala – Data engineering
- Generated the synthetic data: 100 patients and 530 claims across all procedure groups and office visits (`scripts/` generators)
- Snowflake schema and dbt models for the warehouse; local DuckDB build from the CSV files (`src/setup_duckdb.py`)
- Data for the rules: the `place_of_service` column, the `CLAIM_CLINICAL` table (28 procedure-specific fields), 211 claims for the six new procedure groups, the `surgical_candidate` backfill for 131 commercial lumbar MRI claims (in earlier versions of the data; the final clinical file does not carry the values of the generated claims), and Medicare claims outside region JK for the no-policy path
- Data fixes found in testing: procedure codes stored as text (so E0601 and G0399 are valid) and duplicated batches removed
- Labeled 18 claims for the independent evaluation from the policy text

### Yashasvi Nagar – Policy retrieval, letters and app
- Wrote the 8 synthetic policies; section chunking, embeddings, FAISS and reranker; retrieval evaluation on own and blind questions
- `retrieve_policy()` with payer/region filtering and a `reason` field; the citation checker for the rules
- "Not covered" detection: reranker threshold (a negative result) and LLM answerability check
- Letter drafting with 10 automated checks and template fallback; letter evaluation across all 8 procedure groups
- MCP server 2 (policy retrieval), version-tolerant with a fallback server
- The Streamlit app (claim selector, Data / Policy / Assessment / Summary tabs, theme, logo) and the PDF report
- Integration checks: diagnosed the result-key rename that broke the app, the CPAP code stored as a number, and the designed and already-seen claims in the labeling sheet; completed the procedures table to 17 codes; restored the `.gitignore` protections
- Full account: `docs/vector_db_choice.md`

### Avadhanam Vinaya Rekha – Agent, rules and evaluation
- Designed the 7-step agentic loop and the rule that the agent assesses and a person decides; set the wording and the automated check that enforces it
- Rules engine for 8 procedure groups (26 rules) with policy citations, labeled team assumptions, missing-value handling and the knee gray zone
- LangGraph agent (7 timed steps), tools adapter, MCP server 3 (simulated submission) and fallback server, credit guard for LLM letters
- Cross-checked the rules against the team's data and policies (found a wrong lumbar MRI code); rewrote a rule that the citation checker showed did not match its policy; restored the result keys after a rename broke the app, and added tests that fail if a shared key changes
- Automated test suites, pre-demo check, data checks and the 74 designed claims
- Evaluation tools (labeling sheet and guide, split and merge, scoring with a lock, timing), the independent evaluation process, the scoring and the adjudication
- Full account, with decisions and the problems found and fixed: [`docs/rekha_agent_rules_evaluation.md`](docs/rekha_agent_rules_evaluation.md)
=======
### "No policy for payer/region"
The only Medicare policy is lumbar MRI in region JK; all other Medicare requests, and procedures outside the library, are NOT_ASSESSED and go to a person. Add policies in `data/raw/policies/` and re-run `python src/rag/rag_pipeline.py build`.

### App won't start (Streamlit error)
Verify the database was built:
```bash
python src/setup_duckdb.py
```
Check that `priorauth.duckdb` exists in the project root.

### Letter won't draft / "API key missing"
Template letters work without an API key. For Groq letters, add `GROQ_API_KEY` to `.env`:
```
GROQ_API_KEY=your_key_here
```
Restart the app. Check `logs/` for errors.

### Tests fail: "field X is None"
The test data may be missing a clinical field. Re-run the data setup, then the data report:
```bash
python src/setup_duckdb.py
python check_new_data.py
python test_evaluate_claim.py
```

### The database is "not a valid DuckDB file" or looks out of date
Delete `priorauth.duckdb` and rebuild it: `python src/setup_duckdb.py`. The database is not stored in git; rebuild it after every change to the CSV files.

### MCP server tests fail
Ensure `PA_MCP=1` is set if testing MCP mode:
```bash
PA_MCP=1 python src/mcp_servers/test_policy_server.py --mcp
```
`mcp` 2.x renamed `FastMCP` to `MCPServer` (`mcp.server.mcpserver.MCPServer`); the servers try both and fall back to `mini_mcp.py`. After `pip install mcp`, if pip reports "httpcore requires h11<0.15", run `python -m pip install -U httpcore httpx` and then `python -m pip check`.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9

---

## References

<<<<<<< HEAD
- Awan & Raza (2026). *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding.* arXiv:2603.29366.
- American Medical Association. Prior Authorization Physician Survey. https://www.ama-assn.org
- HL7 Da Vinci Prior Authorization Support (PAS). https://www.hl7.org/fhir/us/davinci-pas/
- LangGraph: https://langchain-ai.github.io/langgraph/ · Model Context Protocol: https://modelcontextprotocol.io/
- FAISS: https://faiss.ai/ · Sentence Transformers: https://www.sbert.net/ · Streamlit: https://docs.streamlit.io/
=======
- **Awan, M. S., & Raza, M.** (2026). *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding*. arXiv:2603.29366
- **American Medical Association.** (2023). 2023 Prior Authorization Physician Survey. https://www.ama-assn.org
- **LangGraph Documentation.** https://langchain-ai.github.io/langgraph/
- **Streamlit Documentation.** https://docs.streamlit.io/
- **FAISS Documentation.** https://faiss.ai/
- **Sentence Transformers.** https://www.sbert.net/
- [HL7 Da Vinci Prior Authorization Support](https://www.hl7.org/fhir/us/davinci-pas/)

---

## Team contributions

### Nancy Taswala - Data Engineering
- Built DuckDB local warehouse with PATIENTS, CLAIMS, CLAIM_CLINICAL, POLICIES, PROCEDURES tables
- 100 synthetic patients with demographic distribution
- 530 production lumbar MRI claims with complete clinical data (28 fields per claim)
- 74 designed test cases: 22 knee replacement, 36 epidural injection, 16 CPAP (each tests specific rules)
- 17 procedure codes across all procedure groups
- Data quality validation and git management

### Yashasvi Nagar - Policy Retrieval & RAG
- 8 synthetic policies written (1,200+ lines) covering all procedure groups
- 46 policy chunks optimized for retrieval and embedding
- Sentence-transformers embeddings + FAISS indexing + cross-encoder reranking
- Policy retrieval accuracy: 85% at top-3 (blind questions)
- Letter drafting with 10 automated checks: 100% pass rate on 81 template + Groq letters
- "Not covered by policy" detection: LLM method achieves 100% recall on blind set
- MCP server 2 (policy retrieval) implementation

### Rekha (Avadhanam Vinaya) - Agent, rules and evaluation
- Designed the 7-step agentic loop and the rule that the agent assesses and a person decides
- Rules engine for 8 procedure groups (15 codes, 26 rules) with policy citations and labeled team assumptions; a missing value asks for documents; cases that need a clinical judgment go to a person
- LangGraph agent (7 timed steps, 7.0 ms median), tools adapter, MCP server 3 with a fallback server, and the credit guard for AI letters
- Cross-checked the rules against the team's data and policies and reported the problems found
- 352 automated checks, a pre-demo check, data checks and 74 designed test claims
- Evaluation tools and the independent evaluation process: teammates label and cross-review, the labels are locked, scoring is mechanical

---

**Last updated:** November 30, 2026  
**License:** Educational use only  
**Questions?** Open an issue on GitHub or contact the team.
>>>>>>> a07632d47530ef83527dba2f8686716a3ef35ec9
