# Policy Retrieval (RAG) Design

Owner: Yashasvi · Code: `src/rag/rag_pipeline.py`, `src/rag/retrieve_policy.py` · Config: `config/chunking_strategy.yaml`

## What this component does

Given a question such as "How many weeks of conservative treatment does Medicare require before a lumbar MRI?", it returns the policy sections that answer it, with payer, jurisdiction, section name and source file attached. The agent uses these sections as evidence for each rule it checks. It does not make the coverage decision itself. When a question is not answered by any policy, it says so instead of returning the closest section.

## Current status

| Item | Status |
|------|--------|
| 8 synthetic policies, 7 procedures, 46 chunks | Working |
| Section-based chunking (with `skip_sections`) | Working |
| Embeddings (all-MiniLM-L6-v2) + FAISS index | Working |
| Cross-encoder reranking (default on) | Working |
| Hybrid search (keyword + embeddings) | Implemented, tested, not default |
| Filters: payer, procedure code, jurisdiction, state → jurisdiction | Working |
| Retrieval evaluation (22 own + 39 blind questions) | Working |
| "Not covered by policy" detection (reranker threshold, LLM check) | Working; LLM check used in the app |
| `reason` field (found / not_in_library / no_policy_for_payer_region) | Working |
| MCP server 2 (`src/mcp_servers/policy_server.py`) | Working, tested over stdio |
| Citation check against `criteria_rules.yaml` | Working (0 missing) |
| Policy metadata export for the Snowflake POLICIES table | Working |
| Policy documents | **Synthetic**, written by the team (real payer policies carry an AMA CPT license) |

## Policies

| Policy | Payer | Procedure codes | Jurisdiction |
|---|---|---|---|
| Lumbar spine MRI (LCD-style) | Medicare | 72148, 72149, 72158 | JK |
| Lumbar spine MRI | SampleCommercial | 72148, 72149, 72158 | national |
| Cervical spine MRI | SampleCommercial | 72141 | national |
| Knee MRI | SampleCommercial | 73721 | national |
| Brain MRI | SampleCommercial | 70551, 70553 | national |
| Lumbar epidural steroid injection | SampleCommercial | 62323, 64483 | national |
| Total knee arthroplasty | SampleCommercial | 27447 | national |
| Sleep apnea testing + CPAP | SampleCommercial | 95806, G0399, 95810, 95811, E0601 | national |

"SampleCommercial" is a fictional payer. Commercial policies share one layout (Precertification, Medical Necessity Criteria, Not Medically Necessary, Experimental/Investigational, Documentation Requirements, Background), modeled on how insurers structure clinical policy bulletins. No insurer text was copied. Procedure codes are listed by number with plain-language labels only.

## Pipeline

1. **Load** each policy file listed in the YAML config.
2. **Chunk** each file at its own section headings. Headings listed under `skip_sections` (Codes, Policy History) end a section but are not indexed. Text before the first heading (title, disclaimer) is skipped. Sections over 180 words are split into overlapping windows.
3. **Embed** each chunk with all-MiniLM-L6-v2 (384 dimensions), with payer and section name prefixed.
4. **Store** vectors in a FAISS `IndexFlatIP` (exact cosine similarity).
5. **Search**: rank all chunks, filter by payer, procedure code and jurisdiction, keep the top 10.
6. **Rerank**: a cross-encoder (ms-marco-MiniLM-L-6-v2) reads the question and each candidate together and reorders them. Scores are raw relevance scores, not percentages, and can be negative; only the order matters.

Each chunk has a stable ID, `policy_id::section_slug` (e.g. `medicare_lcd_lumbar_mri::red_flag_conditions`), which rules in `criteria_rules.yaml` cite.

## Why these choices

**Section-based chunking.** Policies are already organized into sections that each answer one kind of question, so splitting there keeps a criterion together with its conditions.

**FAISS.** Free, local, no server. Exact search is fine at tens of chunks.

**all-MiniLM-L6-v2.** Small, CPU-friendly, matches by meaning rather than shared words.

**Reranking.** Embeddings compare the question and each section separately. A cross-encoder reads them together, which should capture intent better. It was best on our own questions and was chosen as the default before the blind test; on blind questions it ties plain embeddings (see below).

**Region filter.** Medicare rules can differ by MAC jurisdiction. If no policy exists for a patient's region, the search returns nothing rather than another region's rules, and the agent routes the case to a human. `--state` converts a patient's state to its jurisdiction using `config/state_jurisdiction.yaml`.

## Evaluation results

### Own test set (22 questions)

8 "easy" (reuse policy wording), 14 "hard" (reworded the way a clinician would ask). A hit means the expected section is returned.

| Method | Section names | Easy @1 | Easy @3 | Hard @1 | Hard @3 | All @1 | All @3 |
|---|---|---|---|---|---|---|---|
| Keyword (TF-IDF) | yes | 7/8 | 8/8 | 7/14 | 12/14 | 14/22 | 20/22 |
| Keyword (TF-IDF) | no | 7/8 | 8/8 | 5/14 | 12/14 | 12/22 | 20/22 |
| Embeddings (FAISS) | yes | 5/8 | 8/8 | 10/14 | 13/14 | 15/22 | 21/22 |
| Embeddings (FAISS) | no | 4/8 | 8/8 | 8/14 | 13/14 | 12/22 | 21/22 |
| Hybrid (both) | yes | 7/8 | 7/8 | 9/14 | 13/14 | 16/22 | 20/22 |
| Hybrid (both) | no | 7/8 | 7/8 | 9/14 | 13/14 | 16/22 | 20/22 |
| **Embeddings + rerank** | yes | 7/8 | 8/8 | 11/14 | 13/14 | **18/22** | **21/22** |
| Hybrid + rerank | yes | 7/8 | 8/8 | 11/14 | 13/14 | 18/22 | 21/22 |

Findings:
- Keyword search wins when the question reuses policy wording; embeddings win on reworded questions.
- On this set, reranking is best. Compared with plain embeddings it fixed 4 questions and broke 1 ("What records must be sent with the prior authorization request?" now returns Precertification first).
- Embeddings + rerank and Hybrid + rerank score the same because, after the procedure filter, the top 10 candidates contain every section of the policy, so the reranker alone decides the order.
- On this set, section names helped embeddings (15/22 vs 12/22); this did not hold on blind questions.
- Still missed at #1 by the best method: one easy question and three hard ones, including "What paperwork does the surgeon need to send for a knee replacement?", which returns surgery criteria because the documentation section never mentions the knee. The model matches topic, not intent.

### Blind test (39 questions)

To check whether our own questions were too easy, we added 50 questions written without access to the policy files, from five perspectives (patient, doctor, insurance coordinator, caregiver, billing reviewer). The questions are kept exactly as written. 39 can be answered from our policies and are scored; 11 are not covered by any policy and are listed separately. Where two sections genuinely answer a question, either counts as correct. The answer key was written before running the evaluation. Questions and answer key: `config/blind_eval_questions.yaml`.

| Method | Section names | Blind @1 | Blind @3 |
|---|---|---|---|
| Keyword (TF-IDF) | yes | 16/39 | 30/39 |
| Keyword (TF-IDF) | no | 16/39 | 28/39 |
| Embeddings (FAISS) | yes | 23/39 | 34/39 |
| Embeddings (FAISS) | no | 24/39 | 33/39 |
| Hybrid (both) | yes | 21/39 | 34/39 |
| Hybrid (both) | no | 15/39 | 33/39 |
| Embeddings + rerank (default) | yes | 22/39 | 33/39 |
| Hybrid + rerank | yes | 22/39 | 33/39 |

Our own questions overestimated performance:

| Method | Own questions @1 (22) | Blind @1 (39) | Blind @3 (39) |
|---|---|---|---|
| Keyword | 14 (64%) | 16 (41%) | 30 (77%) |
| Embeddings | 15 (68%) | 23 (59%) | 34 (87%) |
| Hybrid | 16 (73%) | 21 (54%) | 34 (87%) |
| Embeddings + rerank | 18 (82%) | 22 (56%) | 33 (85%) |

Findings:
1. **Realistic performance is lower.** On questions written by someone else, the best methods return the correct section first about 56–59% of the time and in the top 3 about 85–87% of the time, compared with 82% at #1 on our own questions.
2. **The reranker's advantage did not carry over.** It was clearly best on our own questions, but on blind questions it ties plain embeddings (22 vs 23 at #1).
3. **We did not change the default based on this test.** Reranking was chosen before the blind test was run. Choosing a method by its blind score would make that score optimistic, so the blind set is kept as an honest held-out measure.
4. **Systematic weakness: documentation questions.** Many misses ask what to submit (e.g. "What documents should we submit to get a knee MRI approved?"). Retrieval matches the procedure topic rather than the documentation intent. For rule checks the agent already knows which section it needs, so it can request `…::documentation_requirements` directly by chunk ID; semantic search matters most for free-text questions.
5. **Coverage gap.** 11 of 50 questions (22%) ask about things no policy contains: appeals, referrals, approval timeframes, CPAP supplies, plan changes. This led to the "not covered" detection below.
6. **Section names:** the earlier benefit does not hold on blind questions (embeddings 23 with vs 24 without), so we make no claim either way.

Caveats: the answer key was written by one person and should be reviewed by a second; 39 questions is still a small sample.

## Detecting questions the policy does not answer

Retrieval always returns the closest section, so the system needs to say "not covered by this policy" when no policy answers a question.

**Method (same for both attempts):** choose or check the method on a **calibration set** only (the 22 built-in questions as "covered" + 10 team-written "not covered" questions in `config/abstain_calibration.yaml`), then evaluate **once** on blind questions. Blind set 1 = the 11 "not covered" questions in `config/blind_eval_questions.yaml`. Blind set 2 = 10 new questions in `config/blind_not_covered_v2.yaml`, written by someone outside the project after both methods were fixed, and checked against all eight policies (the fairest test).

| Method | Blind covered answered (39) | Not covered caught, set 1 (11) | Not covered caught, set 2 (10, new) |
|---|---|---|---|
| Reranker score threshold | 39 (100%) | 1 (9%) | not tested |
| **LLM answerability check** | 25 (64%) | **11 (100%)** | **10 (100%)** |

**Attempt 1: reranker score threshold.** If the top reranker score is below a threshold (chosen on the calibration set: −8.74), report "not covered". It cannot separate the two groups: covered (−10.5 to 8.1) and not-covered (−11.3 to −0.6) scores overlap, because scores depend on wording as well as relevance. Some unanswerable questions (e.g. resubmitting after a denial) closely resemble real sections such as Documentation Requirements. Results: `analysis/abstain_eval.txt`.

**Attempt 2: LLM answerability check.** The question and the top 3 retrieved sections go to Groq (`openai/gpt-oss-120b`, temperature 0) with a **generic** prompt: does this text directly state the answer? The prompt lists no topics (costs, appeals…), so it is not tuned to any test set. On the calibration set it answered 20/22 covered questions and caught 10/10 uncovered ones. Results: `analysis/abstain_llm_eval.txt`.

Findings:
- The LLM check caught every unanswerable question, including all 10 in the new set.
- It wrongly flagged 14 of 39 answerable blind questions. About 10 require **applying** a criterion to a situation ("two months of back pain" against a 6-week rule); the prompt asks whether the text "directly states" the answer, which is too strict. The calibration questions were phrased like the policies and passed, the same "own questions flatter the method" effect as in retrieval.
- 2–3 flags were really **retrieval misses** (both knee-replacement documentation questions): the wrong section was retrieved, and the LLM correctly said it did not contain the answer.
- The first full run hit Groq's free-tier limit (8,000 tokens per minute); the complete run used a 15-second pause between calls. The method was not changed between runs.

**Decision:** the app uses the LLM check (`ABSTAIN_METHOD=llm` in `.env`), because a flagged question still shows the closest sections with a warning, while an unflagged uncovered question would present an irrelevant section as an answer. Without an LLM key it falls back to the threshold. A prompt that allows applying criteria must be evaluated on **new** blind questions, not these.

## Interface used by the agent

`retrieve_policy(procedure_code, payer, state, question=None)` in `src/rag/retrieve_policy.py` returns one dict used by the agent, the app and MCP server 2. Besides the policy and its sections, it has:

- `reason`: `found`, `not_in_library` (e.g. office visits; may not need prior authorization) or `no_policy_for_payer_region` (e.g. a Medicare patient outside region JK; routed to a person), so callers no longer parse the message text
- `answers_question`: with a question, whether the policy answers it (LLM check or reranker threshold, see above); `None` without a question

**MCP server 2** (`src/mcp_servers/policy_server.py`) exposes the same function as an MCP tool over stdio and returns the same dict as JSON. It is a thin wrapper, so tests and the agent's default path call the function directly; the agent uses the server when `PA_MCP=1`. It works with mcp 2.x (`mcp.server.mcpserver.MCPServer`) and falls back to the team's `mini_mcp.py`. It never calls an LLM unless a question is passed and `.env` enables it.

## Citation check

`python src/rag/rag_pipeline.py verify-citations` reads `config/criteria_rules.yaml`, checks that every `cites_chunk` exists, and flags codes or numbers in a rule that do not appear in the cited text. Current result: 0 missing. The first run found one rule with no citation (age ≥ 18, now labeled a team assumption) and one rule whose diagnosis code (M54.16) is not in the cited section (a code mapping, labeled as such). Results: `analysis/chunk_citation_verification.txt`.

## Known limitations

- **Small test sets.** 22 self-written questions plus 39 blind questions; 21 blind "not covered" questions. Self-written questions overestimated accuracy (82% vs 56% at #1 on blind questions). The blind answer key should be reviewed by a second person.
- **Documentation questions are a weak spot** (see blind test finding 4).
- **The LLM "not covered" check over-flags:** about a third of answerable blind questions were flagged, mostly ones that need a criterion applied.
- **Synthetic policies.** Realistic in structure but not any real insurer's text; uniform headings make chunking easier than real documents would.
- **FAISS has no metadata filtering.** Filters run after ranking; fine at this scale.
- **MiniLM is general-purpose,** not trained on medical text.
- **Only one Medicare region (JK) has a policy.** Medicare patients in other regions get no result by design.
- **State → jurisdiction map** should be verified against the current CMS MAC map.

## How to run

```bash
python -m pip install -r requirements.txt
python src/rag/rag_pipeline.py build                 # chunk + embed + save index
python src/rag/rag_pipeline.py demo                  # 3 example questions
python src/rag/rag_pipeline.py compare               # all methods side by side (own + blind questions)
python src/rag/rag_pipeline.py query "what documents are required" --payer Medicare --state MA
python src/rag/rag_pipeline.py verify-citations      # check criteria_rules.yaml citations
python src/rag/rag_pipeline.py export-metadata       # CSV for the POLICIES table
python src/rag/rag_pipeline.py calibrate-abstain     # "not covered" threshold, calibration set only
python src/rag/rag_pipeline.py eval-abstain          # threshold, blind set (once)
python src/rag/rag_pipeline.py calibrate-abstain-llm # LLM check, calibration set
python src/rag/rag_pipeline.py eval-abstain-llm --sleep 15   # LLM check, blind sets (once; uses free-tier tokens)
python src/rag/retrieve_policy.py 72149 SampleCommercial CA  # one claim's policy, with reason
python src/mcp_servers/test_policy_server.py --mcp   # MCP server 2 over stdio
```

The first run downloads the embedding and reranker models (~180 MB). Without `faiss`/`sentence-transformers`, the script falls back to keyword search and prints a notice.

From Python (e.g. the agent):
```python
from retrieve_policy import retrieve_policy
policy = retrieve_policy("72148", "Medicare", "MA")             # main sections, with reason
answer = retrieve_policy("72148", "Medicare", "MA", "how many weeks of therapy?")  # top 3 + answers_question
```
