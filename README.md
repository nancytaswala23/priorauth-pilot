# PriorAuthPilot

**Checks a prior authorization request against the payer's policy before it is submitted.**

PriorAuthPilot combines patient and claim data, retrieval of the applicable insurance policy, and deterministic rules to produce an auditable assessment of a prior authorization (PA) request: whether it meets the policy's criteria, which policy text each check is based on, and what should happen next.

> **All data and policies in this project are synthetic.** The system *assesses* requests and recommends a next step; a person makes the final decision. Not for clinical or billing use.

**Team:** Nancy Taswala (data engineering) · Yashasvi Nagar (policy retrieval / RAG) · Avadhanam Vinaya Rekha (agent and rules)
**Course:** DAMG 6300, Northeastern University

---

## Contents

1. [The problem](#the-problem)
2. [What the system does](#what-the-system-does)
3. [Architecture](#architecture)
4. [Setup guide](#setup-guide)
5. [How to run the project](#how-to-run-the-project)
6. [Using the app](#using-the-app)
7. [Command reference](#command-reference)
8. [Results](#results)
9. [Project structure](#project-structure)
10. [Data and policies](#data-and-policies)
11. [Limitations and next steps](#limitations-and-next-steps)
12. [Troubleshooting](#troubleshooting)
13. [References](#references)

---

## The problem

Before certain treatments, a provider must get the insurer's permission: prior authorization. It is high-volume and slow. As cited in Awan & Raza (2026), from the 2023 AMA Prior Authorization Physician Survey:

- U.S. physicians submit **100 million+** PA requests a year
- Physicians spend about **14 hours a week** on PA documentation
- **94%** report care delays tied to prior authorization

Coverage criteria are fragmented: Medicare rules vary by region (Local Coverage Determinations, by Medicare Administrative Contractor), and every commercial insurer publishes its own policies in its own format.

Our project builds on the research paper *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding* (Awan & Raza, 2026). The paper found that LLMs write clinically strong PA letters but miss administrative elements and payer-specific criteria, and it recommends a hybrid system: retrieve payer criteria, fill administrative details deterministically, and route unclear cases to a human. PriorAuthPilot implements that scaffolding.

---

## What the system does

For one claim, the system:

1. **Reads the claim and patient** (procedure, diagnosis, treatment history, red flags, insurer, state)
2. **Finds the policy that applies**, filtered by payer, procedure code and the patient's Medicare region (MAC jurisdiction)
3. **Checks deterministic rules**, each citing the exact policy section it comes from
4. **Produces an assessment** and a recommended next step:

| Assessment | Meaning |
|---|---|
| `MEETS_CRITERIA` | The request meets the policy's criteria |
| `NEEDS_DOCS` | Documentation is missing |
| `DOES_NOT_MEET_CRITERIA` | At least one policy rule is not met |
| `NOT_ASSESSED` | No policy in our library applies (e.g. office visits, no policy for the region), or the policy needs a person's clinical judgment (shown as "Needs a person's judgment") |

| Routing | Next step |
|---|---|
| `READY_TO_SUBMIT` | Submit to the insurer; a person makes the final decision |
| `REQUEST_DOCUMENTATION` | Ask the provider for the missing information |
| `HUMAN_REVIEW` | A staff member reviews before anything is submitted |
| `NOT_ASSESSED` | Not assessed by the system |

5. **Adds administrative elements** the paper found missing: billing code, authorization duration and follow-up plan (the last two are labeled *team assumption* because no policy states them)
6. **Drafts a prior authorization letter** for `MEETS_CRITERIA` and `NEEDS_DOCS` cases, using only facts from the claim and the cited policy text, and runs **10 automated checks** on it (billing code, place of service, authorization duration, follow-up plan, valid citations, no invented numbers, no approve/deny wording, assumptions labeled, policy sections cited, documentation complete). A template letter is always available; an LLM (Groq) can rewrite it on request, and is only used if its letter passes every check.
7. **Generates a PDF report** of the assessment, including the letter
8. **Answers questions about the policy** in plain language, and says when the policy does **not** cover a question instead of returning the closest section

If no policy exists for the payer or region, the system returns nothing rather than another region's rules, and routes the case to a human.

---

## Architecture

```
 Patient & claim data        Policy retrieval              Rules agent                 Output
 (Nancy)                     (Yashasvi)                    (Rekha)
┌──────────────────┐   ┌──────────────────────────┐   ┌──────────────────────┐   ┌───────────────────┐
│ Snowflake         │   │ 8 synthetic policies     │   │ Deterministic rules  │   │ Assessment        │
│ → local DuckDB    │──▶│ 46 sections (chunks)     │──▶│ (criteria_rules.yaml)│──▶│ + routing         │
│ PATIENTS, CLAIMS, │   │ MiniLM embeddings + FAISS│   │ each rule cites a    │   │ + admin elements  │
│ POLICIES          │   │ + cross-encoder reranker │   │ policy chunk_id      │   │ + PDF report      │
└──────────────────┘   │ filter: payer, procedure,│   └──────────────────────┘   └───────────────────┘
                        │ Medicare region          │
                        └──────────────────────────┘
                                   │ no policy for payer/region → human review
```

**Built and working:** data layer (DuckDB copy of the warehouse), policy retrieval, deterministic rules, a LangGraph agent graph (`run_agent`) that times each step, letter drafting with automated checks, "not covered" detection, MCP server 2 (policy retrieval) and MCP server 3 (simulated submission and status), simulated submission in the app, Streamlit app, PDF report, evaluation and integration checks.
**Not built:** MCP server 1 (claims data), real payer submission and status tracking.

**How the agent runs:** `run_agent(claim_id)` goes ingest → retrieve policy → evaluate rules → decide → draft letter → check letter → route. It calls the Python functions directly by default; with `PA_MCP=1` it calls the MCP servers over stdio instead, with identical answers. It drafts the free template letter by default and calls an LLM only when `llm_provider` is passed explicitly. Cases where the policy needs clinical judgment (e.g. knee MRI with mechanical symptoms and moderate or severe arthritis) are routed to a person instead of decided by a rule.

### Technology

| Layer | Technology |
|---|---|
| Data warehouse | Snowflake (schema + dbt models); local DuckDB copy for the demo |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions) |
| Vector index | FAISS (`IndexFlatIP`, exact cosine similarity) |
| Reranking | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Rules | Python + YAML (`config/criteria_rules.yaml`) |
| App | Streamlit |
| PDF report | ReportLab |
| Letter drafting / "not covered" check | Template (default) or Groq `openai/gpt-oss-120b` (optional, free tier) |

---

## Setup guide

### Prerequisites

- **Python 3.10–3.13**
- **Git**
- About **1 GB** of free disk space
- **Internet on the first run**: the search models (~180 MB) are downloaded once and cached

### 1. Clone the repository

```bash
git clone https://github.com/nancytaswala23/priorauth-pilot.git
cd priorauth-pilot
```

### 2. (Recommended) Create a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install -r requirements.txt
```

### 4. Build the local database

Builds `priorauth.duckdb` from the CSV files. Safe to re-run.

```bash
python setup_duckdb.py
python add_procedures.py
```

### 5. Build the policy search index

Splits the policies into sections, creates embeddings and saves the FAISS index. The first run downloads the models.

```bash
python src/rag/rag_pipeline.py build
```

Expected output starts with: `Built index: 46 chunks from 8 policies (backend: faiss, 384-dim vectors, ...)`

### 6. (Optional) Run the pre-flight check

Stop the app first; it locks the database file.

```bash
python preflight_check.py
```

### 7. (Optional) Enable the LLM (Groq, free tier)

Without this, letters use the template and "not covered" detection uses a reranker threshold. To use the LLM, create your own free key at [console.groq.com](https://console.groq.com) and make a file named `.env` in the repo root:

```
LLM_PROVIDER=groq
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-120b
ABSTAIN_METHOD=llm
```

`.env` is in `.gitignore` — **never commit it or share your key.** Each team member uses their own key.

> On macOS/Linux, use `python3` instead of `python` if needed. On Windows, `py` also works.

---

## How to run the project

```bash
python -m streamlit run app.py
```

The app opens at **http://localhost:8501**.

To stop it, press **Ctrl+C** in the terminal.

---

## Using the app

1. **Select a claim in the sidebar.** The app opens on claim **C10001**. The toggle *Only procedures in our policy library* hides claims such as office visits.
2. **Data tab:** patient and claim details, and the patient's claim history.
3. **Policy tab:** the matching policy (payer, procedure, policy region, patient region) and its sections. Type a question to run the live search (FAISS + reranker), which returns the top 3 sections with scores. If the policy does not answer the question (e.g. costs, appeals), an amber **"Not covered by this policy"** card appears above the closest sections.
4. **Assessment tab:** click **Run assessment**. Shows the result, each rule as PASS / FAIL / MISSING with its plain-language description, what the agent saw and the policy text it is based on, a "Needs a person's judgment" note for gray-zone cases, the time per step, and **Submit (simulated)** (a person types their name; no real payer is contacted).
5. **Summary tab:** the next step, administrative elements, the policy used, **Draft letter** (shows who wrote it — template or Groq — and the 10 checks), and **Download report (PDF)**. Letters are drafted only when you click the button, so the LLM is never called automatically.

### Example cases

| Claim | Expected |
|---|---|
| **C10001** (P1000, lumbar MRI with contrast, SampleCommercial, CA, 3 weeks of treatment, no red flag) | `DOES_NOT_MEET_CRITERIA` → human review |
| A claim with `red_flag_present = true` and under 6 weeks | Passes the 6-week rule through the red-flag exception |
| A Medicare patient outside region JK (e.g. CA) | No policy for that region → human review |
| An office visit (99213 / 99214) | Not in our policy library |

---

## Command reference

### Policy retrieval (`src/rag/rag_pipeline.py`)

```bash
python src/rag/rag_pipeline.py build                    # build the index
python src/rag/rag_pipeline.py demo                     # 3 example questions
python src/rag/rag_pipeline.py query "what documents are required" --payer Medicare --state MA
python src/rag/rag_pipeline.py compare                  # compare all retrieval methods
python src/rag/rag_pipeline.py eval                     # accuracy on the test questions
python src/rag/rag_pipeline.py verify-citations         # check rules cite real policy text
python src/rag/rag_pipeline.py check-data               # check claims data against the policy library
python src/rag/rag_pipeline.py export-metadata          # CSV for the POLICIES table
python src/rag/rag_pipeline.py calibrate-abstain        # "not covered" threshold (calibration set only)
python src/rag/rag_pipeline.py eval-abstain             # evaluate the threshold once on blind questions
python src/rag/rag_pipeline.py calibrate-abstain-llm    # sanity-check the LLM "not covered" check
python src/rag/rag_pipeline.py eval-abstain-llm --sleep 15   # evaluate it once on blind questions
```

Useful options: `--payer`, `--procedure`, `--jurisdiction`, `--state`, `--backend auto|faiss|tfidf|hybrid`, `--no-rerank`.

### Policy lookup for one claim (`src/rag/retrieve_policy.py`)

```bash
python src/rag/retrieve_policy.py 72149 SampleCommercial CA
python src/rag/retrieve_policy.py 72148 Medicare MA "how many weeks of therapy are needed?"
```

### Letters (`src/rag/letter.py`, `src/rag/eval_letters.py`)

```bash
python src/rag/letter.py sample                         # draft + check a sample letter
python src/rag/eval_letters.py --provider template      # letters for many claims, no API calls
python src/rag/eval_letters.py --sleep 15               # same with the LLM from .env (uses free-tier tokens)
```

### Tests and checks

```bash
python preflight_check.py                               # every team check in one run (stop the app first)
python test_agent_graph.py                              # agent graph, credit guard, MCP adapter
python test_rules.py                                    # rules for all procedure groups, letters
python test_evaluate_claim.py                           # assessments on the plan's test cases
python src/mcp_servers/test_policy_server.py --mcp      # MCP server 2 over stdio
python src/mcp_servers/test_submission_server.py        # MCP server 3 (simulated submission)
```

All tests run without calling an LLM.

---

## Results

All numbers come from runs in this repository (`analysis/`).

### Policy retrieval

| Method | Own questions, correct at #1 (22) | Blind questions, correct at #1 (39) | Blind, correct in top 3 (39) |
|---|---|---|---|
| Keyword search (TF-IDF) | 14 (64%) | 16 (41%) | 30 (77%) |
| Embeddings (FAISS) | 15 (68%) | 23 (59%) | 34 (87%) |
| **Embeddings + reranker (default)** | **18 (82%)** | 22 (56%) | 33 (85%) |

Blind questions were written without access to the policy files; the answer key was set before running the test. Our own questions overestimated accuracy, and the reranker's advantage did not carry over to blind questions. The reranker remains the default because it was chosen before the blind test. See `docs/vector_db_choice.md`.

### System checks

| Check | Result |
|---|---|
| Lumbar MRI claims that find their policy (`check-data`) | 205 / 205 |
| Rule fields present in the data | All present |
| Rule citations that point to real policy sections (`verify-citations`) | All resolve; age rule labeled team assumption |
| Agent graph, rules and MCP tests (`test_agent_graph.py`, `test_rules.py`, MCP server tests) | Passing |
| Pre-flight check (`preflight_check.py`) | 95 pass; remaining warnings wait on `place_of_service` and new-procedure data |

---

### "Not covered by policy" detection

Both methods were calibrated on a separate set (22 covered + 10 not-covered questions written by the team) and evaluated **once** on blind questions. Set 2 was written after the methods were fixed, so it is the fairest test.

| Method | Blind covered answered (39) | Not covered caught, set 1 (11) | Not covered caught, set 2 (10, new) |
|---|---|---|---|
| Reranker score threshold | 39/39 | 1/11 | — |
| **LLM answerability check** (Groq) | 25/39 | **11/11** | **10/10** |

The reranker threshold cannot separate the two groups (their scores overlap). The LLM check catches every uncovered question but wrongly flags 14 answerable ones, mostly questions that require applying the policy's criteria to a patient's situation. Flagged questions still show the closest sections with a warning, so the app uses the LLM check. Details: `analysis/abstain_eval.txt`, `analysis/abstain_llm_eval.txt`.

### Letter drafting

On the team's synthetic data (`analysis/letter_eval.txt`, `analysis/letter_eval_groq.txt`):

| Run | Letters | Passing all 10 checks | Procedure groups | Median time per letter |
|---|---|---|---|---|
| Template | 50 | 50 (100%) | 5 | under 0.01 s |
| Groq `openai/gpt-oss-120b` | 16 | 16 (100%), all accepted | 6 | 2.9 s |

Groups covered: lumbar, cervical, knee and brain MRI, lumbar epidural injection and sleep testing, including `NEEDS_DOCS` letters. Before `place_of_service` existed in the data, 0 of 20 Groq letters were accepted. Knee replacement and CPAP are not yet covered (no qualifying claims in the data). All 69 Medicare claims for the new procedures correctly find no policy. Each assessment takes about 0.06 s.

A local 8B model (Ollama) dropped "team assumption" labels and part of the documentation requirement; the checks caught this and the template was used instead.

## Project structure

```
priorauth-pilot/
├── app.py                         # Streamlit app
├── app_panels/
│   ├── ui.py                      # shared UI components (cards, tiles, stepper)
│   ├── policy_panel.py            # Policy tab display
│   └── report_pdf.py              # PDF assessment report
├── assets/                        # logo
├── .streamlit/config.toml         # app theme
├── setup_duckdb.py                # builds priorauth.duckdb from CSVs
├── add_procedures.py              # adds the procedures table
├── preflight_check.py             # pre-demo checks
├── test_agent_graph.py            # agent graph, credit guard, MCP adapter
├── test_rules.py                  # rules for all procedure groups
├── test_evaluate_claim.py         # assessment test cases
├── requirements.txt
│
├── config/
│   ├── chunking_strategy.yaml     # policy files, sections, payers, regions, procedure codes
│   ├── criteria_rules.yaml        # deterministic rules with policy citations
│   ├── state_jurisdiction.yaml    # state → Medicare region (MAC jurisdiction)
│   ├── blind_eval_questions.yaml  # blind test questions + answer key
│   ├── blind_not_covered_v2.yaml  # new blind "not covered" questions
│   ├── abstain_calibration.yaml   # calibration questions for "not covered" detection
│   └── abstain.yaml               # chosen reranker threshold
│
├── data/
│   ├── patients_sample.csv        # synthetic patients (100)
│   ├── claims_sample.csv          # synthetic claims (313)
│   ├── processed/policies_metadata.csv
│   └── raw/policies/              # 8 synthetic policies
│
├── src/
│   ├── rag/
│   │   ├── rag_pipeline.py        # chunking, embeddings, FAISS, reranker, evaluation, checks
│   │   ├── retrieve_policy.py     # policy lookup used by the agent and the app
│   │   ├── letter.py              # letter drafting (template / Groq) + 10 automated checks
│   │   └── eval_letters.py        # letter evaluation over many claims
│   ├── agent/
│   │   ├── evaluate_claim.py      # rule evaluation and assessment
│   │   ├── agent_graph.py         # LangGraph agent (run_agent), timed steps
│   │   ├── agent_tools.py         # direct calls or MCP (PA_MCP=1); simulated submission
│   │   └── llm_guard.py           # LLM call counter and cap
│   ├── ui/data_panel.py           # DuckDB access helpers
│   ├── data_pipeline/             # Snowflake schema
│   └── mcp_servers/
│       ├── policy_server.py       # MCP server 2: policy retrieval (stdio)
│       ├── submission_server.py   # MCP server 3: simulated submission and status
│       ├── submission_core.py     # submission logic used by server 3
│       └── mini_mcp.py            # built-in minimal MCP server (fallback without the SDK)
│
├── scripts/                       # synthetic data generators
├── dbt/                           # dbt project and models
├── analysis/                      # test and check results
└── docs/
    ├── vector_db_choice.md        # retrieval design and evaluation
    ├── snowflake_schema.md
    └── mcp_design.md
```

---

## Data and policies

### Data

Patients and claims are **synthetic**, generated by the scripts in `scripts/` (randomly assigned values; not derived from real records). The data lives in Snowflake; `setup_duckdb.py` loads a local DuckDB copy for the app.

| Table | Rows | Key columns |
|---|---|---|
| PATIENTS | 100 | patient_id, age, gender, state, insurance |
| CLAIMS | 313 | claim_id, patient_id, procedure_code, diagnosis_code, date_of_service, conservative_treatment_weeks, red_flag_present |
| POLICIES | 14 | policy_id, payer_name, procedure_code, document_type, jurisdiction, synthetic (8 policies; one row per policy and procedure code) |

### Policies

Eight **synthetic** policies, written in our own words. Real payer pages were used only as a structural reference, because real payer policies are copyrighted and contain AMA-licensed CPT content.

| Policy | Payer | Procedure codes | Region |
|---|---|---|---|
| Lumbar spine MRI (LCD-style) | Medicare | 72148, 72149, 72158 | JK |
| Lumbar spine MRI | SampleCommercial | 72148, 72149, 72158 | national |
| Cervical spine MRI | SampleCommercial | 72141 | national |
| Knee MRI | SampleCommercial | 73721 | national |
| Brain MRI | SampleCommercial | 70551, 70553 | national |
| Lumbar epidural steroid injection | SampleCommercial | 62323, 64483 | national |
| Total knee arthroplasty | SampleCommercial | 27447 | national |
| Sleep apnea testing + CPAP | SampleCommercial | 95806, G0399, 95810, 95811, E0601 | national |

*SampleCommercial* is a fictional payer.

### Rules (lumbar MRI)

| Rule | Basis |
|---|---|
| At least 6 weeks of conservative treatment, **or** a red flag | Policy |
| Qualifying radiculopathy diagnosis (M54.16, M54.17, M51.16), **or** a red flag | Policy, with a hand-checked code mapping |
| Patient is 18 or older | Team assumption (not stated in any policy) |

---

## Limitations and next steps

**Limitations**
- Synthetic data and policies; results do not reflect real payer behavior
- Small test sets (22 own + 39 blind questions); the blind answer key was set by one person
- Only one Medicare region (JK) has a policy; rules cover lumbar MRI only
- Approval outcomes and latency are not measured
- Authorization duration and follow-up plan are team assumptions
- The LLM "not covered" check wrongly flags about a third of answerable blind questions
- Letter results so far cover lumbar MRI only; Groq free tier limits (8K tokens/min, 200K/day) restrict large evaluations

**Next steps**
- A "not covered" prompt that allows applying the policy's criteria, evaluated on a new blind set
- Letter evaluation across all 7 procedures once the new rules and data are merged
- Second reviewer for the blind answer key; more blind questions
- LangGraph orchestration and the MCP servers
- Real data and submission path via HL7 FHIR (Da Vinci PAS) and X12 278

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `streamlit` is not recognized | Run `python -m streamlit run app.py` |
| "Running in TF-IDF FALLBACK mode" | `faiss-cpu` or `sentence-transformers` is missing: `python -m pip install -r requirements.txt` |
| First run is slow | The search models (~180 MB) are downloading; later runs use the cache |
| Database is locked | Stop the running app (Ctrl+C) before running `setup_duckdb.py` or `preflight_check.py` |
| Error about `st.toggle`, `st.logo` or `border` | Upgrade Streamlit: `python -m pip install --upgrade streamlit` |
| The app still shows the old layout | Stop all running Streamlit processes, restart, and refresh with Ctrl+F5 |
| PDF download fails | `python -m pip install reportlab` |
| Letter says "groq unavailable (… GROQ_API_KEY not set)" | Check `.env` is in the repo root and named exactly `.env` (not `.env.txt`) |
| Still uses another provider (e.g. ollama) | A setting from earlier in the terminal overrides `.env`: run `Remove-Item Env:LLM_PROVIDER` or open a new terminal |
| `HTTP 404 … model does not exist` | Model names change: list models in the Groq console and set `GROQ_MODEL` in `.env` |
| `HTTP 429 … Rate limit reached` | Free-tier limit: add `--sleep 15`, or wait for the daily limit to reset |
| After `pip install mcp`: "httpcore requires h11<0.15" | `python -m pip install -U httpcore httpx`, then `python -m pip check` |
| MCP server says it could not start | It prints each import it tried; mcp 2.x uses `mcp.server.mcpserver.MCPServer`, and `mini_mcp.py` is the fallback |

---

## References

- Awan, M. S., & Raza, M. (2026). *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding.* arXiv:2603.29366
- [Medicare Coverage Database](https://www.cms.gov/medicare-coverage-database)
- [HL7 Da Vinci Prior Authorization Support](https://hl7.org/fhir/us/davinci-pas/)
- [FAISS](https://github.com/facebookresearch/faiss)
- [Sentence-Transformers](https://www.sbert.net/)
- [Streamlit](https://streamlit.io/)
