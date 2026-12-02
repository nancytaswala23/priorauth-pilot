# PriorAuthPilot – Project Log
 
A dated record of milestones, decisions and problems for the DAMG 6300 final project (Fall 2026).
 
**Team:** Nancy Taswala (data) · Yashasvi Nagar (policy retrieval, letters, app) · Avadhanam Vinaya Rekha (agent, rules, evaluation)
 
---
 
## Timeline
 
Dates come from the commit history (`git log --date=short`).
 
| Date | Milestone | Owner |
|---|---|---|
| Oct 9, 2026 | Repository created; folder structure | Nancy |
| Oct 22, 2026 | First warehouse tables (patients, claims, policies), dbt project, `fct_claims` model, Snowflake schema documentation | Nancy |
| Oct 22, 2026 | Policy retrieval pipeline: section chunking, MiniLM embeddings, FAISS index, retrieval evaluation on our own questions | Yashasvi |
| Oct 23, 2026 | Harder evaluation set, keyword vs embedding comparison, section-name experiment, Medicare region filter; policy library expanded to 7 procedures; hybrid search and cross-encoder reranking (reranking made the default) | Yashasvi |
| Oct 23, 2026 | Agent state, first criteria rules, MCP design and integration test; decision wording fixed and red-flag exception added to the treatment rule | Rekha |
| Oct 27, 2026 | Data structure documentation; scripts to generate synthetic patients and claims | Nancy |
| Oct 30, 2026 | dbt staging models; generated patient and claims data; Snowflake profile; data aligned with the policies (`SampleCommercial` payer, Medicare in region JK states, corrected procedure codes); treatment weeks and red-flag columns added | Nancy |
| Oct 30, 2026 | Agent verification and end-to-end test for the demo patient John (C10001); rules matched to the real Snowflake schema | Rekha |
| Oct 30, 2026 | Citation checker (`verify-citations`): found 1 missing citation and 2 unsupported rules, fixed by the team | Yashasvi |
| Oct 30, 2026 | `check-data`, lumbar MRI contrast codes 72149/72158, blind test (50 questions written without access to the policies), design document. After team fixes: 199 of 199 lumbar MRI claims find their policy, 0 rule fields missing, 0 citation warnings | Yashasvi |
| Nov 5, 2026 | `retrieve_policy()` on the real search, and the Streamlit policy panel | Yashasvi |
| Nov 5, 2026 | Streamlit data panel, DuckDB setup and the first combined app (data and policy panels) | Nancy |
| Nov 6, 2026 | `evaluate_claim()`, agent panel, rules per payer, claim search, wording fixes | Rekha |
| Nov 6, 2026 | App redesign for all tabs, PDF assessment report, logo and theme; README rewritten (setup, how to run, results) | Yashasvi |
| Nov 7, 2026 | **Midterm presentation and live demo** | Team |
| Nov 26, 2026 | "Not covered" detection, attempt 1: reranker-score threshold, calibrated separately. Caught 1 of 11 uncovered blind questions, so reranker scores alone are not enough (negative result) | Yashasvi |
| Nov 28, 2026 | Day 1 decisions agreed and committed: data fields, rules, routing, LangGraph state, letter format, test set (`docs/day1_decision.md`) | Team (document: Yashasvi) |
| Nov 28, 2026 | Letter drafting with Groq (`openai/gpt-oss-120b`) and 10 automated checks; letter shown in the Summary tab and the PDF; letter evaluation on 20 claims (all Groq letters pass the 8 content checks, median 2.2 s); `reason` field in `retrieve_policy()` | Yashasvi |
| Nov 28, 2026 | New rules engine for all 8 procedure groups: `MISSING` results, administrative values, `NOT_ASSESSED`, tests; emergency provisions listed as not checked | Rekha |
| Nov 28, 2026 | "Not covered" detection, attempt 2: LLM answerability check. 21 of 21 uncovered blind questions caught (10 of 10 on a new set), 25 of 39 answerable questions answered | Yashasvi |
| Nov 28, 2026 | LangGraph agent, simulated MCP server 3, credit guard, tools adapter, built-in MCP fallback | Rekha |
| Nov 28, 2026 | MCP server 2 (policy retrieval) over stdio; works with `mcp` 2.3.0, falls back to the built-in server | Yashasvi |
| Nov 28, 2026 | Knee MRI gray zone goes to a person; claims with nothing to assess go to a person | Rekha |
| Nov 28, 2026 | Assessment tab (agent run, time per step, simulated submission, what the agent saw), gray-zone display, diagnosis in the letter; wording "A person makes the final decision" in the app, PDF, letter and README | Yashasvi |
| Nov 28, 2026 | Evaluation tools (labeling sheet, scoring, timing) and the pre-demo wording check | Rekha |
| Nov 29, 2026 | `place_of_service` column and `CLAIM_CLINICAL` table; 210 claims for the six new procedure groups; clinical table exported (28 fields) | Nancy |
| Nov 29, 2026 | Letters on the new data: Groq 16 of 16 accepted (all 10 checks, 6 procedure groups, median 2.9 s); template 51 of 51 | Yashasvi |
| Nov 30, 2026 | Data fixes: procedure codes as text, duplicate batches removed, 604 claims with clinical rows | Nancy |
| Nov 30, 2026 | `.gitignore` protections restored (`.env`, caches, database untracked); Day 1 documents restored; procedures table completed to 17 codes; letter evaluation by group (template 50 of 50 across 5 groups) | Yashasvi |
| Nov 30, 2026 | Shared result keys restored after a rename; 74 designed test claims set explicitly (74 of 74 behave as designed); checks for data, keys and file encoding; formula-based labeled set removed | Rekha |
| Nov 30, 2026 | Template letters for total knee arthroplasty, lumbar injection and CPAP: 31 of 31 pass all 10 checks, so letters for all 8 procedure groups pass (81 of 81) | Yashasvi |
| Nov 30, 2026 | Independent evaluation: 35 claims labeled from the policy text (Nancy 18, Yashasvi 17), labels locked, scored (28 of 35 first pass, 30 of 35 final), adjudication; latency report | Rekha, Nancy, Yashasvi |
| Nov 30, 2026 | Final team README; detailed write-up of the agent, rules and evaluation | Team |
 
## Key decisions
 
| Decision | Why |
|---|---|
| Synthetic policies written by the team | Real payer policies are copyrighted and contain AMA-licensed CPT content |
| Section-based chunking | Policies are organized by sections that each answer one kind of question |
| FAISS (exact search) | Free, local, no server; exact search is fine at 46 sections |
| Kept the reranker after the blind test | It was chosen before the blind test; switching afterwards would turn the test into tuning |
| Deterministic rules decide; an LLM may only reword a letter | The paper found LLMs miss payer criteria and administrative details; the same input must give the same answer |
| A missing fact means `NEEDS_DOCS`, not a failure | Missing documentation should lead to a request, not a rejection |
| The agent assesses, a person decides | Only the insurer approves or denies; the system never uses those words |
| Template letter by default, LLM only on request | Free-tier limits, reproducible tests, no surprise costs |
| One LLM model (`openai/gpt-oss-120b`) for all evaluations; prompts fixed after the blind test | Results stay comparable and honest |
| Labels written by people from the policy text, then locked | An evaluation must not be built from the system's own answers |
 
---
 
## Problems found and how they were fixed
 
| Problem | How it was found | Fix |
|---|---|---|
| Our own retrieval questions overstated accuracy (82% vs 56% at #1) | Blind test | Reported both; documented the weakness (documentation questions) |
| Reranker scores could not detect uncovered questions | Threshold experiment on blind questions | Replaced by the LLM answerability check |
| Groq rate limits (HTTP 429) during evaluation | First full run aborted | 15-second pause between calls; the aborted run was not used |
| Only 7 of 105 lumbar MRI claims found a policy | `check-data` | Payer names, regions and codes aligned across the team: 199 of 199 |
| A rule did not match its policy text | Citation checker (`verify-citations`) | Rule rewritten around the policy's wording |
| A local 8B model dropped assumption labels and citations in letters | Letter checks | Three checks added; the template is used when a letter fails |
| MCP server failed to start on `mcp` 2.x | Server test | Tries both SDK class names; built-in fallback server |
| Letters failed the place-of-service check | Letter evaluation | `place_of_service` added to the data |
| CPAP code E0601 stored as the number 601 | Data check | Procedure codes stored as text |
| Generated test data did not match its design (random values, batches appended four times) | Value and decision checks | Duplicates removed; designed claims set explicitly by script |
| A key rename (`decision` → `assessment`) left the app with no result and no letters | Diagnosis after a pull | Keys restored; tests fail if a shared key changes |
| `.gitignore` overwritten; `.env` (API keys) and cache files exposed to commits | `git status` | Protections restored; cache files and the database untracked |
| The procedures table had only 7 of 17 codes | Table check | All 17 codes added |
| The labeling sample contained designed claims and claims a labeler had already seen | Review of the labeling sheet | Sample regenerated without them |
| First-pass labels used thresholds not in the policies | Review against the policy text | Two feedback rounds; corrections recorded; both scores reported |
 
---
 
## Final results (summary)
 
| Area | Result |
|---|---|
| Retrieval, blind questions | 56% correct at #1, 85% in top 3 (own questions: 82% at #1) |
| "Not covered" detection (LLM) | 21 of 21 uncovered blind questions caught; 14 of 39 answerable questions wrongly flagged |
| Letters | 81 of 81 template letters and 16 of 16 Groq letters pass all 10 checks |
| Designed claims | 74 of 74 behave as designed |
| Independent evaluation | 30 of 35 decisions match the final labels; 4 of the 5 disagreements reveal one real gap (the switched-off lumbar surgery-candidate rule) |
 
Details: `README.md`, `docs/vector_db_choice.md`, `docs/rekha_agent_rules_evaluation.md`, `analysis/`.
 