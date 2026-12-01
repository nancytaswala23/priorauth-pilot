# Adjudication of the disagreements between the agent and the locked labels

The labels in `analysis/labeled_test_set.csv` are locked (`analysis/labeled_test_set.lock`) and are **not changed**. This file records, for each disagreement, who was right according to the policy text. A wrong rule is fixed (or listed as a known gap) and the label stays; a wrong label is recorded here with who decides and why, and both scores are reported.

**Status:** proposed by the rules owner's side. Each decision needs confirmation by the labeler and the reviewer of that row. They decide from the policy text, not from this file.

## Scores

| | Decision correct | Next step correct | Failed rules correct | All checks correct |
|---|---|---|---|---|
| First-pass labels (before any feedback) | 28 of 35 (80%) | 28 of 35 (80%) | 28 of 35 (80%) | 25 of 35 (71%) |
| Final labels (after the policy re-check; reported score) | 30 of 35 (86%) | 30 of 35 (86%) | 35 of 35 (100%) | 30 of 35 (86%) |
| Final labels with the one adjudicated label (C10382) | 31 of 35 (89%) | 31 of 35 (89%) | 35 of 35 (100%) | 31 of 35 (89%) |

12 of the 35 claims have no policy (Medicare outside the one lumbar policy, and office visits); the agent got all 12 right. On the **23 claims that do have a policy**, the final labels give 18 of 23 correct (78%), and 19 of 23 (83%) after adjudication.

## The five disagreements in the final labels

| Claim | Label | Agent | Who is right | Why (policy text) | Decided by |
|---|---|---|---|---|---|
| C10187 (lumbar MRI, 10 weeks, no red flag) | NEEDS_DOCS | MEETS_CRITERIA | **Label** | Criterion 1 needs 6 weeks **and** that "the member is a candidate for surgery or interventional treatment". That fact is empty. The agent does not check this criterion yet (rule `lumbar_r2` is written but switched off). | Nancy (labeler), Yashasvi (reviewer) |
| C10120 (lumbar MRI, 12 weeks, no red flag) | NEEDS_DOCS | MEETS_CRITERIA | **Label** | Same | Nancy, Yashasvi |
| C10305 (lumbar MRI, 8 weeks, no red flag) | NEEDS_DOCS | MEETS_CRITERIA | **Label** | Same | Nancy, Yashasvi |
| C10204 (lumbar MRI, 12 weeks, no red flag) | NEEDS_DOCS | MEETS_CRITERIA | **Label** | Same | Nancy, Yashasvi |
| C10382 (knee MRI, red flag, 5 weeks) | MEETS_CRITERIA | NEEDS_DOCS | **Agent** | Precertification Requirements: "Weight-bearing knee X-rays must be completed before the MRI request is submitted, except when an acute ligament injury is suspected." That applies to every request, and the X-ray is not documented. The label treated the red flag as enough and overlooked this requirement. | Yashasvi (labeler), Nancy (reviewer) |

## What the evaluation found

1. **A real gap in the agent:** with the surgery-candidate rule switched off, the agent reports `MEETS_CRITERIA` for commercial lumbar claims at 6 or more weeks when it cannot tell whether the member is a candidate. Four of the five disagreements are this. The fix is to switch the rule on; with the fact empty, those claims would then ask for documentation, as the labels expect. This was deliberately **not** done before scoring, so that the effect could be measured first.
2. **A label error** (C10382), which the agent got right.
3. **The first-pass labels** had 10 disagreements, and 9 of them were labeling mistakes (thresholds taken from somewhere other than the policy, a red-flag exception where the policy has none, weeks mixed up with months). Two first-pass agreements (C10187, C10120) were right only by accident: the first-pass label was `MEETS` for the wrong reason, which hid the lumbar gap above.

## Limits

- 35 claims is a small sample, and 12 of them are the easy "no policy" case.
- The sampled claims have no clinical values, so the test mostly covers missing-fact handling, treatment weeks, red flags and payer/region rules.
- The labelers are teammates, and received two rounds of policy feedback from the rules owner. The agent was never run on these claims before the labels were written.
