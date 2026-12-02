# Rekha's part: agent orchestration, rules and evaluation (full account)

This file is the full account of my part. The summary is in the main `README.md` (Team contributions).

**In one sentence:** I built the part of PriorAuthPilot that decides what happens to a request. It checks a prior-authorization request against the policy with fixed rules, explains every result, sends anything uncertain to a person, and **never approves or denies anything itself**. A person makes the final decision.

## At a glance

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

---

## 1. What I did, from the start

| Phase | What I did | Evidence in the repo |
|---|---|---|
| **1. Frame the problem and design the agent** | Researched the problem (92% of practices add staff for prior authorization, MGMA; 11 to 16 minutes per electronic request, CAQH). Designed the 7-step loop. Fixed the central rule: **the agent assesses, it does not decide**; the decision values are `MEETS_CRITERIA`, `NEEDS_DOCS`, `DOES_NOT_MEET_CRITERIA` (never approved or denied). Designed the coverage order: Medicare national rule, then regional rule, then the payer's own policy. | `docs/mcp_design.md`; the midterm slides |
| **2. Early prototype and checks** | Wrote the first lumbar MRI rules, each tied to a policy section. Built the first tests: one that runs Yashasvi's real policy search and proves its output needs no translation, one for a test patient ("John", C10001) through the rules, and one end to end. Verified billing facts instead of assuming them (for example, denial code CARC 16 means *missing information*, not "not medically necessary"). Researched a real alternative to the simulated submission: the Da Vinci Prior Authorization Support standard. Built the midterm slides, including drawn database diagrams (a rendering check found and fixed a connector that did not reach its box). Chose the midterm research paper (Awan and Raza). | `analysis/end_to_end_flow_test.txt` |
| **3. Cross-check against the team's data** | Compared my rules with Nancy's real tables and Yashasvi's real policies. Found and reported: a wrong lumbar MRI code in the data (72150 is not a lumbar MRI code; the real codes are 72148, 72149, 72158); derived values that did not exist yet (weeks of treatment, red-flag condition); one diagnosis per claim where the agent needs a list; real insurer names where the policies use the fictional payer `SampleCommercial`; the Medicare region rule (region JK covers only MA, NY, CT, ME, NH, RI, VT). | `analysis/data_integration_check.txt` |
| **4. Rules engine for all procedures** | Grew the rules from lumbar MRI to **8 procedure groups and 15 codes**. Introduced **three-valued logic** (a missing fact is "not documented", not "failed"), the **knee gray zone** (a case that needs a clinician's judgment goes to a person), labeled **team assumptions**, and a list of policy provisions our data **cannot** check, shown with every assessment. | `src/agent/evaluate_claim.py`, `config/criteria_rules.yaml`, `test_rules.py` |
| **5. Agent graph, tools, MCP and credit safety** | Built the LangGraph agent with the same logic in a plain Python runner, a tools adapter (direct calls or MCP), **MCP server 3** (simulated submission and status), a fallback MCP server, and the **credit guard** for AI letters. Set up Groq and ran one real AI letter through all 10 checks. | `src/agent/`, `src/mcp_servers/` |
| **6. Quality gates** | Wrote `preflight_check.py` (one command that checks the whole project), `check_new_data.py` (data report), and `scripts/apply_designed_cases.py` (74 designed test claims). | See section 6 |
| **7. Independent evaluation** | Built the evaluation tools, then ran the labeling with two teammates (section 7). | `src/agent/eval_tools.py` |

---

## 2. The system, in plain words

**How a request is assessed.** The agent gives **one of four assessments** and sends the request to **one of three next steps**.

| Assessment | Meaning |
|---|---|
| `MEETS_CRITERIA` | Every rule that can be checked is met |
| `NEEDS_DOCS` | A fact the rules need is missing |
| `DOES_NOT_MEET_CRITERIA` | At least one policy rule is clearly not met |
| `NOT_ASSESSED` | No policy applies, or a person's judgment is needed |

| Next step | Meaning |
|---|---|
| `READY_TO_SUBMIT` | A person can send it |
| `REQUEST_DOCUMENTATION` | Ask for the missing documents |
| `HUMAN_REVIEW` | A person looks at it first |

Every `NOT_ASSESSED` goes to `HUMAN_REVIEW`. The words approved, denied and rejected never appear in the app, the letters or the agent's output, and a check enforces it.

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

Real prior-authorization answers use the X12 278 standard; the real route would be Da Vinci PAS (FHIR). We did not build that, and the README says so.

**Letters and credit safety.** The free template letter is the default and is checked every time with 10 checks (Yashasvi's code). An AI-written letter is produced only when asked, and any letter that fails a check is replaced by the template. The credit guard counts every real AI call in `analysis/llm_usage_log.csv`, stops at **13**, and does not count requests that never reached the provider. One real AI letter (Groq, `openai/gpt-oss-120b`) passed all 10 checks (1 of 13 calls used).

---

## 3. Decisions I made, and why

1. **The agent assesses; a person decides.** "A person makes the final decision" is the wording everywhere (app, PDF, letter footer), and `preflight_check.py` enforces it.
2. **A missing fact is not a failure.** It asks for documents (`NEEDS_DOCS`) instead of rejecting.
3. **A policy failure beats missing facts; a failed team assumption does not look like a policy failure.** It goes to a person, with its own reason.
4. **The age-18 rule stays, labeled as a team assumption**, because no policy states it.
5. **A red flag counts only where the policy lists one** (lumbar MRI, knee MRI). Injection and total knee have none.
6. **Total knee needs 13 weeks** (the policy's 3 months).
7. **Emergency and urgent exceptions are shown as "not checked"**, never silently ignored.
8. **The commercial lumbar "surgery candidate" criterion is written but switched off**, so its effect can be measured against independent labels and not tuned beforehand.
9. **AI is optional, free is the default, and the cap is 13 calls.**
10. **I do not label the evaluation, and I am not a reviewer of record.** I own the rules, so the labels come from two teammates; I compared them with the policy text and gave feedback, and every correction is recorded.

---

## 4. Problems I found and fixed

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
| The clinical values of the older claims are empty in the final data | The first review of the labeled claims | Documented as a limit (section 8) |

---

## 5. How I worked with the team

- **Nancy** (data) and **Yashasvi** (policy search, letters, app) built the layers my part sits between. I checked my rules against their real tables and policies and reported what I found.
- **Yashasvi** built the citation checker that exposed a wrong rule, and flagged that the designed and already-seen claims did not belong in the independent test.
- **Nancy** raised the independence question for the evaluation, which led to the final process: teammates label, teammates cross-review, I only score.
- The shared result keys (`decision`, `decision_reason`, `routing`) are a **contract**: they change only if all three of us agree, and a test fails if one changes.

---

## 6. How the work is checked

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

---

## 7. The independent evaluation

Testing rules on data built from the rules would prove little, so the evaluation follows six rules:

1. **Claims are chosen from the data only**, about 4 per procedure group plus edge cases (a red flag, an empty value, a Medicare patient outside region JK, an office visit). The sheet never runs the agent.
2. **The 74 designed claims and every claim whose agent answer a labeler had seen are left out.**
3. **Teammates write every label from the policy text before the agent runs.** Nancy and Yashasvi each labeled a balanced share of whole procedure groups. I did not label and was not a reviewer of record.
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

Commands: `python src/agent/eval_tools.py sheet`, `guide`, `split`, `merge`, `score <file> --save --lock`, `latency --save`.

---

## 8. Limits, stated honestly

- **All data and policies are synthetic.** Nothing here says anything about a real payer.
- **The clinical values of the older claims are empty in the final data.** All 35 sampled claims had none, so most labels test whether missing facts lead to a request for documents, plus the weeks, red-flag and payer rules. The clinical rules are tested on the 74 designed claims and in `test_rules.py`. The older values are in git history.
- **The evaluation is internal and small.** The labelers are teammates, not outside experts; they received two rounds of feedback on policy misreadings from the rules' owner (me); the agent was never run on the claims before labeling.
- **The commercial lumbar surgery-candidate criterion is written but switched off**, so the agent does not check it yet. **The independent evaluation found this gap:** four of its five disagreements are lumbar claims where the policy needs a surgery-candidate fact that is empty. The policy has this criterion, so this is a known gap, not a hidden one.
- **MCP server 3 is simulated.** Real answers use X12 278; the real route is Da Vinci PAS.
- **Some rules are interpretations or team assumptions**, and they are labeled that way.
- **I did not build** the appeal-draft step (Day 1, step 7) or a real claims server (server 1).

---

## 9. Check my part in 5 minutes

```bash
python src/setup_duckdb.py                           # builds the database; expect 604 claims
python src/agent/agent_graph.py C10001               # John: DOES_NOT_MEET_CRITERIA, HUMAN_REVIEW
python test_rules.py                                 # ALL CHECKS PASSED
python test_agent_graph.py --mcp                     # ALL CHECKS PASSED (servers 2 and 3 over MCP)
python check_new_data.py --designed                  # 74 of 74 behave as designed
python preflight_check.py                            # 0 failures
python src/agent/eval_tools.py latency               # time per step and per assessment
```

On macOS or Linux, write `python3` instead of `python`. Setting `LLM_PROVIDER=none` in front of a command guarantees that no AI credits are used; nothing here calls an AI model unless you ask for it.

---

## 10. Files I own

| File | What it is |
|---|---|
| `src/agent/evaluate_claim.py` | The rules engine |
| `config/criteria_rules.yaml` | The 26 rules, each with its basis and its policy section |
| `src/agent/agent_graph.py` | The 7-step LangGraph agent and its plain runner |
| `src/agent/agent_tools.py` | Direct calls or MCP; simulated submission |
| `src/agent/llm_guard.py` | The credit guard |
| `src/agent/eval_tools.py` | Labeling sheet and guide, split and merge, scoring with a lock, timing |
| `src/mcp_servers/submission_server.py`, `submission_core.py`, `mini_mcp.py` | MCP server 3 and the fallback server |
| `scripts/apply_designed_cases.py`, `analysis/designed_cases.csv` | The 74 designed test claims and what each must do |
| `preflight_check.py`, `check_new_data.py` | Whole-project check and data report |
| `try_live_letter.py`, `check_groq_limit.py` | One real AI letter, and a check of the Groq limits |
| `test_rules.py`, `test_evaluate_claim.py`, `test_agent_graph.py`, `test_evaluation_tools.py`, `src/mcp_servers/test_submission_server.py` | The 352 checks |
| `docs/mcp_design.md` | The MCP design, and why three servers |

---
