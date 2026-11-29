"""
The agent graph (owner: Rekha). Day 1 decisions, section 5.

    from agent_graph import run_agent
    state = run_agent("C10001")                      # a PAState dict; also has every key evaluate_claim() returns

    ingest --> retrieve_policy --(no policy / not in library)--> route
                    |
                    v
             evaluate_rules --> decide --(MEETS_CRITERIA or NEEDS_DOCS)--> draft_letter --> check_letter --> route
                                  \\--(DOES_NOT_MEET_CRITERIA)--------------------------------------------> route

* The agent ASSESSES; a person makes the final decision. Nothing here submits anything.
* Letters: the graph ALWAYS drafts the free template letter and runs the 10 checks. An LLM draft happens only
  if llm_provider is passed in explicitly (e.g. run_agent(id, llm_provider="groq")), and then llm_guard counts
  and caps it. The default never calls an LLM, whatever .env says.
* Every node adds {node, ms, note} to `trace` (time per step).
* Runs on LangGraph when it is installed, and on an identical plain-Python runner when it is not.
* Tools (policy retrieval) go through agent_tools: direct calls by default, MCP when PA_MCP=1.

Command line:   python src/agent/agent_graph.py C10001 [--plain] [--no-letter] [--mcp] [--llm=groq]
                (--llm=groq asks Groq for ONE letter: it is counted in analysis/llm_usage_log.csv and capped)
"""
import sys
import time
from pathlib import Path
from typing import Optional, TypedDict

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (Path(__file__).resolve().parent, REPO_ROOT / "src" / "rag"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import agent_tools  # noqa: E402
import evaluate_claim as ev  # noqa: E402
import llm_guard  # noqa: E402
from letter import DRAFT_FOR, check_letter, draft_letter  # noqa: E402


class PAState(TypedDict, total=False):
    claim_id: str
    claim: dict              # claims + claim_clinical row
    patient: dict            # the patient's fields
    patient_id: str
    procedure_code: str
    payer: str
    state: str               # the patient's state
    policy: dict             # retrieve_policy() output
    rule_group: str
    inputs: dict
    rules: list              # same list as rule_results
    rule_results: list       # [{rule_id, rule, description, basis, result: PASS|FAIL|MISSING, cites_chunk, ...}]
    not_evaluated: list
    warnings: list
    review_flags: list       # cases a person must judge (the gray zone)
    assessment: dict         # the full assessment dict (what evaluate_claim() returns)
    decision: str
    decision_reason: str
    routing: str
    admin: dict
    letter: Optional[dict]
    letter_checks: Optional[dict]
    llm_provider: str
    llm_info: dict
    trace: list              # [{node, ms, note}]
    engine: str              # "langgraph" or "plain"
    engine_note: str
    total_ms: float
    error: Optional[str]


MIRROR = ("claim_id", "patient_id", "procedure_code", "payer", "state", "rule_group", "inputs", "rules",
          "not_evaluated", "warnings", "review_flags", "decision", "decision_reason", "routing", "admin", "policy")


def _mirror(result):
    """Copy the assessment into the top-level state keys (the app reads them there, same as evaluate_claim())."""
    out = {k: result.get(k) for k in MIRROR if k in result}
    out["rule_results"] = result.get("rules")
    out["assessment"] = result
    return out


def _claim_for_letter(case):
    keys = ("patient_id", "procedure_code", "diagnosis_code", "conservative_treatment_weeks",
            "red_flag_present", "insurance", "place_of_service")
    return {k: case.get(k) for k in keys}


# ------------------------------------------------------------------ nodes: fn(state, ctx) -> (updates, note)
def n_ingest(state, ctx):
    case = ev.load_case(state["claim_id"], ctx["con"])
    if case is None:
        msg = f"Not assessed: claim {state['claim_id']} was not found in the database."
        return ({"error": msg, "decision": ev.NOT_ASSESSED, "routing": ev.HUMAN_REVIEW, "decision_reason": msg,
                 "rules": [], "rule_results": [], "not_evaluated": [], "warnings": [], "admin": {}, "inputs": {},
                 "policy": {"found": False}}, "claim not found")
    patient = {k: case.get(k) for k in ("patient_id", "patient_age", "gender", "state", "insurance")}
    return ({"claim": case, "patient": patient, "patient_id": case["patient_id"],
             "procedure_code": case["procedure_code"], "payer": case["payer"], "state": case["state"]},
            f"{len(case.get('diagnosis_codes') or [])} diagnosis code(s)")


def n_retrieve_policy(state, ctx):
    policy = agent_tools.retrieve_policy(state["procedure_code"], state["payer"], state["state"], use_mcp=ctx["use_mcp"])
    result, group, _env = ev.start_result(state["claim"], policy, ctx["cfg"])
    ev.mark_not_assessed(result, policy, group)         # sets decision + routing only when nothing can be assessed
    via = "MCP" if agent_tools._use(ctx["use_mcp"]) else "direct"
    return {"policy": policy, **_mirror(result)}, f"{via}; reason={policy.get('reason')}"


def n_evaluate_rules(state, ctx):
    result = state["assessment"]
    _name, group = ev.find_group(ctx["cfg"], result["procedure_code"])
    env = ev.build_env(state["claim"], ctx["cfg"])
    ev.apply_rules(result, state["claim"], state["policy"], ctx["cfg"], group, env)
    return _mirror(result), f"{len(result['rules'])} rules"


def n_decide(state, ctx):
    result = state["assessment"]
    _name, group = ev.find_group(ctx["cfg"], result["procedure_code"])
    ev.decide(result, ctx["cfg"], group)
    return _mirror(result), f"{result['decision']} / {result['routing']}"


def n_draft_letter(state, ctx):
    letter, info = llm_guard.guarded_draft(draft_letter, state["assessment"], _claim_for_letter(state["claim"]),
                                           provider=state.get("llm_provider"))
    src = letter["source"] if letter else "none"
    return {"letter": letter, "llm_info": info}, f"source={src}" + (", cap reached" if info.get("cap_reached") else "")


def n_check_letter(state, ctx):
    letter = state.get("letter")
    if not letter:
        return {"letter_checks": None}, "no letter"
    checks = check_letter(letter, state["assessment"], _claim_for_letter(state["claim"]))
    n_ok = sum(1 for k, v in checks.items() if v is True and k != "all_passed")
    return {"letter_checks": checks}, f"{n_ok} of 10 checks passed"


def n_route(state, ctx):
    return {}, f"routing={state.get('routing')}"


NODES = {"ingest": n_ingest, "retrieve_policy": n_retrieve_policy, "evaluate_rules": n_evaluate_rules,
         "decide": n_decide, "draft_letter": n_draft_letter, "check_letter": n_check_letter, "route": n_route}


def next_node(name, state, with_letter=True):
    """The edges of the graph."""
    if name == "ingest":
        return "route" if state.get("error") else "retrieve_policy"
    if name == "retrieve_policy":
        return "route" if state.get("decision") else "evaluate_rules"     # decision already set = nothing to assess
    if name == "evaluate_rules":
        return "decide"
    if name == "decide":
        return "draft_letter" if with_letter and state.get("decision") in DRAFT_FOR else "route"
    if name == "draft_letter":
        return "check_letter"
    return "route"


def _timed(name, fn, ctx):
    def run(state):
        t0 = time.perf_counter()
        updates, note = fn(state, ctx)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {**updates, "trace": list(state.get("trace") or []) + [{"node": name, "ms": ms, "note": note}]}
    return run


# ------------------------------------------------------------------ runners
def langgraph_available():
    try:
        from langgraph.graph import END, START, StateGraph  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _run_plain(state, ctx, with_letter):
    nodes = {n: _timed(n, fn, ctx) for n, fn in NODES.items()}
    name = "ingest"
    while True:
        state.update(nodes[name](state))
        if name == "route":
            return state
        name = next_node(name, state, with_letter)


def _run_langgraph(state, ctx, with_letter):
    from langgraph.graph import END, START, StateGraph
    g = StateGraph(PAState)
    for name, fn in NODES.items():
        g.add_node(name, _timed(name, fn, ctx))
    g.add_edge(START, "ingest")
    g.add_conditional_edges("ingest", lambda s: next_node("ingest", s, with_letter),
                            {"retrieve_policy": "retrieve_policy", "route": "route"})
    g.add_conditional_edges("retrieve_policy", lambda s: next_node("retrieve_policy", s, with_letter),
                            {"evaluate_rules": "evaluate_rules", "route": "route"})
    g.add_edge("evaluate_rules", "decide")
    g.add_conditional_edges("decide", lambda s: next_node("decide", s, with_letter),
                            {"draft_letter": "draft_letter", "route": "route"})
    g.add_edge("draft_letter", "check_letter")
    g.add_edge("check_letter", "route")
    g.add_edge("route", END)
    return dict(g.compile().invoke(state))


def _initial_state(claim_id, provider):
    return {"claim_id": claim_id, "llm_provider": provider, "trace": [], "error": None,
            "letter": None, "letter_checks": None, "llm_info": {}}


def run_agent(claim_id, con=None, llm_provider=None, use_mcp=None, use_langgraph=None, with_letter=True,
              rules_cfg=None):
    """Assess one claim through the graph. Returns a PAState dict.

    llm_provider  None/"none" (default) = template letter only. "groq" etc. = ask that LLM, guarded and capped.
    use_mcp       None = follow PA_MCP, True/False to force.
    use_langgraph None = use it if installed, else the plain runner. True = require it. False = plain.
    with_letter   False skips the letter steps (e.g. to time the assessment alone)."""
    cfg = rules_cfg or ev.load_rules()
    opened = None
    if con is None:
        import duckdb
        con = opened = duckdb.connect(str(ev.DB_PATH))
    ctx = {"con": con, "cfg": cfg, "use_mcp": use_mcp}
    provider = (llm_provider or "none").strip().lower()
    state = _initial_state(claim_id, provider)
    t0 = time.perf_counter()
    try:
        if use_langgraph is True and not langgraph_available():
            raise RuntimeError("langgraph is not installed. Run: python3 -m pip install langgraph")
        engine, note = ("langgraph" if (use_langgraph is not False and langgraph_available()) else "plain"), ""
        state["engine"] = engine
        if engine == "langgraph":
            try:
                out = _run_langgraph(state, ctx, with_letter)
            except Exception as e:  # noqa: BLE001
                if use_langgraph is True:
                    raise
                state = {**_initial_state(claim_id, provider), "engine": "plain"}
                note = f"langgraph failed ({type(e).__name__}: {str(e)[:80]}); used the plain runner"
                out = _run_plain(state, ctx, with_letter)
        else:
            out = _run_plain(state, ctx, with_letter)
    finally:
        if opened is not None:
            opened.close()
    if note:
        out["engine_note"] = note
    out["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


if __name__ == "__main__":
    import json
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    llm = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--llm=")), None)
    st = run_agent(args[0] if args else "C10001", use_langgraph=False if "--plain" in sys.argv else None,
                   with_letter="--no-letter" not in sys.argv, use_mcp=True if "--mcp" in sys.argv else None,
                   llm_provider=llm)
    print(f"{st['claim_id']}: {st['decision']} / {st['routing']}   (engine: {st['engine']}, {st['total_ms']} ms)")
    print(st["decision_reason"])
    for t in st["trace"]:
        print(f"  {t['node']:16} {t['ms']:8.2f} ms   {t['note']}")
    if st.get("letter"):
        print(f"letter source: {st['letter']['source']}" + (f"  ({st['letter']['note']})" if st["letter"].get("note") else ""))
    if st.get("llm_info", {}).get("llm_attempted") or st.get("llm_info", {}).get("cap_reached"):
        info = st["llm_info"]
        print(f"LLM calls logged: {info.get('used')} of {info.get('cap')}")
    if st.get("letter_checks"):
        print("letter checks:", json.dumps({k: v for k, v in st["letter_checks"].items()}, default=str))
