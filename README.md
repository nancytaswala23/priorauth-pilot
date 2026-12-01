# PriorAuthPilot

**Checks a prior authorization request against the payer's policy before it is submitted.**

PriorAuthPilot combines patient and claim data, retrieval of the applicable insurance policy, and deterministic rules to produce an auditable assessment of a prior authorization (PA) request: whether it meets the policy's criteria, which policy text each check is based on, and what should happen next. Where appropriate, it drafts the request letter and checks it automatically.

> **All data and policies in this project are synthetic.** The system assesses requests and recommends a next step; a person makes the final decision. Not for clinical or billing use.

**Team:** Nancy Taswala (data engineering) Â· Yashasvi Nagar (policy retrieval, letters, app) Â· Avadhanam Vinaya Rekha (agent, rules, evaluation)
**Course:** DAMG 6300, Northeastern University, Fall 2026

## Contents
- [The problem](#the-problem)
- [What the system does](#what-the-system-does)
- [Architecture](#architecture)
- [Setup guide](#setup-guide)
- [Using the app](#using-the-app)
- [Command reference](#command-reference)
- [Results](#results)
- [Project structure](#project-structure)
- [Data and policies](#data-and-policies)
- [Limitations](#limitations)
- [Team contributions](#team-contributions)
- [References](#references)

---

## The problem

Before certain treatments, a provider must get the insurer's permission: prior authorization. Staff read long policy documents, compare them with the patient's record and write a request letter. Physician surveys by the American Medical Association report many staff hours per week spent on prior authorization and widespread care delays. Coverage criteria are fragmented: Medicare rules vary by region (Local Coverage Determinations, by Medicare Administrative Contractor), and every commercial insurer publishes its own policies in its own format.

The project builds on *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding* (Awan & Raza, 2026). The paper found that LLMs write clinically strong PA letters but miss administrative elements and payer-specific criteria, and it recommends a hybrid system: retrieve payer criteria, fill administrative details deterministically, and route unclear cases to a person. PriorAuthPilot implements that scaffolding.

---

## What the system does

For one claim, the system:

1. **Reads the claim and patient:** procedure, diagnosis, treatment history, red flags, insurer, state, place of service and procedure-specific clinical values.
2. **Finds the policy that applies**, filtered by payer, procedure code and the patient's Medicare region. If no policy exists for the payer or region, it returns none rather than another region's rules.
3. **Checks deterministic rules** (26 rules for 8 procedure groups), each citing the policy section it comes from. A missing fact is "not documented", not "failed".
4. **Produces an assessment and a next step:**

| Assessment | Meaning |
|---|---|
| `MEETS_CRITERIA` | Every rule that can be checked is met |
| `NEEDS_DOCS` | A fact the rules need is not documented |
| `DOES_NOT_MEET_CRITERIA` | At least one policy rule is clearly not met |
| `NOT_ASSESSED` | No policy applies (office visits; no policy for the payer or region), or the policy needs a person's clinical judgment (shown as "Needs a person's judgment") |

| Routing | Next step |
|---|---|
| `READY_TO_SUBMIT` | Ready to submit to the insurer; a person makes the final decision |
| `REQUEST_DOCUMENTATION` | Ask the provider for the missing documentation |
| `HUMAN_REVIEW` | A staff member reviews before anything is submitted (every `NOT_ASSESSED` goes here) |

5. **Adds administrative elements** the paper found missing: billing code, place of service, authorization duration and follow-up plan (the last two are labeled team assumptions, because no policy states them).
6. **Drafts a prior authorization request letter** for `MEETS_CRITERIA` and `NEEDS_DOCS`, using only facts from the claim and the cited policy text, and runs **10 automated checks** on it. The free template letter is the default; an LLM (Groq) can rewrite it on request, and its letter is used only if it passes every check.
7. **Answers questions about the policy**, and says when the policy does **not** cover a question instead of returning the closest section.
8. **Generates a PDF report** (including the letter) and offers a **simulated** submission that a person must trigger.

The words "approved", "denied" and "rejected" never appear in the app, the letters or the assessment output; an automated check enforces it.

---

## Architecture

```
CSV data â”€â”€â–º DuckDB â”€â”€â–º 1. Ingest claim
                           â”‚
                           â–¼
                        2. Retrieve policy  (8 synthetic policies, 46 sections;
                           â”‚                  MiniLM embeddings + FAISS + cross-encoder reranker;
                           â”‚                  filter by payer, procedure, Medicare region)
                           â”œâ”€â”€ no policy â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â–º 7. Route â†’ HUMAN_REVIEW
                           â–¼
                        3. Evaluate rules   (config/criteria_rules.yaml, each rule cites a section)
                           â–¼
                        4. Decide           (assessment + plain-language reason)
                           â–¼
                        5. Draft letter     (MEETS_CRITERIA / NEEDS_DOCS only; template by default)
                           â–¼
                        6. Check letter     (10 automated checks)
                           â–¼
                        7. Route            (READY_TO_SUBMIT / REQUEST_DOCUMENTATION / HUMAN_REVIEW)
```

The seven steps run as a **LangGraph** graph (`run_agent(claim_id)`), with an identical plain Python runner; every step is timed. Tools are reached through one adapter: direct Python calls by default, or **MCP** servers over stdio when `PA_MCP=1`, with identical answers. The agent drafts with the free template unless an LLM provider is passed explicitly.

| Layer | Technology |
|---|---|
| Data | CSV â†’ local DuckDB; Snowflake schema and dbt models |
| Policy chunking | Split at each policy's section headings; sections over 180 words split into overlapping windows |
| Embeddings | sentence-transformers `all-MiniLM-L6-v2` (384 dimensions) |
| Vector search | FAISS `IndexFlatIP` (exact cosine similarity) |
| Reranking | Cross-encoder `ms-marco-MiniLM-L-6-v2` |
| "Not covered" detection | LLM answerability check (Groq); reranker-score threshold as fallback |
| Rules | Python + YAML; three results per rule (met, not met, not documented); every rule labeled by its basis |
| Agent | LangGraph, 7 timed steps |
| Letters | Python templates; optional Groq `openai/gpt-oss-120b`; 10 rule-based checks |
| MCP | `mcp` 2.x over stdio, with a built-in fallback server |
| App and report | Streamlit; ReportLab (PDF) |

**Built:** data layer, policy retrieval, rules, LangGraph agent, letter drafting and checks, "not covered" detection, MCP server 2 (policy retrieval) and server 3 (simulated submission), Streamlit app, PDF report, evaluation tools.

---

## Setup guide

### Prerequisites
- **Python 3.10 or newer** (tested with 3.13)
- Git
- Optional: a free Groq API key (template letters work without one)

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/nancytaswala23/priorauth-pilot.git
cd priorauth-pilot
python -m venv .venv
```

Activate it in every new terminal:

```powershell
.venv\Scripts\Activate.ps1          # Windows PowerShell
```
```bash
source .venv/bin/activate           # macOS / Linux
```

Name the folder `.venv` (with the dot): that is the name `.gitignore` excludes.

### 2. Install dependencies

```bash
python -m pip install -r requirements.txt
```

The first retrieval run downloads the embedding and reranker models (about 180 MB).

### 3. Build the database

```bash
python src/setup_duckdb.py
```

Expected: `Patients: 100`, `Claims: 604`, `Claim_clinical: 604`, `Policies: 14`, `Procedures: 17`. The database file (`priorauth.duckdb`) is built from the CSV files on each computer, is not stored in git, and must be rebuilt after any change to the CSV files.

### 4. (Optional) Enable the LLM

Create a file named `.env` in the project root:

```
LLM_PROVIDER=groq
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-120b
ABSTAIN_METHOD=llm
```

`LLM_PROVIDER` enables LLM letter rewriting; `ABSTAIN_METHOD=llm` enables the LLM "not covered" check. **`.env` is in `.gitignore`: never commit it or share your key.** Each person uses their own key. Add files to git by name (not `git add .`) and check `git status` before every commit.

### 5. Verify

```bash
python preflight_check.py
```

Runs about 100 checks (data, retrieval, rules, agent, app wiring, wording, test suites). Stop the app first: it locks the database file.

---

## Using the app

```bash
python -m streamlit run app.py
```

Open the address shown in the terminal (normally http://localhost:8501).

- **Sidebar:** select a claim (the app opens on C10001). The toggle *Only procedures in our policy library* hides claims such as office visits.
- **Data tab:** patient and claim details.
- **Policy tab:** the matching policy (payer, procedure, policy region, patient region) and its sections. Type a question to run the live search (top 3 sections with reranker scores). If the policy does not answer the question, an amber "Not covered by this policy" card appears above the closest sections.
- **Assessment tab:** click *Run assessment*. Each rule shows PASS / FAIL / MISSING with its plain-language description, what the agent saw and the policy text it is based on; gray-zone cases show "Needs a person's judgment". Also: time per step, and *Submit (simulated)* (a person types their name; no real payer is contacted).
- **Summary tab:** next step, administrative elements, the policy used, the template letter with its 10 checks (for `MEETS_CRITERIA` and `NEEDS_DOCS`), an optional *Rewrite with LLM* button (uses free-tier tokens) and *Download report (PDF)*.

| Example claim | Expected |
|---|---|
| C10001 (commercial lumbar MRI, 3 weeks of treatment, no red flag) | `DOES_NOT_MEET_CRITERIA` â†’ human review, no letter |
| C10286 (lumbar MRI with a red flag) | `MEETS_CRITERIA` through the red-flag exception |
| C10203 (Medicare lumbar MRI, region JK) | Medicare policy for region JK is used |
| C10000 (office visit) | `NOT_ASSESSED`, "may not require prior authorization" |
| C10532 (total knee arthroplasty) / C10646 (CPAP) | `MEETS_CRITERIA`, letter passes 10/10 checks |

---

## Command reference

On macOS or Linux, use `python3` if `python` is not found. To guarantee no LLM calls, set `LLM_PROVIDER=none` first (PowerShell: `$env:LLM_PROVIDER="none"`).

### Agent and rules
```bash
python src/agent/agent_graph.py C10001                  # assess one claim, with time per step
```

### Policy retrieval (`src/rag/rag_pipeline.py`, `src/rag/retrieve_policy.py`)
```bash
python src/rag/rag_pipeline.py build                    # chunk, embed and save the index
python src/rag/rag_pipeline.py demo                     # example questions
python src/rag/rag_pipeline.py compare                  # all retrieval methods on own and blind questions
python src/rag/rag_pipeline.py query "what documents are required" --payer Medicare --state MA
python src/rag/rag_pipeline.py check-data               # do the claims find their policy?
python src/rag/rag_pipeline.py verify-citations         # every rule cites a real policy section
python src/rag/rag_pipeline.py export-metadata          # CSV for the POLICIES table
python src/rag/rag_pipeline.py calibrate-abstain        # "not covered" threshold (calibration set only)
python src/rag/rag_pipeline.py eval-abstain             # threshold, blind questions (once)
python src/rag/rag_pipeline.py calibrate-abstain-llm    # LLM check, calibration set
python src/rag/rag_pipeline.py eval-abstain-llm --sleep 15   # LLM check, blind questions (uses free-tier tokens)
python src/rag/retrieve_policy.py 72149 SampleCommercial CA  # one claim's policy, with the reason
```

### Letters (`src/rag/letter.py`, `src/rag/eval_letters.py`)
```bash
python src/rag/letter.py sample                                              # draft and check a sample letter
python src/rag/eval_letters.py --provider template --limit 300 --per-procedure 10
python src/rag/eval_letters.py --groups "knee replacement,lumbar ESI,CPAP" --per-procedure 3 --sleep 15   # Groq
```
Results are written to `analysis/letter_eval.txt` and `.csv` (rename them to keep more than one run).

### Tests and checks
```bash
python preflight_check.py                               # whole-project check (stop the app first)
python test_rules.py                                    # rules for all 8 procedure groups
python test_evaluate_claim.py                           # result shape and test cases
python test_agent_graph.py --mcp                        # agent graph, credit guard, MCP round trip
python test_evaluation_tools.py                         # labeling, scoring, lock, timing tools
python src/mcp_servers/test_policy_server.py --mcp      # MCP server 2 over stdio
python src/mcp_servers/test_submission_server.py        # MCP server 3
python check_new_data.py --designed                     # the 74 designed claims behave as designed
```
None of the tests calls an LLM or changes the database.

### Evaluation tools (`src/agent/eval_tools.py`)
```bash
python src/agent/eval_tools.py sheet                    # labeling sheet (never runs the agent)
python src/agent/eval_tools.py guide                    # instructions for labelers
python src/agent/eval_tools.py score analysis/labeled_test_set.csv --save --lock
python src/agent/eval_tools.py latency --save           # time per step and per assessment
```

---

## Results

All numbers come from runs in this repository; each table names its results file.

### Policy retrieval

Own questions: 22, written by the team. Blind questions: 39 answerable ones out of 50, written without access to the policy files, with the answer key fixed before the run.

| Method | Own, correct at #1 (22) | Blind, correct at #1 (39) | Blind, in top 3 (39) |
|---|---|---|---|
| Keyword (TF-IDF) | 14 (64%) | 16 (41%) | 30 (77%) |
| Embeddings (FAISS) | 15 (68%) | 23 (59%) | 34 (87%) |
| **Embeddings + reranker (default)** | **18 (82%)** | **22 (56%)** | **33 (85%)** |

Our own questions overstated accuracy, and the reranker's advantage did not carry over to blind questions. It stayed the default because it was chosen before the blind test. Details: `docs/vector_db_choice.md`.

### "Not covered by policy" detection

Both methods were calibrated on a separate set (22 covered + 10 not-covered questions) and evaluated once on blind questions. Set 2 was written after the methods were fixed.

| Method | Blind covered answered (39) | Not covered caught, set 1 (11) | Not covered caught, set 2 (10) |
|---|---|---|---|
| Reranker score threshold | 39 (100%) | 1 (9%) | not tested |
| **LLM answerability check** | 25 (64%) | **11 (100%)** | **10 (100%)** |

The LLM check catches every uncovered question but wrongly flags 14 of 39 answerable ones, mostly questions that require applying a criterion to a situation. Flagged questions still show the closest sections with a warning. Results: `analysis/abstain_eval.txt`, `analysis/abstain_llm_eval.txt`.

### Letters

| Run | Letters | Passing all 10 checks | Procedure groups | Median time per letter |
|---|---|---|---|---|
| Template | 81 | 81 (100%) | 8 (all) | under 0.01 s |
| Groq `openai/gpt-oss-120b` | 16 | 16 (100%), all accepted | 6 | 2.9 s |

The 10 checks: billing code present, place of service present, a real authorization period present, follow-up plan present, citations actually retrieved, no number absent from the input, no approve/deny wording, team assumptions labeled, policy sections cited, documentation requirements complete. Before `place_of_service` existed in the data, 0 of 20 Groq letters were accepted. A local 8B model (Ollama) dropped assumption labels and part of the documentation requirement; the checks caught it. Total knee arthroplasty, lumbar injection and CPAP letters were tested on the 74 designed claims (a regression test, not an independent evaluation). Results: `analysis/letter_eval.txt`, `analysis/letter_eval_new_groups.txt`, `analysis/letter_eval_groq.txt`.

### Rules, agent and system checks

| Check | Result |
|---|---|
| Rules | 26 for 8 procedure groups and 15 codes (25 in use; the commercial lumbar surgery-candidate rule is written but switched off). Basis: 9 stated by the policy, 9 code mappings, 8 team assumptions (age 18) |
| Automated test suites | All pass (rules, result shape, agent graph and MCP, submission server, evaluation tools); `preflight_check.py` reports 0 failures |
| Designed claims (`check_new_data.py --designed`) | 74 of 74 behave as designed |
| Lumbar MRI claims that find their policy (`check-data`) | 205 / 205 |
| Rule citations (`verify-citations`) | All resolve (0 missing) |
| Medicare claims for procedures without a Medicare policy | 69 of 69 correctly find no policy |
| Time per assessment (`eval_tools.py latency`, 490 claims, template letters, direct calls) | median 7.0 ms per claim once the system is loaded (`analysis/latency_report.txt`); one command-line run takes about 0.3 to 0.6 s because it also starts Python, opens the database and loads the search models |
| Time per assessment in the letter evaluation (opens the database for every claim) | about 0.05 s |

### Independent evaluation

35 claims, excluding the designed claims and claims a labeler had already seen agent output for, were labeled from the policy text before the agent was run on them: 18 by Nancy and 17 by Yashasvi. Each labeler's rows were reviewed by the other, and the reviewer's name is recorded in the files. The rules owner did not label; she checked the labels against the policy text and sent two rounds of feedback on misreadings, which is a limit on independence, and every correction is recorded in the files. The labels were then locked (`analysis/*.lock`) and scored.

| Measure | First-pass labels | Final labels (reported) |
|---|---|---|
| Decision correct | 28 of 35 (80%) | **30 of 35 (86%)** |
| Next step correct | 28 of 35 (80%) | **30 of 35 (86%)** |
| Failed rules correct | 28 of 35 (80%) | 35 of 35 (100%) |

12 of the 35 claims have no policy (all 12 correct); on the 23 claims with a policy, the agent matches 18 (78%). Four of the five disagreements are commercial lumbar MRI claims where the policy also needs a surgery-candidate fact that is empty: **a real gap the evaluation found** (that rule is switched off). The fifth (C10382) is proposed as a label error; the adjudication is recorded in `adjudication.md` and awaits confirmation by the labeler and reviewer. Results: `analysis/evaluation_first_pass.txt`, `analysis/evaluation_corrected.txt`.

**Read with care:** the labelers are teammates who received feedback from the rules owner, the sample is small, and the sampled claims have no clinical values, so this mainly tests missing-fact handling, treatment weeks, red flags and payer/region rules.

---

## Project structure

```
priorauth-pilot/
â”œâ”€â”€ app.py                         # Streamlit app
â”œâ”€â”€ app_panels/                    # ui.py (shared components), policy_panel.py, report_pdf.py
â”œâ”€â”€ assets/                        # logo
â”œâ”€â”€ .streamlit/config.toml         # app theme
â”œâ”€â”€ config/
â”‚   â”œâ”€â”€ criteria_rules.yaml        # the 26 rules
â”‚   â”œâ”€â”€ chunking_strategy.yaml     # policy files and chunking settings
â”‚   â”œâ”€â”€ state_jurisdiction.yaml    # state â†’ Medicare region
â”‚   â””â”€â”€ *.yaml                     # blind and calibration question sets, "not covered" threshold
â”œâ”€â”€ data/
â”‚   â”œâ”€â”€ patients_sample.csv, claims_sample.csv, claim_clinical_sample.csv
â”‚   â”œâ”€â”€ procedures_sample.csv, policies_sample.csv
â”‚   â””â”€â”€ raw/policies/              # 8 synthetic policy documents
â”œâ”€â”€ src/
â”‚   â”œâ”€â”€ setup_duckdb.py            # builds priorauth.duckdb from the CSVs
â”‚   â”œâ”€â”€ rag/                       # rag_pipeline.py, retrieve_policy.py, letter.py, eval_letters.py
â”‚   â”œâ”€â”€ agent/                     # evaluate_claim.py, agent_graph.py, agent_tools.py, llm_guard.py, eval_tools.py
â”‚   â”œâ”€â”€ mcp_servers/               # policy_server.py (2), submission_server.py + submission_core.py (3), mini_mcp.py, tests
â”‚   â””â”€â”€ ui/data_panel.py           # DuckDB helpers
â”œâ”€â”€ scripts/                       # data generators, apply_designed_cases.py
â”œâ”€â”€ analysis/                      # results files, designed_cases.csv, adjudication.md, label locks
â”œâ”€â”€ docs/                          # vector_db_choice.md, mcp_design.md, day1_decision.md, rekha_agent_rules_evaluation.md
â”œâ”€â”€ preflight_check.py             # whole-project check
â”œâ”€â”€ check_new_data.py              # data report and designed-claims check
â”œâ”€â”€ test_*.py                      # test suites
â””â”€â”€ requirements.txt
```

---

## Data and policies

### Data
- **Patients:** 100 synthetic patients (P1000â€“P1099), ages 18â€“84, insured by `SampleCommercial` or Medicare.
- **Claims:** 604. 530 generated claims (C10000â€“C10529) across all procedure groups and office visits, plus 74 designed claims for total knee arthroplasty, lumbar injection and CPAP (half meet the criteria, half fail exactly one rule; set by `scripts/apply_designed_cases.py`).
- **Clinical data:** one row per claim with procedure-specific fields. The designed claims have explicit values; the clinical values of the 530 generated claims are empty in the final data.
- **Procedures:** 17 codes: the 15 policy-library codes and two office-visit codes.

### Policies
Eight synthetic policies, written by the team in their own words. Real payer policies are copyrighted and contain AMA-licensed CPT content, so none was copied.

| Policy | Payer | Procedure codes | Region |
|---|---|---|---|
| Lumbar spine MRI (LCD-style) | Medicare | 72148, 72149, 72158 | JK |
| Lumbar spine MRI | SampleCommercial | 72148, 72149, 72158 | national |
| Cervical spine MRI | SampleCommercial | 72141 | national |
| Knee MRI | SampleCommercial | 73721 | national |
| Brain MRI | SampleCommercial | 70551, 70553 | national |
| Lumbar epidural steroid injection | SampleCommercial | 62323, 64483 | national |
| Total knee arthroplasty | SampleCommercial | 27447 | national |
| Sleep apnea testing and CPAP | SampleCommercial | 95806, G0399, 95810, 95811, E0601 | national |

`SampleCommercial` is a fictional payer. The only Medicare policy is lumbar MRI in region JK (CT, ME, MA, NH, RI, VT, NY); every other Medicare request finds no policy and goes to a person. The policies are split into 46 sections; each rule cites one by its ID (for example `commercial_lumbar_mri::medical_necessity_criteria`).

---

## Limitations

- **Synthetic data and policies.** Nothing here says anything about a real payer or clinical outcome.
- **Narrow coverage.** 8 procedure groups; one Medicare policy (lumbar MRI, region JK).
- **Small, internal evaluations.** 22 own and 39 blind retrieval questions; 21 blind "not covered" questions; 35 labeled claims, labeled by teammates with feedback from the rules owner.
- **Missing clinical values** in the 530 generated claims; clinical rules are tested on the designed claims and in `test_rules.py`.
- **The LLM "not covered" check over-flags** about a third of answerable blind questions.
- **The commercial lumbar surgery-candidate rule is switched off**, which the independent evaluation identified as the main gap.
- **Simulated submission.** Real PA uses the X12 278 transaction; the real route would be Da Vinci PAS (FHIR).
- **No authentication or audit trail** in the app.

---

## Team contributions

### Nancy Taswala â€“ Data engineering
- Generated the synthetic data: 100 patients and 530 claims across all procedure groups and office visits (`scripts/` generators)
- Snowflake schema and dbt models for the warehouse; local DuckDB build from the CSV files (`src/setup_duckdb.py`)
- Data for the rules: the `place_of_service` column, the `CLAIM_CLINICAL` table (28 procedure-specific fields), 211 claims for the six new procedure groups, the `surgical_candidate` backfill for 131 commercial lumbar MRI claims (in earlier versions of the data; the final clinical file does not carry the values of the generated claims), and Medicare claims outside region JK for the no-policy path
- Data fixes found in testing: procedure codes stored as text (so E0601 and G0399 are valid) and duplicated batches removed
- Labeled 18 claims for the independent evaluation from the policy text

### Yashasvi Nagar â€“ Policy retrieval, letters and app
- Wrote the 8 synthetic policies; section chunking, embeddings, FAISS and reranker; retrieval evaluation on own and blind questions
- `retrieve_policy()` with payer/region filtering and a `reason` field; the citation checker for the rules
- "Not covered" detection: reranker threshold (a negative result) and LLM answerability check
- Letter drafting with 10 automated checks and template fallback; letter evaluation across all 8 procedure groups
- MCP server 2 (policy retrieval), version-tolerant with a fallback server
- The Streamlit app (claim selector, Data / Policy / Assessment / Summary tabs, theme, logo) and the PDF report
- Integration checks: diagnosed the result-key rename that broke the app, the CPAP code stored as a number, and the designed and already-seen claims in the labeling sheet; completed the procedures table to 17 codes; restored the `.gitignore` protections
- Full account: `docs/vector_db_choice.md`

### Avadhanam Vinaya Rekha â€“ Agent, rules and evaluation
- Designed the 7-step agentic loop and the rule that the agent assesses and a person decides; set the wording and the automated check that enforces it
- Rules engine for 8 procedure groups (26 rules) with policy citations, labeled team assumptions, missing-value handling and the knee gray zone
- LangGraph agent (7 timed steps), tools adapter, MCP server 3 (simulated submission) and fallback server, credit guard for LLM letters
- Cross-checked the rules against the team's data and policies (found a wrong lumbar MRI code); rewrote a rule that the citation checker showed did not match its policy; restored the result keys after a rename broke the app, and added tests that fail if a shared key changes
- Automated test suites, pre-demo check, data checks and the 74 designed claims
- Evaluation tools (labeling sheet and guide, split and merge, scoring with a lock, timing), the independent evaluation process, the scoring and the adjudication
- Full account, with decisions and the problems found and fixed: [`docs/rekha_agent_rules_evaluation.md`](docs/rekha_agent_rules_evaluation.md)

---

## References

- Awan & Raza (2026). *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding.* arXiv:2603.29366.
- American Medical Association. Prior Authorization Physician Survey. https://www.ama-assn.org
- HL7 Da Vinci Prior Authorization Support (PAS). https://www.hl7.org/fhir/us/davinci-pas/
- LangGraph: https://langchain-ai.github.io/langgraph/ Â· Model Context Protocol: https://modelcontextprotocol.io/
- FAISS: https://faiss.ai/ Â· Sentence Transformers: https://www.sbert.net/ Â· Streamlit: https://docs.streamlit.io/

