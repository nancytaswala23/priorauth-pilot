"""
evaluate_claim() -- the agent's assessment of one claim (owner: Rekha)

    from evaluate_claim import evaluate_claim
    result = evaluate_claim("C10001")

The agent ASSESSES. It never approves or denies: only the insurer does.
Decisions: MEETS_CRITERIA | NEEDS_DOCS | DOES_NOT_MEET_CRITERIA, plus NOT_ASSESSED when there is
nothing to assess against (no policy for the payer/region, or the procedure is not in our library).

Flow (steps 1-4 of the 7-step loop):
    1. read the claim, patient, clinical fields and diagnosis history from DuckDB
    2. retrieve_policy(procedure, payer, state)                     (Yashasvi)
    3. run the rules in config/criteria_rules.yaml for this procedure and payer
    4. decide + route (Day 1 decisions, section 4)

Rules use THREE-VALUED logic: a field that is NULL ("not documented") makes a rule MISSING, not
FAIL, unless the answer is already decided (true OR NULL is true; false AND NULL is false).

The rule logic (evaluate_case) is a pure function with no database or search dependency, so it
can be tested on its own (see test_rules.py).
"""

import ast
import operator
import os
import sys
from functools import lru_cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = REPO_ROOT / "config" / "criteria_rules.yaml"
DB_PATH = Path(os.environ.get("PRIORAUTH_DB", REPO_ROOT / "priorauth.duckdb"))

# rule results
PASS, FAIL, MISSING = "PASS", "FAIL", "MISSING"
# decisions
MEETS, NEEDS_DOCS, DOES_NOT_MEET = "MEETS_CRITERIA", "NEEDS_DOCS", "DOES_NOT_MEET_CRITERIA"
# TEAM DECISION (Day 1 section 4 shows "-" / "Not assessed" for these two rows): one extra value for
# "nothing to assess against". Change this one constant if the team prefers another word.
NOT_ASSESSED = "NOT_ASSESSED"
# routing (Step 5 vocabulary). There is deliberately no "auto approve": the agent can only recommend
# submitting; the insurer decides.
READY_TO_SUBMIT, REQUEST_DOCS, HUMAN_REVIEW = "READY_TO_SUBMIT", "REQUEST_DOCUMENTATION", "HUMAN_REVIEW"


# ============================================================ config
_RULES_CACHE = {}


def load_rules(path=RULES_PATH):
    """Read criteria_rules.yaml (re-read only when the file changes)."""
    p = Path(path)
    mtime = p.stat().st_mtime
    hit = _RULES_CACHE.get(str(p))
    if hit and hit[0] == mtime:
        return hit[1]
    with open(p, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    _RULES_CACHE[str(p)] = (mtime, cfg)
    return cfg


def find_group(cfg, code):
    """The rule group (e.g. lumbar_mri) that covers a procedure code, or None."""
    for name, group in cfg["procedures"].items():
        if str(code) in [str(c) for c in group.get("procedure_codes", [])]:
            return name, group
    return None, None


# ============================================================ three-valued rule logic
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
        ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def _tv(value):
    """True / False / None (None means 'not documented')."""
    return None if value is None else (value if isinstance(value, bool) else bool(value))


def _compare(op, a, b):
    if a is None or b is None:
        return None
    if isinstance(op, ast.In):
        return a in b
    if isinstance(op, ast.NotIn):
        return a not in b
    return _CMP[type(op)](a, b)


def _ev(node, env):
    if isinstance(node, ast.Expression):
        return _ev(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise KeyError(f"unknown field in rule: {node.id}")
        return env[node.id]
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_ev(e, env) for e in node.elts]
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env)
        if isinstance(node.op, ast.Not):
            return None if _tv(v) is None else (not _tv(v))
        if isinstance(node.op, ast.USub):
            return None if v is None else -v
        raise ValueError("unsupported operator in rule")
    if isinstance(node, ast.BoolOp):
        vals = [_tv(_ev(v, env)) for v in node.values]
        if isinstance(node.op, ast.And):
            return False if any(v is False for v in vals) else (None if any(v is None for v in vals) else True)
        return True if any(v is True for v in vals) else (None if any(v is None for v in vals) else False)
    if isinstance(node, ast.Compare):
        left, result = _ev(node.left, env), True
        for op, comp in zip(node.ops, node.comparators):
            right = _ev(comp, env)
            r = _compare(op, left, right)
            result = False if (result is False or r is False) else (None if (result is None or r is None) else True)
            left = right
        return result
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "any"
            and len(node.args) == 1 and isinstance(node.args[0], ast.GeneratorExp)):
        gen = node.args[0]
        comp = gen.generators[0]
        items = _ev(comp.iter, env)
        if items is None:
            return None
        vals = [_tv(_ev(gen.elt, {**env, comp.target.id: item})) for item in items]
        return True if any(v is True for v in vals) else (None if any(v is None for v in vals) else False)
    raise ValueError(f"unsupported expression in rule: {ast.dump(node)[:60]}")


@lru_cache(maxsize=None)
def _parse(expr):
    return ast.parse(expr, mode="eval")


def eval_expr(expr, env):
    """Evaluate a rule expression to True / False / None with three-valued logic."""
    return _tv(_ev(_parse(expr), env))


def rule_fields(expr):
    """Field names a rule reads, in the order they appear."""
    tree = _parse(expr)
    bound = {g.target.id for n in ast.walk(tree) if isinstance(n, ast.GeneratorExp) for g in n.generators}
    names = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in bound and n.id != "any"]
    out = []
    for n in sorted(names, key=lambda n: (n.lineno, n.col_offset)):
        if n.id not in out:
            out.append(n.id)
    return out


# ============================================================ values and wording
def _to_bool(v):
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip().lower()
        return True if s in ("true", "t", "1", "yes", "y") else False if s in ("false", "f", "0", "no", "n") else None
    return bool(v)


def _coerce(value, kind):
    """Turn a database / CSV value into the type the rules expect (None stays None)."""
    if value is None:
        return None
    try:
        if kind == "bool":
            return _to_bool(value)
        if kind == "int":
            return int(float(value))
        if kind == "number":
            return float(value)
        if kind == "list":
            return list(value)
        if kind == "str":
            s = str(value).strip()
            return s or None
    except (TypeError, ValueError):
        return None
    return value


def fmt_value(v):
    if v is None:
        return "not documented"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v) or "none"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class _Safe(dict):
    def __missing__(self, key):
        return "not documented"


def render(template, env):
    return template.format_map(_Safe({k: fmt_value(v) for k, v in env.items()}))


def build_env(case, cfg):
    """Everything a rule can read, converted to the right types."""
    env = {name: _coerce(case.get(name), spec.get("type")) for name, spec in cfg["fields"].items()}
    env["diagnosis_codes"] = list(case.get("diagnosis_codes") or [])
    return env


def _label(cfg, field):
    return (cfg["fields"].get(field) or {}).get("label", field)


# ============================================================ the assessment (pure)
def start_result(case, policy, cfg):
    """Step 1: the empty assessment (identity, inputs, admin elements, the policy). Returns (result, group, env)."""
    code, payer = str(case["procedure_code"]), str(case["payer"])
    group_name, group = find_group(cfg, code)
    env = build_env(case, cfg)
    pos = case.get("place_of_service")
    pos = str(pos).strip() if pos not in (None, "") else None

    result = {
        "claim_id": case.get("claim_id"), "patient_id": case.get("patient_id"),
        "procedure_code": code, "payer": payer, "state": case.get("state"),
        "rule_group": group_name,
        "inputs": {"patient_age": env["patient_age"], "diagnosis_codes": env["diagnosis_codes"],
                   "diagnosis_code": case.get("diagnosis_code"),     # THIS claim's own code (diagnosis_codes is the history)
                   "conservative_treatment_weeks": env["conservative_treatment_weeks"],
                   "red_flag_present": env["red_flag_present"], "place_of_service": pos},
        "rules": [], "not_evaluated": [], "warnings": [], "review_flags": [],
        "assessment": None, "assessment_reason": "", "routing": None,
        "admin": _admin(code, pos, group, policy), "policy": policy,
    }
    return result, group, env


def mark_not_assessed(result, policy, group):
    """Step 2 (only when there is nothing to assess against): sets NOT_ASSESSED and the routing.
    Returns True if the claim was marked, False if there is a policy and rules to apply."""
    code = result["procedure_code"]
    # Nothing to assess against. An empty result is NEVER read as "no requirements".
    if not policy.get("found"):
        reason = policy.get("reason") or ("not_in_library" if "not in our policy library" in (policy.get("message") or "")
                                          else "no_policy_for_payer_region")
        if reason == "not_in_library":
            result.update(assessment=NOT_ASSESSED, routing=HUMAN_REVIEW,
                          assessment_reason=f"Not assessed: procedure {code} is not in our policy library, so it may "
                                          f"not require prior authorization. Routed to a person to confirm.")
        else:
            why = (policy.get("message") or "No policy found.").replace(" Route to human review.", "").strip()
            result.update(assessment=NOT_ASSESSED, routing=HUMAN_REVIEW,
                          assessment_reason=f"Not assessed: {why} Routed to a human, because a missing policy is never "
                                          f"read as 'no requirements'.")
        return True
    if group is None:
        result.update(assessment=NOT_ASSESSED, routing=HUMAN_REVIEW,
                      assessment_reason=f"Not assessed: a policy was found, but no rules are defined for procedure "
                                      f"{code}. Routed to a human.")
        return True
    return False


def apply_rules(result, case, policy, cfg, group, env):
    """Step 3: run every rule that applies to this procedure and payer; fills rules, not_evaluated, inputs."""
    code, payer = result["procedure_code"], result["payer"]
    section_ids = {s["chunk_id"] for s in policy.get("sections", [])}
    cites_key = f"{payer.lower()}_cites_chunk"
    inactive = []
    used_fields = []

    for r in group["rules"]:
        if payer not in r.get("applies_to", [payer]):
            continue                                    # rule is scoped to another payer
        if r.get("procedure_codes") and code not in [str(c) for c in r["procedure_codes"]]:
            continue                                    # rule is scoped to other codes
        if r.get("active") is False:
            inactive.append(r)                          # written, waiting for data
            continue
        fields = rule_fields(r["rule"])
        when_missing = []
        if r.get("when"):
            applies = eval_expr(r["when"], env)
            if applies is False:
                continue                                # does not apply to this claim
            if applies is None:
                when_missing = [f for f in rule_fields(r["when"]) if env.get(f) is None]
            fields = fields + [f for f in rule_fields(r["when"]) if f not in fields]
        value = None if when_missing else eval_expr(r["rule"], env)
        res = PASS if value is True else FAIL if value is False else MISSING

        via = None
        if res == PASS and "red_flag_present" in fields:
            if eval_expr(r["rule"], {**env, "red_flag_present": False}) is not True:
                via = "red_flag_exception"
        missing = [f for f in fields if env.get(f) is None] if res == MISSING else []
        cites = list(r.get(cites_key) or (r.get("cites_chunk") or []))
        absent = [c for c in cites if c not in section_ids]
        if absent:
            result["warnings"].append(f"Rule '{r['id']}' cites chunk(s) not in the retrieved policy: {absent}")
        for f in fields:
            if f not in used_fields:
                used_fields.append(f)
        # "Gray zone": the rule passes, but this combination depends on clinical judgment, so a person decides.
        # Only flagged when the condition is documented and true (an empty field never triggers it).
        judgment_text = None
        if res == PASS and r.get("review_when") and eval_expr(r["review_when"], env) is True:
            judgment_text = r.get("review_text") or "this case needs clinical judgment"
            result["review_flags"].append({"rule_id": r["id"], "text": judgment_text})
        result["rules"].append({
            "rule_id": r["id"], "rule": r["rule"], "description": r.get("description") or r["rule"],
            "basis": r["basis"], "result": res, "via": via,
            "observed": "; ".join(f"{_label(cfg, f)}: {fmt_value(env.get(f))}" for f in fields),
            "missing_fields": missing,
            "why": render(r["fail_text"], env) if res == FAIL and r.get("fail_text") else None,
            "cites_chunk": cites, "citations_in_policy": not absent,
            "needs_judgment": judgment_text is not None, "judgment_text": judgment_text,
        })

    for f in used_fields:
        result["inputs"].setdefault(f, env.get(f))
    for item in group.get(f"{payer.lower()}_not_evaluated", []):
        result["not_evaluated"].append({"item": item, "basis": "team_assumption"})
    for r in inactive:
        note = r.get("inactive_note", "rule written; waiting for data")
        result["not_evaluated"].append({"item": f"{r['description']} ({note})", "basis": "team_assumption"})
    if code in [str(c) for c in group.get("assumed_codes", [])] and group.get("procedure_code_assumption"):
        result["not_evaluated"].append({"item": group["procedure_code_assumption"], "basis": "team_assumption"})

    return result


def decide(result, cfg, group):
    """Step 4: the decision and routing (Day 1 section 4). Fills decision, decision_reason, routing."""
    _decide(result, cfg, group, result["payer"])
    return result


def evaluate_case(case, policy, rules_cfg=None):
    """Assess one case. `case` needs: claim_id, patient_id, procedure_code, payer, state, patient_age,
    diagnosis_codes, conservative_treatment_weeks, red_flag_present, and any clinical fields the
    procedure's rules read (missing ones count as 'not documented'). `policy` is retrieve_policy()'s
    output. Returns the full result dict. The four steps below are also what the agent graph calls."""
    cfg = rules_cfg or load_rules()
    result, group, env = start_result(case, policy, cfg)
    if mark_not_assessed(result, policy, group):
        return result
    apply_rules(result, case, policy, cfg, group, env)
    return decide(result, cfg, group)


def _decide(result, cfg, group, payer):
    """Day 1 decisions, section 4."""
    rules = result["rules"]
    numbered = list(enumerate(rules, 1))
    policy_fail = [(i, r) for i, r in numbered if r["result"] == FAIL and r["basis"] != "team_assumption"]
    assume_fail = [(i, r) for i, r in numbered if r["result"] == FAIL and r["basis"] == "team_assumption"]
    missing = [(i, r) for i, r in numbered if r["result"] == MISSING]

    if policy_fail:
        text = ("Does not meet the policy criteria. "
                + "; ".join(f"Rule {i}: {r['why'] or r['description']}" for i, r in policy_fail) + ".")
        note = group.get(f"{payer.lower()}_fail_note")
        if note:
            text += " " + note
        decision, routing = DOES_NOT_MEET, HUMAN_REVIEW
    elif missing:
        asked = "; ".join(f"Rule {i}: {', '.join(_label(cfg, f) for f in r['missing_fields'])}" for i, r in missing)
        text = f"More documentation is needed before this can be assessed. Missing: {asked}."
        decision, routing = NEEDS_DOCS, REQUEST_DOCS
    elif result["review_flags"]:
        where = {r["rule_id"]: i for i, r in numbered}
        text = ("Needs a person's judgment. "
                + "; ".join(f"Rule {where[f['rule_id']]}: {f['text']}" for f in result["review_flags"])
                + ". The other checks found no policy failure.")
        if assume_fail:
            text += f" A team-assumption rule also failed: {assume_fail[0][1]['why'] or assume_fail[0][1]['description']}."
        decision, routing = NOT_ASSESSED, HUMAN_REVIEW
    elif assume_fail:
        i, r = assume_fail[0]
        text = (f"No policy criterion failed, but a team-assumption rule did: {r['why'] or r['description']}. "
                f"Routed to a human instead of reporting a policy failure.")
        decision, routing = NEEDS_DOCS, HUMAN_REVIEW
    else:
        exc = [f"Rule {i}" for i, r in numbered if r["via"] == "red_flag_exception"]
        text = f"Meets the criteria that can be checked ({len(rules)} of {len(rules)} rules passed"
        text += f"; {' and '.join(exc)} via the red-flag exception)." if exc else ")."
        if result["not_evaluated"]:
            text += " Some policy items could not be checked with our data (listed below)."
        decision, routing = MEETS, READY_TO_SUBMIT
    result.update(assessment=decision, routing=routing, assessment_reason=text)


def _admin(code, place_of_service, group, policy):
    """Administrative elements. Duration and follow-up are TEAM ASSUMPTIONS (Day 1, section 6.4):
    no policy states them. The value must read '<number> days' for the letter's checks."""
    adm = (group or {}).get("admin") or {}
    doc = next((s["chunk_id"] for s in (policy or {}).get("sections", [])
                if s["chunk_id"].endswith("::documentation_requirements")), None)
    return {
        "billing_code": code,
        "place_of_service": place_of_service,
        "auth_duration": {"value": adm.get("auth_duration"), "basis": "team_assumption"},
        "follow_up_plan": {"value": adm.get("follow_up_plan"), "basis": "team_assumption"},
        "documentation_chunk": doc,   # fetched directly by chunk id, not by search
    }


# ============================================================ data access
def _fetch_dict(con, sql, params=()):
    cur = con.execute(sql, list(params))
    row = cur.fetchone()
    if row is None:
        return None
    return {str(d[0]).lower(): v for d, v in zip(cur.description, row)}


def load_case(claim_id, con):
    """Read one claim + its patient from DuckDB (tables `claims`, `patients`), the clinical fields
    from `claim_clinical` if that table exists, and the diagnosis codes from the patient's claims dated
    on or before this claim's date_of_service. Returns None if the claim does not exist."""
    base = _fetch_dict(
        con, "SELECT c.*, p.age AS patient_age, p.gender, p.state, p.insurance "
             "FROM claims c JOIN patients p ON p.patient_id = c.patient_id WHERE c.claim_id = ?", [claim_id])
    if base is None:
        return None
    hist = con.execute(
        "SELECT DISTINCT diagnosis_code FROM claims WHERE patient_id = ? AND date_of_service <= ? "
        "ORDER BY diagnosis_code", [base["patient_id"], base["date_of_service"]]).fetchall()
    codes = [h[0] for h in hist if h[0]] or ([base["diagnosis_code"]] if base.get("diagnosis_code") else [])
    try:                                  # not there yet until Nancy adds it: every clinical field is then NULL
        clinical = _fetch_dict(con, "SELECT * FROM claim_clinical WHERE claim_id = ?", [claim_id]) or {}
    except Exception:  # noqa: BLE001
        clinical = {}
    case = {**{k: v for k, v in clinical.items() if k != "claim_id"}, **base}
    case.update(procedure_code=str(base["procedure_code"]), payer=base["insurance"], diagnosis_codes=codes)
    return case


def _import_retrieve_policy():
    sys.path.insert(0, str(REPO_ROOT / "src" / "rag"))
    from retrieve_policy import retrieve_policy  # noqa: E402
    return retrieve_policy


def evaluate_claim(claim_id, con=None):
    """Assess one claim. Pass `con` (an open DuckDB connection) to reuse one; otherwise the demo database
    at PRIORAUTH_DB (default: <repo>/priorauth.duckdb) is opened with the default config, the same as
    the app, to avoid DuckDB's config-mismatch error."""
    opened = None
    if con is None:
        import duckdb
        con = opened = duckdb.connect(str(DB_PATH))
    try:
        case = load_case(claim_id, con)
    finally:
        if opened is not None:
            opened.close()
    if case is None:
        return {"claim_id": claim_id, "assessment": NOT_ASSESSED, "routing": HUMAN_REVIEW,
                "assessment_reason": f"Not assessed: claim {claim_id} was not found in the database.",
                "rules": [], "not_evaluated": [], "warnings": [], "admin": {}, "inputs": {},
                "policy": {"found": False}}
    policy = _import_retrieve_policy()(case["procedure_code"], case["payer"], case["state"])
    return evaluate_case(case, policy)


if __name__ == "__main__":
    import json
    print(json.dumps(evaluate_claim(sys.argv[1] if len(sys.argv) > 1 else "C10001"), indent=2, default=str))


