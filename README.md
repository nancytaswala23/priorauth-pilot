# PriorAuthPilot

Checks a prior authorization request against the payer's policy before it is submitted.

PriorAuthPilot combines patient and claim data, retrieval of the applicable insurance policy, and deterministic rules to produce an auditable assessment of a prior authorization (PA) request: whether it meets the policy's criteria, which policy text each check is based on, and what should happen next.

All data and policies in this project are synthetic. The system assesses requests and recommends a next step; a person makes the final decision. Not for clinical or billing use.

**Team:** Nancy Taswala (data engineering) · Yashasvi Nagar (policy retrieval / RAG) · Avadhanam Vinaya Rekha (agent and rules)  
**Course:** DAMG 6300, Northeastern University

## Contents
- [The problem](#the-problem)
- [What the system does](#what-the-system-does)
- [Architecture](#architecture)
- [Setup guide](#setup-guide)
- [How to run the project](#how-to-run-the-project)
- [Using the app](#using-the-app)
- [Command reference](#command-reference)
- [Results](#results)
- [Agent, rules and evaluation (Rekha)](#agent-rules-and-evaluation-rekha)
- [Project structure](#project-structure)
- [Data and policies](#data-and-policies)
- [Limitations and next steps](#limitations-and-next-steps)
- [Troubleshooting](#troubleshooting)
- [References](#references)
- [Team contributions](#team-contributions)

---

## The problem

Before certain treatments, a provider must get the insurer's permission: prior authorization. It is high-volume and slow. As cited in Awan & Raza (2026), from the 2023 AMA Prior Authorization Physician Survey:

- U.S. physicians submit 100 million+ PA requests a year
- Physicians spend about 14 hours a week on PA documentation
- 94% report care delays tied to prior authorization
- Coverage criteria are fragmented: Medicare rules vary by region (Local Coverage Determinations, by Medicare Administrative Contractor), and every commercial insurer publishes its own policies in its own format.

Our project builds on the research paper *AI-Generated Prior Authorization Letters: Strong Clinical Content, Weak Administrative Scaffolding* (Awan & Raza, 2026). The paper found that LLMs write clinically strong PA letters but miss administrative elements and payer-specific criteria, and it recommends a hybrid system: retrieve payer criteria, fill administrative details deterministically, and route unclear cases to a human. PriorAuthPilot implements that scaffolding.

---

## What the system does

For one claim, the system:

1. **Reads the claim and patient** (procedure, diagnosis, treatment history, red flags, insurer, state)
2. **Finds the policy that applies**, filtered by payer, procedure code and the patient's Medicare region (MAC jurisdiction)
3. **Checks deterministic rules**, each citing the exact policy section it comes from
4. **Produces an assessment and a recommended next step:**

| Assessment | Meaning |
|------------|---------|
| MEETS_CRITERIA | The request meets the policy's criteria |
| NEEDS_DOCS | Documentation is missing |
| DOES_NOT_MEET_CRITERIA | At least one policy rule is not met |
| NOT_ASSESSED | No policy in our library applies (e.g. office visits, no policy for the region), or the policy needs a person's clinical judgment (shown as "Needs a person's judgment") |

| Routing | Next step |
|---------|-----------|
| READY_TO_SUBMIT | Submit to the insurer; a person makes the final decision |
| REQUEST_DOCUMENTATION | Ask the provider for the missing information |
| HUMAN_REVIEW | A staff member reviews before anything is submitted |

Every NOT_ASSESSED assessment is routed to HUMAN_REVIEW.

5. **Adds administrative elements** the paper found missing: billing code, authorization duration and follow-up plan (the last two are labeled team assumption because no policy states them)

6. **Drafts a prior authorization letter** for MEETS_CRITERIA and NEEDS_DOCS cases, using only facts from the claim and the cited policy text, and runs 10 automated checks on it (billing code, place of service, authorization duration, follow-up plan, valid citations, no invented numbers, no approve/deny wording, assumptions labeled, policy sections cited, documentation complete). A template letter is always available; an LLM (Groq) can rewrite it on request, and is only used if its letter passes every check.

7. **Generates a PDF report** of the assessment, including the letter

8. **Answers questions about the policy** in plain language, and says when the policy does not cover a question instead of returning the closest section

9. **If no policy exists** for the payer or region, the system returns nothing rather than another region's rules, and routes the case to a human.

---

## Architecture

```
 Patient & claim data        Policy retrieval              Rules agent                 Output
 (Nancy)                     (Yashasvi)                    (Rekha)
┌──────────────────┐   ┌──────────────────────────┐   ┌──────────────────────┐   ┌───────────────────┐
│ Snowflake         │   │ 8 synthetic policies     │   │ Deterministic rules  │   │ Assessment        │
│ → local DuckDB    │──▶️│ 46 sections (chunks)     │──▶️│ (criteria_rules.yaml)│──▶️│ + routing         │
│ PATIENTS, CLAIMS, │   │ MiniLM embeddings + FAISS│   │ each rule cites a    │   │ + admin elements  │
│ POLICIES          │   │ + cross-encoder reranker │   │ policy chunk_id      │   │ + PDF report      │
└──────────────────┘   │ filter: payer, procedure,│   └──────────────────────┘   └───────────────────┘
                        │ Medicare region          │
                        └──────────────────────────┘
                                   │ no policy for payer/region → human review
```

**Built and working:** data layer (DuckDB copy of the warehouse), policy retrieval, deterministic rules, a LangGraph agent graph (run_agent) that times each step, letter drafting with automated checks, "not covered" detection, MCP server 2 (policy retrieval) and MCP server 3 (simulated submission), simulated submission in the app, Streamlit app, PDF report, evaluation and integration checks. **Not built:** MCP server 1 (claims data), real payer submission and status tracking.

**How the agent runs:** `run_agent(claim_id)` goes ingest → retrieve policy → evaluate rules → decide → draft letter → check letter → route. It calls the Python functions directly by default; with `PA_MCP=1` it calls the MCP servers over stdio instead, with identical answers. It drafts the free template letter by default and calls an LLM only when `llm_provider` is passed explicitly. Cases where the policy needs clinical judgment (e.g. knee MRI with mechanical symptoms and moderate or severe arthritis) are routed to a person instead of decided by a rule.

### Technology

| Layer | Technology |
|-------|-----------|
| Data warehouse | Snowflake (schema + dbt models); local DuckDB copy for the demo |
| Policy chunking | spaCy sentence splitter, 300–500 tokens per chunk |
| Embeddings | MiniLM (sentence-transformers/all-MiniLM-L6-v2) |
| Vector search | FAISS in-memory |
| Reranking | Cross-encoder (ms-marco-MiniLM-L-12-v2) |
| Rules | Python + YAML (`config/criteria_rules.yaml`): three-valued logic (met, not met, not documented), every rule labeled by its basis |
| Agent orchestration | LangGraph (7 timed steps) with an identical plain Python runner |
| Letter drafting | Python string templates, Groq (optional) |
| Letter checks | Regex, citation verification, LLM answerability (Groq) |
| App | Streamlit (Markdown, tables, plotly, mermaid) |
| PDF report | reportlab |
| MCP | Python MCP SDK (`mcp` 2.x) over stdio, with a built-in fallback server |

---

## Setup guide

### Prerequisites
- Python 3.10 or newer
- Snowflake account (optional; local DuckDB is used by default)
- Groq API key (optional; template letters work without it)

### Install

1. **Clone and enter the directory**
   ```bash
   git clone https://github.com/nancytaswala23/priorauth-pilot.git
   cd priorauth-pilot
   ```

2. **Create and activate a virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # on Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Set up the local database**
   ```bash
   python src/setup_duckdb.py
   ```
   This creates `priorauth.duckdb` from the CSV files in `data/`. The database file is not stored in git; each person builds it on their own computer, and must rebuild it after any change to the CSV files.

5. **.env file (optional)**
   Create a `.env` file at the project root if you want to use Groq for letter drafting:
   ```
   GROQ_API_KEY=your_key_here
   ```
   The template letter works without an API key.

6. **Verify the setup**
   ```bash
   python preflight_check.py
   ```
   This runs about 110 built-in checks (data, retrieval, rules, app, letters, wording). Stop the app first, because it locks the database file.

---

## How to run the project

### Launch the app
```bash
streamlit run app.py
```
Opens a web browser to `http://localhost:8501`. Select a claim from the sidebar to begin.

### Run an assessment on one claim
```bash
python src/agent/agent_graph.py C10001
```
Prints the assessment, the next step, the reason in plain words and the time of each of the seven steps. Options: `--mcp` (call the MCP servers), `--plain` (skip LangGraph), `--no-letter`.

### Check the rules and the test claims
```bash
python test_rules.py
python test_evaluate_claim.py
python check_new_data.py --designed
```
`test_rules.py` and `test_evaluate_claim.py` check the rules and the shape of every result. `check_new_data.py --designed` checks the 74 designed test claims (every rule passing and failing); each must do exactly what `analysis/designed_cases.csv` says.

### Letter drafting
```bash
# Template only (no API calls)
python src/rag/eval_letters.py --provider template

# With Groq (requires .env file)
python src/rag/eval_letters.py --sleep 15
```
Writes results to `analysis/letter_eval_*.txt`.

### Policy retrieval evaluation
```bash
python src/rag/rag_pipeline.py eval
```
Tests retrieval accuracy on the team's 22 "own questions" and 39 blind questions. See `analysis/retrieval_eval.txt`.

---

## Using the app

### Navigation
- **Select a claim** in the sidebar. The app opens on claim C10001. The toggle *Only procedures in our policy library* hides claims such as office visits.

- **Data tab:** patient and claim details, and the patient's claim history.

- **Policy tab:** the matching policy (payer, procedure, policy region, patient region) and its sections. Type a question to run the live search (FAISS + reranker), which returns the top 3 sections with scores. If the policy does not answer the question (e.g. costs, appeals), an amber "Not covered by this policy" card appears above the closest sections.

- **Assessment tab:** click *Run assessment*. Shows the result, each rule as PASS / FAIL / MISSING with its plain-language description, what the agent saw and the policy text it is based on, a "Needs a person's judgment" note for gray-zone cases, the time per step, and *Submit (simulated)* (a person types their name; no real payer is contacted).

- **Summary tab:** the next step, administrative elements, the policy used, *Draft letter* (shows who wrote it — template or Groq — and the 10 checks), and *Download report* (PDF). Letters are drafted only when you click the button, so the LLM is never called automatically.

### Example cases

| Claim | Expected |
|-------|----------|
| C10001 (P1000, lumbar MRI with contrast, SampleCommercial, CA, 3 weeks of treatment, no red flag) | DOES_NOT_MEET_CRITERIA → human review |
| A claim with red_flag_present = true and under 6 weeks | Passes the 6-week rule through the red-flag exception |
| A Medicare patient outside region JK (e.g. CA) | No policy for that region → human review |
| An office visit (99213 / 99214) | Not in our policy library |

---

## Command reference

### Policy retrieval (src/rag/rag_pipeline.py)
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

**Useful options:** `--payer`, `--procedure`, `--jurisdiction`, `--state`, `--backend auto|faiss|tfidf|hybrid`, `--no-rerank`.

### Policy lookup for one claim (src/rag/retrieve_policy.py)
```bash
python src/rag/retrieve_policy.py 72149 SampleCommercial CA
python src/rag/retrieve_policy.py 72148 Medicare MA "how many weeks of therapy are needed?"
```

### Letters (src/rag/letter.py, src/rag/eval_letters.py)
```bash
python src/rag/letter.py sample                         # draft + check a sample letter
python src/rag/eval_letters.py --provider template      # letters for many claims, no API calls
python src/rag/eval_letters.py --sleep 15               # same with the LLM from .env (uses free-tier tokens)
```

### Agent, rules and checks (Rekha)
```bash
python src/agent/agent_graph.py C10001                  # assess one claim (add --mcp to use the MCP servers)
python preflight_check.py                               # every team check in one run (stop the app first)
python test_rules.py                                    # rules for all procedure groups, letters
python test_evaluate_claim.py                           # result shape and assessments on the plan's test cases
python test_agent_graph.py --mcp                        # agent graph, credit guard, MCP adapter, servers 2 and 3 over MCP
python test_evaluation_tools.py                         # labeling sheet, scoring, label lock, timing
python src/mcp_servers/test_policy_server.py --mcp      # MCP server 2 over stdio
python src/mcp_servers/test_submission_server.py        # MCP server 3 (simulated submission)
python check_new_data.py                                # data report (which rules fail or lack data, per group)
python check_new_data.py --designed                     # the 74 designed test claims
python src/agent/eval_tools.py latency --save           # time per step and per assessment
python src/agent/eval_tools.py sheet --per-group 4 --max 40 --exclude-designed    # labeling sheet (never runs the agent)
python src/agent/eval_tools.py guide                    # instructions for the labelers
python src/agent/eval_tools.py split                    # one balanced file per labeler
python src/agent/eval_tools.py merge a.csv b.csv        # put the labeled files together
python src/agent/eval_tools.py score analysis/labeled_test_set.csv --save --lock   # compare labels with the agent
```

All tests run without calling an LLM. Setting `LLM_PROVIDER=none` in front of any command guarantees that no AI credits are used.

---

## Results

All numbers come from runs in this repository (analysis/).

### Policy retrieval

| Method | Own questions, correct at #1 (22) | Blind questions, correct at #1 (39) | Blind, correct in top 3 (39) |
|--------|-----------------------------------|-------------------------------------|----------------------------|
| Keyword search (TF-IDF) | 14 (64%) | 16 (41%) | 30 (77%) |
| Embeddings (FAISS) | 15 (68%) | 23 (59%) | 34 (87%) |
| Embeddings + reranker (default) | 18 (82%) | 22 (56%) | 33 (85%) |

Blind questions were written without access to the policy files; the answer key was set before running the test. Our own questions overestimated accuracy, and the reranker's advantage did not carry over to blind questions. The reranker remains the default because it was chosen before the blind test. See `docs/vector_db_choice.md`.

### System checks

| Check | Result |
|-------|--------|
| Lumbar MRI claims that find their policy (check-data) | 205 / 205 |
| Rule fields present in the data | All present |
| Rule citations that point to real policy sections (verify-citations) | All resolve; age rule labeled team assumption |
| Automated tests of the rules, agent, MCP servers and evaluation tools | 352 checks pass (147 + 50 + 43 + 33 + 79) |
| Designed test claims (`check_new_data.py --designed`) | 74 of 74 behave as designed |
| Pre-flight check (preflight_check.py) | 0 failures; the remaining warnings are known data items |
| Time for one full assessment (490 claims, template letters, direct calls) | median 7.0 ms, 95th percentile 8.7 ms (`analysis/latency_report.txt`) |

### "Not covered by policy" detection

Both methods were calibrated on a separate set (22 covered + 10 not-covered questions written by the team) and evaluated once on blind questions. Set 2 was written after the methods were fixed, so it is the fairest test.

| Method | Blind covered answered (39) | Not covered caught, set 1 (11) | Not covered caught, set 2 (10, new) |
|--------|----------------------------|------------------------------|-----------------------------------|
| Reranker score threshold | 39/39 | 1/11 | — |
| LLM answerability check (Groq) | 25/39 | 11/11 | 10/10 |

The reranker threshold cannot separate the two groups (their scores overlap). The LLM check catches every uncovered question but wrongly flags 14 answerable ones, mostly questions that require applying the policy's criteria to a patient's situation. Flagged questions still show the closest sections with a warning, so the app uses the LLM check. Details: `analysis/abstain_eval.txt`, `analysis/abstain_llm_eval.txt`.

### Letter drafting

Letters are drafted for MEETS_CRITERIA and NEEDS_DOCS assessments and checked by 10 automated checks (billing code, place of service, authorization duration, follow-up plan, valid citations, no invented numbers, no approve/deny wording, assumptions labeled, policy sections cited, documentation complete). Results on the team's synthetic data:

| Run | Letters | Passing all 10 checks | Procedure groups | Median time per letter |
|---|---|---|---|---|
| Template | 81 | 81 (100%) | 8 (all) | under 0.01 s |
| Groq openai/gpt-oss-120b | 16+ | 100%, all accepted | 8 (all) | 2.9 s |

**Results files:** `analysis/letter_eval.txt` and `analysis/letter_eval_new_groups.txt` (template), `analysis/letter_eval_groq.txt` and `analysis/letter_eval_groq_new_groups.txt` (Groq).

- All 8 procedure groups are covered: lumbar, cervical, knee and brain MRI, lumbar epidural injection, total knee arthroplasty, sleep testing and CPAP, including NEEDS_DOCS letters.
- Before place_of_service existed in the data, 0 of 20 Groq letters were accepted; once it existed, every letter passed every check.
- Knee replacement, back injection and CPAP letters were tested on the 74 designed claims (`scripts/apply_designed_cases.py`). These are a regression test of the rules, not an independent evaluation.
- All 69 Medicare claims for the new procedures correctly find no policy.
- A local 8B model (Ollama) dropped "team assumption" labels and part of the documentation requirement; the checks caught this and the template was used instead.

---

## Agent, rules and evaluation (Rekha)

**In one sentence:** I built the part of PriorAuthPilot that decides what happens to a request. It checks a prior-authorization request against the policy with fixed rules, explains every result, sends anything uncertain to a person, and **never approves or denies anything itself**. A person makes the final decision.

### At a glance

| | |
|---|---|
| **Rules** | 8 procedure groups, 15 procedure codes, 26 rules (25 in use, 1 written but switched off). Every rule says where it comes from. |
| **Agent** | A 7-step LangGraph agent, timed step by step; **7.0 ms** median per assessment (95th percentile 8.7 ms) over 490 claims |
| **Tools** | MCP server 3 (simulated submission and status, a person must trigger it); servers 2 and 3 pass a round trip over stdio on `mcp` 2.3.0 |
| **AI safety** | The free template letter is the default; an AI-written letter only on request, capped at 13 calls, and every letter passes 10 checks |
| **Checks** | **352 automated checks** pass across five test files, plus a pre-demo check and data checks |
| **Test data** | 74 designed claims: every rule shown both passing and failing; **74 of 74** behave as designed |
| **Independent evaluation** | 35 claims labeled from the policy text by two teammates who did not build the rules, cross-reviewed, then locked before scoring |
| **Size** | About 5,100 lines across the code, rules file, tests and design document I own |

### What I did, from the start

| Phase | What I did | Evidence in the repo |
|---|---|---|
| **1. Frame the problem and design the agent** | Researched the problem (92% of practices hire or reassign staff for prior authorization, MGMA; 11 to 16 minutes per electronic request, CAQH). Designed the 7-step loop. Fixed the central rule: **the agent assesses, it does not decide**; the decision values are `MEETS_CRITERIA`, `NEEDS_DOCS`, `DOES_NOT_MEET_CRITERIA` (never approved or denied). Designed the coverage order: Medicare national rule, then regional rule, then the payer's own policy. | `docs/mcp_design.md`; the midterm slides |
| **2. Early prototype and checks** | Wrote the first lumbar MRI rules, each tied to a policy section. Built the first tests: one that runs Yashasvi's real policy search and proves its output needs no translation, one for a test patient ("John", C10001) through the rules, and one end to end. Verified billing facts instead of assuming them (for example, denial code CARC 16 means *missing information*, not "not medically necessary"). Researched a real alternative to the simulated submission: the Da Vinci Prior Authorization Support standard. Built the midterm slides, including drawn database diagrams (a rendering check found and fixed a connector that did not reach its box). Chose the midterm research paper (Awan and Raza). | `analysis/end_to_end_flow_test.txt` |
| **3. Cross-check against the team's data** | Compared my rules with Nancy's real tables and Yashasvi's real policies. Found and reported: a wrong lumbar MRI code in the data (72150 is not a lumbar MRI code; the real codes are 72148, 72149, 72158); derived values that did not exist yet (weeks of treatment, red-flag condition); one diagnosis per claim where the agent needs a list; real insurer names where the policies use the fictional payer `SampleCommercial`; the Medicare region rule (region JK covers only MA, NY, CT, ME, NH, RI, VT). | `analysis/data_integration_check.txt` |
| **4. Rules engine for all procedures** | Grew the rules from lumbar MRI to **8 procedure groups and 15 codes**. Introduced **three-valued logic** (a missing fact is "not documented", not "failed"), the **knee gray zone** (a case that needs a clinician's judgment goes to a person), labeled **team assumptions**, and a list of policy provisions our data **cannot** check, shown with every assessment. | `src/agent/evaluate_claim.py`, `config/criteria_rules.yaml`, `test_rules.py` |
| **5. Agent graph, tools, MCP and credit safety** | Built the LangGraph agent with the same logic in a plain Python runner, a tools adapter (direct calls or MCP), **MCP server 3** (simulated submission and status), a fallback MCP server, and the **credit guard** for AI letters. Set up Groq and ran one real AI letter through all 10 checks. | `src/agent/`, `src/mcp_servers/` |
| **6. Quality gates** | Wrote `preflight_check.py` (one command that checks the whole project), `check_new_data.py` (data report), and `scripts/apply_designed_cases.py` (74 designed test claims). | See "How the work is checked" |
| **7. Independent evaluation** | Built the evaluation tools, then ran the labeling with two teammates. | `src/agent/eval_tools.py` |

### The system, in plain words

**How a request is assessed.** The agent gives **one of four assessments** and sends the request to **one of three next steps** (the two tables near the top of this README). Every `NOT_ASSESSED` goes to `HUMAN_REVIEW`. The words approved, denied and rejected never appear in the app, the letters or the agent's output, and a check enforces it.

**Order of decisions** (the first row that applies wins):

| Situation | Assessment | Next step |
|---|---|---|
| No policy for this payer or region, or the procedure is not in the policy library | `NOT_ASSESSED` | `HUMAN_REVIEW` |
| A policy rule is clearly not met | `DOES_NOT_MEET_CRITERIA` | `HUMAN_REVIEW` |
| A needed fact is not documented | `NEEDS_DOCS` | `REQUEST_DOCUMENTATION` |
| The case needs a clinical judgment | `NOT_ASSESSED` | `HUMAN_REVIEW` |
| Only the team's age-18 assumption fails | `NEEDS_DOCS` | `HUMAN_REVIEW` |
| Everything that can be checked is met | `MEETS_CRITERIA` | `READY_TO_SUBMIT` |

**Example.** Claim C10001 is a commercial request for a lumbar MRI after 3 weeks of treatment with no red flag. The policy needs 6 weeks or a red flag, so the result is `DOES_NOT_MEET_CRITERIA`, sent to `HUMAN_REVIEW`, with the reason in plain words. With a red flag, the same claim passes through the policy's red-flag criterion.

**The seven steps.** (1) Ingest the claim. (2) Retrieve the policy (Yashasvi's search). (3) Evaluate the rules, each citing its policy section. (4) Decide. (5) Draft a letter (only for `MEETS_CRITERIA` and `NEEDS_DOCS`). (6) Check the letter with 10 checks. (7) Route. If no policy applies, the graph goes straight from step 2 to step 7. Every step is timed.

**Why fixed rules?** The paper we studied found that AI models write good clinical letters but miss the administrative precision payers need. So rules decide, the same input always gives the same answer, and an AI model may only help with the wording of a letter, under checks.

**The rules.** 26 rules for 8 procedure groups:

| Group | Codes | Rules |
|---|---|---|
| Lumbar spine MRI | 72148, 72149, 72158 | 4 (1 switched off) |
| Cervical spine MRI | 72141 | 3 |
| Knee MRI | 73721 | 3 |
| Brain MRI | 70551, 70553 | 2 |
| Lumbar epidural injection | 62323, 64483 | 4 |
| Total knee replacement | 27447 | 4 |
| Sleep testing | 95806, G0399, 95810, 95811 | 3 |
| CPAP | E0601 | 3 |

Each rule is labeled with its **basis**, so nobody mistakes an assumption for policy:
- **9 rules** are stated by the policy;
- **9 rules** map a plain-language criterion to codes (checked by hand, for example "radiculopathy" to M54.16, M54.17 and M51.16);
- **8 rules** are team assumptions (the age-18 rule in each group; no policy states it).

**When a person must decide.** The knee MRI policy excludes arthritis "that explains the symptoms", which no rule can decide. So a knee claim with mechanical symptoms **and** moderate or severe arthritis on X-ray is not passed or failed: it gets `NOT_ASSESSED`, the reason "Needs a person's judgment", and no letter. A failed rule or missing documents still comes first, an empty value never triggers it, and a red flag exempts the claim.

**Tools and MCP.** The agent reaches its tools through one adapter that works two ways, direct calls or the Model Context Protocol (MCP), with identical answers.

| Server | Does | Status |
|---|---|---|
| 1. Claims | The agent reads the local DuckDB directly | Not built as a server |
| 2. Policy search (Yashasvi) | `retrieve_policy` | Working |
| 3. Submission (me) | `submit_request`, `get_status`, `list_submissions` | Working, **simulated**; a person's name is required, so the agent can recommend but never submits by itself |

Real prior-authorization answers use the X12 278 standard; the real route would be Da Vinci PAS (FHIR). We did not build that.

**Letters and credit safety.** The free template letter is the default and is checked every time with 10 checks (Yashasvi's code). An AI-written letter is produced only when asked, and any letter that fails a check is replaced by the template. The credit guard counts every real AI call in `analysis/llm_usage_log.csv`, stops at **13**, and does not count requests that never reached the provider. One real AI letter (Groq, `openai/gpt-oss-120b`) passed all 10 checks (1 of 13 calls used).

### Decisions I made, and why

1. **The agent assesses; a person decides.** "A person makes the final decision" is the wording everywhere (app, PDF, letter footer), and `preflight_check.py` enforces it.
2. **A missing fact is not a failure.** It asks for documents (`NEEDS_DOCS`) instead of rejecting.
3. **A policy failure beats missing facts; a failed team assumption does not look like a policy failure.** It goes to a person, with its own reason.
4. **The age-18 rule stays, labeled as a team assumption**, because no policy states it.
5. **A red flag counts only where the policy lists one** (lumbar MRI, knee MRI). Injection and total knee have none.
6. **Total knee needs 13 weeks** (the policy's 3 months).
7. **Emergency and urgent exceptions are shown as "not checked"**, never silently ignored.
8. **The commercial lumbar "surgery candidate" criterion is written but switched off**, so its effect can be measured against independent labels and not tuned beforehand.
9. **AI is optional, free is the default, and the cap is 13 calls.**
10. **I do not label or review the evaluation.** I own the rules, so the labels come from two teammates.

### Problems I found and fixed

Most real problems were found by checking one layer against another, not by assuming. Each of these would have reached the demo otherwise.

| What went wrong | How it was caught | Fix |
|---|---|---|
| A wrong lumbar MRI code (72150) in the data | Cross-check of the data against the policies and coding references | The real codes 72148, 72149, 72158 |
| A lumbar rule checked diagnoses the policy never mentions and had no red-flag exception | Yashasvi's citation checker (every rule is tested against the real policy text) | Rewrote the rule around the policy's own wording |
| One of my tests would have changed the real database | Review, before it ran | The database opens read-only; tests that change data use a copy |
| My first MCP server crashed with only "Connection closed" | Running it on the newest package, where `FastMCP` was renamed `MCPServer` | Handles both names; added a fallback server; readable errors |
| The credit counter counted connection failures as AI calls | Thinking through a certificate error before it cost anything | Failed connections are no longer counted |
| The AI letter listed the patient's whole diagnosis history on a knee request | The first live letter | The result now carries the claim's own diagnosis code |
| The app said the insurer decides | Our wording check | "A person makes the final decision" everywhere |
| A change renamed the result keys, so the app showed no result and no letters | Noticed the missing result, traced it | Restored the agreed keys and added tests that fail if a key changes |
| The database file was out of date with the data files; it is no longer stored in git | A check I added that compares them | The database is built from the CSV files on each computer |
| The test data did not match its own design (infection true on 14 of 22 knee claims, 4 prior sessions on injection claims, every CPAP claim non-adherent) | A designed-claims check that prints the actual values | A script that sets the 74 claims explicitly |
| A formula in the repo produced "labels" instead of reading the policies | Reading it | Removed; labels come from people reading the policy |
| The labeling sheet contained the designed claims and claims the labelers had already seen outputs for | **Yashasvi** raised it | The sheet now excludes both, and rows labeled after seeing an output are reported separately |
| Labels with thresholds that are not in the policies (10+ weeks, 8+ weeks, 6 months) and a red-flag exception where none exists | My review against the policy text | Two feedback rounds; every change recorded as "CORRECTED: was X, because ..." |
| The clinical values of the older claims are empty in the final data | The first review of the labeled claims | Documented as a limit |

### How I worked with the team

- **Nancy** (data) and **Yashasvi** (policy search, letters, app) built the layers my part sits between. I checked my rules against their real tables and policies and reported what I found.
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

| Measure | First-pass labels | Final labels (reported) |
|---|---|---|
| Decision correct | 28 of 35 (80%) | **30 of 35 (86%)** |
| Next step correct | 28 of 35 (80%) | **30 of 35 (86%)** |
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

---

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
```

---

## Data and policies

### Data
- **Patients:** 100 synthetic patients, ages 18–82, with IDs P1000–P1099. All belong to SampleCommercial or Medicare with varied MAC jurisdictions.
- **Claims:** 530 original claims (C10000–C10529) of various procedures and outcomes, plus 74 designed test claims (IDs after C10529) for the lumbar injection, total knee replacement and CPAP rules: half meet the criteria and half fail exactly one rule.
- **Clinical data:** 604 rows (one per claim), with procedure-specific fields (radiculopathy, functional_limitation, imaging_guidance, etc.). Most fields are empty; the designed test claims have explicit values. The values of the older claims are not in the final file (they remain in git history).
- **Procedures:** 17 codes in the dataset (lumbar MRI with/without contrast, lumbar injection interlaminar/transforaminal, knee MRI, total knee arthroplasty, brain MRI, sleep testing, CPAP, office visits).

### Policies
**Eight synthetic policies**, written in our own words. Real payer pages were used only as a structural reference, because real payer policies are copyrighted and contain AMA-licensed CPT content.

| Policy | Payer | Procedure codes | Region |
|--------|-------|-----------------|--------|
| Lumbar spine MRI (LCD-style) | Medicare | 72148, 72149, 72158 | JK |
| Lumbar spine MRI | SampleCommercial | 72148, 72149, 72158 | national |
| Cervical spine MRI | SampleCommercial | 72141 | national |
| Knee MRI | SampleCommercial | 73721 | national |
| Brain MRI | SampleCommercial | 70551, 70553 | national |
| Lumbar epidural steroid injection | SampleCommercial | 62323, 64483 | national |
| Total knee arthroplasty | SampleCommercial | 27447 | national |
| Sleep apnea testing + CPAP | SampleCommercial | 95806, G0399, 95810, 95811, E0601 | national |

SampleCommercial is a fictional payer. The only Medicare policy is for lumbar MRI in region JK (CT, ME, MA, NH, RI, VT, NY); every other Medicare request correctly finds no policy and goes to a person.

- **46 sections (chunks):** the policies are split into sections for retrieval.
- **Rules:** Each rule cites a specific section. Example: `lumbar_r1` (6 weeks of treatment, or a red flag) cites `commercial_lumbar_mri::medical_necessity_criteria` for commercial claims and the Medicare policy's coverage and red-flag sections for Medicare claims.
- **Criteria YAML:** `config/criteria_rules.yaml` holds all 26 rules. Rule IDs (lumbar_r1, lumbar_r2, esi_r1, esi_r2, esi_r3, tka_r1, tka_r2, tka_r3, etc.) are the names used in assessments and in the labeling guide.

---

## Limitations and next steps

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

---

## Troubleshooting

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

---

## References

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
