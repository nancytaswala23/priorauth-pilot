"""
Tests for the agent graph, the tools adapter and the credit guard (Rekha).   Run from the repo root:
    python test_agent_graph.py            # offline, no LLM, no MCP needed
    python test_agent_graph.py --mcp      # also round-trips the MCP servers over stdio (needs `pip install mcp`)

Nothing here can spend Groq credits: the default graph never asks an LLM, and the one test that does ask
uses a stand-in function instead of the network.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ["LLM_PROVIDER"] = "groq"            # SIMULATE a .env that enables Groq: the graph must still never call it
os.environ["GROQ_API_KEY"] = "not-a-real-key"
ROOT = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="pa_test_"))
os.environ["PA_LLM_LOG"] = str(TMP / "llm_usage_log.csv")
os.environ["PA_SUBMISSIONS"] = str(TMP / "submissions.json")
for p in (ROOT / "src" / "agent", ROOT / "src" / "rag", ROOT / "src" / "mcp_servers"):
    sys.path.insert(0, str(p))
import agent_graph as ag  # noqa: E402
import agent_tools  # noqa: E402
import evaluate_claim as ev  # noqa: E402
import llm_guard  # noqa: E402
import letter as letter_mod  # noqa: E402

FAILED, SKIPPED = [], []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILED.append(label)


def skip(label, why):
    print(f"  [SKIP] {label}  -- {why}")
    SKIPPED.append(label)


def scratch_copy():
    """A throwaway in-memory copy of the data. Every test that CHANGES data uses this, never the real database."""
    import sqlite3
    import pandas as pd
    c = sqlite3.connect(":memory:")
    pd.read_csv(ROOT / "data" / "patients_sample.csv").to_sql("patients", c, index=False)
    claims = pd.read_csv(ROOT / "data" / "claims_sample.csv")
    claims = claims[claims["claim_id"] <= "C10312"].drop(columns=["place_of_service"], errors="ignore")   # the original 313; tests add what they need
    claims.to_sql("claims", c, index=False)
    return c


def get_connection():
    """The real DuckDB file, opened READ-ONLY (this test can never write to it), else the scratch copy."""
    try:
        import duckdb
        if ev.DB_PATH.exists():
            print(f"(using DuckDB read-only: {ev.DB_PATH})")
            return duckdb.connect(str(ev.DB_PATH), read_only=True), "duckdb"
    except ImportError:
        pass
    print("(using in-memory SQLite loaded from data/*.csv -- same SQL as DuckDB)")
    return scratch_copy(), "sqlite"


DB_STAMP = (ev.DB_PATH.stat().st_mtime_ns, ev.DB_PATH.stat().st_size) if ev.DB_PATH.exists() else None
con, kind = get_connection()
scratch = scratch_copy()                      # for the tests below that change a value
nodes = lambda st: [t["node"] for t in st["trace"]]   # noqa: E731
FULL = ["ingest", "retrieve_policy", "evaluate_rules", "decide", "draft_letter", "check_letter", "route"]

# ------------------------------------------------------------------ same answers as evaluate_claim
print("\n== The graph gives exactly the same assessment as evaluate_claim() on every claim")
ids = [r[0] for r in con.execute("SELECT claim_id FROM claims ORDER BY claim_id").fetchall()]
diff, errors, paths = [], [], {}
for cid in ids:
    try:
        st = ag.run_agent(cid, con=con, use_langgraph=False)
        ref = ev.evaluate_claim(cid, con=con)
    except Exception as e:  # noqa: BLE001
        errors.append((cid, repr(e)))
        continue
    same = all(st[k] == ref[k] for k in ("decision", "decision_reason", "routing", "rules", "admin", "not_evaluated",
                                         "warnings", "inputs", "policy", "rule_group", "payer", "patient_id"))
    if not same:
        diff.append(cid)
    paths[tuple(nodes(st))] = paths.get(tuple(nodes(st)), 0) + 1
check(f"all {len(ids)} claims run without error", not errors)
check("decision, reason, routing, rules, admin, policy: identical to evaluate_claim() for every claim", not diff)
for path, n in sorted(paths.items(), key=lambda x: -x[1]):
    print(f"      {n:4} claims took: {' > '.join(path)}")

# ------------------------------------------------------------------ the paths
print("\n== The graph's paths (Day 1 section 5)")
st = ag.run_agent("C10286", con=con, use_langgraph=False)
check("MEETS_CRITERIA: all 7 steps, letter drafted and checked", nodes(st) == FULL and st["decision"] == ev.MEETS)
st = ag.run_agent("C10001", con=con, use_langgraph=False)
check("DOES_NOT_MEET_CRITERIA: no letter steps", nodes(st) == ["ingest", "retrieve_policy", "evaluate_rules", "decide", "route"]
      and st["letter"] is None and st["letter_checks"] is None)
st = ag.run_agent("C10000", con=con, use_langgraph=False)
check("office visit (not in library): straight from retrieve_policy to route, NOT_ASSESSED, routed to a person",
      nodes(st) == ["ingest", "retrieve_policy", "route"] and st["decision"] == ev.NOT_ASSESSED and st["routing"] == ev.HUMAN_REVIEW)
st = ag.run_agent("C99999", con=con, use_langgraph=False)
check("claim not found: stops after ingest, NOT_ASSESSED, routed to a human",
      nodes(st) == ["ingest", "route"] and st["decision"] == ev.NOT_ASSESSED and st["routing"] == ev.HUMAN_REVIEW and st["error"])
orig = scratch.execute("SELECT conservative_treatment_weeks FROM claims WHERE claim_id = 'C10006'").fetchone()[0]
scratch.execute("UPDATE claims SET conservative_treatment_weeks = NULL WHERE claim_id = 'C10006'")
st = ag.run_agent("C10006", con=scratch, use_langgraph=False)
check("a missing field: NEEDS_DOCS / REQUEST_DOCUMENTATION, and a letter that lists what is missing",
      nodes(st) == FULL and st["decision"] == ev.NEEDS_DOCS and st["routing"] == ev.REQUEST_DOCS
      and "Documentation is still needed" in st["letter"]["sections"]["medical_necessity"])
scratch.execute("UPDATE claims SET conservative_treatment_weeks = ? WHERE claim_id = 'C10006'", [orig])
pid = scratch.execute("SELECT c.patient_id FROM claims c WHERE c.claim_id = 'C10203'").fetchone()[0]
old_state = scratch.execute("SELECT state FROM patients WHERE patient_id = ?", [pid]).fetchone()[0]
scratch.execute("UPDATE patients SET state = 'CA' WHERE patient_id = ?", [pid])
st = ag.run_agent("C10203", con=scratch, use_langgraph=False)
check("Medicare patient outside region JK: NOT_ASSESSED, routed to a human, no rules run",
      st["decision"] == ev.NOT_ASSESSED and st["routing"] == ev.HUMAN_REVIEW and st["rules"] == [] and nodes(st) == ["ingest", "retrieve_policy", "route"])
scratch.execute("UPDATE patients SET state = ? WHERE patient_id = ?", [old_state, pid])
st = ag.run_agent("C10286", con=con, use_langgraph=False, with_letter=False)
check("with_letter=False skips the letter steps", nodes(st) == ["ingest", "retrieve_policy", "evaluate_rules", "decide", "route"] and st["letter"] is None)

# ------------------------------------------------------------------ state and trace
print("\n== Claims with clinical data: the claim_clinical table and place_of_service (on the scratch copy only)")
scratch.execute("ALTER TABLE claims ADD COLUMN place_of_service TEXT")
scratch.execute("CREATE TABLE claim_clinical (claim_id TEXT, xray_done INTEGER, acute_injury INTEGER, mechanical_symptoms INTEGER, xray_oa_severity TEXT)")


def add_knee(cid, mech, sev):
    scratch.execute("INSERT INTO claims (claim_id, patient_id, procedure_code, diagnosis_code, date_of_service, conservative_treatment_weeks, "
                    "red_flag_present, created_at, place_of_service) VALUES (?,?,?,?,?,?,?,?,?)",
                    [cid, "P1000", 73721, "M25.561", "2026-06-01", 2, 0, "2026-06-01T00:00:00", "outpatient_imaging"])
    scratch.execute("INSERT INTO claim_clinical VALUES (?,?,?,?,?)", [cid, 1, 0, mech, sev])


add_knee("C99001", 1, "mild")        # mechanical symptoms, little arthritis -> automatic
add_knee("C99002", 1, "moderate")    # mechanical symptoms + arthritis that may explain them -> a person decides
add_knee("C99003", None, "mild")     # mechanical symptoms not documented -> needs documentation
a = ag.run_agent("C99001", con=scratch, use_langgraph=False)
check("knee claim with clinical data: the clinical fields are read from claim_clinical and typed (inputs)",
      a["inputs"]["xray_oa_severity"] == "mild" and a["inputs"]["place_of_service"] == "outpatient_imaging"
      and a["inputs"]["conservative_treatment_weeks"] == 2)
check("knee, mechanical symptoms + mild arthritis -> MEETS_CRITERIA / READY_TO_SUBMIT, all 7 steps",
      a["decision"] == ev.MEETS and a["routing"] == ev.READY_TO_SUBMIT and nodes(a) == FULL)
check("with place_of_service present the template letter passes ALL 10 checks",
      a["letter_checks"]["all_passed"] is True and a["admin"]["place_of_service"] == "outpatient_imaging")
b = ag.run_agent("C99002", con=scratch, use_langgraph=False)
check("knee, mechanical symptoms + moderate arthritis -> NOT_ASSESSED / HUMAN_REVIEW, a person decides",
      b["decision"] == ev.NOT_ASSESSED and b["routing"] == ev.HUMAN_REVIEW and "clinical judgment" in b["decision_reason"]
      and b["review_flags"] and b["review_flags"][0]["rule_id"] == "knee_r2")
check("... and no letter is drafted: it stops after 'decide'",
      nodes(b) == ["ingest", "retrieve_policy", "evaluate_rules", "decide", "route"] and b["letter"] is None)
c = ag.run_agent("C99003", con=scratch, use_langgraph=False)
check("knee, mechanical symptoms not documented -> NEEDS_DOCS / REQUEST_DOCUMENTATION, a letter that lists what is missing",
      c["decision"] == ev.NEEDS_DOCS and c["routing"] == ev.REQUEST_DOCS and nodes(c) == FULL
      and "mechanical symptoms" in c["decision_reason"] and "Documentation is still needed" in c["letter"]["sections"]["medical_necessity"])
check("a claim that has no claim_clinical row still works (lumbar claims, today's data)",
      ag.run_agent("C10001", con=scratch, use_langgraph=False)["decision"] == ev.DOES_NOT_MEET)

print("\n== The state and the trace")
st = ag.run_agent("C10286", con=con, use_langgraph=False)
need = ["claim_id", "claim", "patient", "procedure_code", "payer", "state", "policy", "rule_results", "decision",
        "decision_reason", "routing", "admin", "letter", "letter_checks", "trace", "error"]
check("the state has every key of Day 1's PAState", all(k in st for k in need), )
check("it also keeps every key the app reads from evaluate_claim()", all(k in st for k in ("rules", "not_evaluated", "warnings", "inputs", "assessment")))
check("every step is timed: node, ms >= 0 and a note", all(t["node"] and t["ms"] >= 0 and t["note"] for t in st["trace"]))
check("total_ms covers the steps", st["total_ms"] + 1 >= sum(t["ms"] for t in st["trace"]))
check("engine is recorded", st["engine"] in ("plain", "langgraph"))

# ------------------------------------------------------------------ letters
print("\n== Letters: template and the 10 checks, always free")
bad_letters, missing_letter = [], []
for cid in ids:
    st = ag.run_agent(cid, con=con, use_langgraph=False)
    if st["decision"] in (ev.MEETS, ev.NEEDS_DOCS):
        L, ch = st["letter"], st["letter_checks"]
        if not L or L["source"] != "template" or not ch:
            missing_letter.append(cid)
        elif {k for k, v in ch.items() if v is False} - {"place_of_service_present", "all_passed"}:   # all_passed is just the summary
            bad_letters.append(cid)
    elif st["letter"] is not None:
        missing_letter.append(cid)
check("every MEETS / NEEDS_DOCS claim gets a template letter with its 10 checks; no other claim gets one", not missing_letter)
check("the only check that can fail is place_of_service (waiting for Nancy's column)", not bad_letters)

# ------------------------------------------------------------------ credits
print("\n== Credits: the default never calls an LLM, and an explicit LLM call is counted and capped")
calls = []
real_draft = ag.draft_letter


def spy(assessment, claim=None, provider=None):
    calls.append(provider)
    letter = real_draft(assessment, claim=claim, provider="none")
    if provider not in (None, "none") and letter is not None:
        letter["source"] = f"{provider}:stand-in"          # pretend the LLM answered; no network
    return letter


ag.draft_letter = spy
for cid in ids[:80]:
    ag.run_agent(cid, con=con, use_langgraph=False)
check("with .env set to groq, the default graph asked only for the template (80 claims)", calls and set(calls) == {"none"})
check("and logged no credit use", llm_guard.calls_used() == 0)
calls.clear()
os.environ["PA_LLM_CAP"] = "2"
meets = [c for c in ids if ag.run_agent(c, con=con, use_langgraph=False, with_letter=False)["decision"] == ev.MEETS][:3]
calls.clear()
sts = [ag.run_agent(c, con=con, use_langgraph=False, llm_provider="groq") for c in meets]
check("explicit llm_provider='groq' with a cap of 2: two LLM attempts, then the template", calls == ["groq", "groq", "none"])
check("each attempt is logged (2 rows)", llm_guard.calls_used() == 2)
check("the third letter says the cap was reached", "cap reached" in (sts[2]["letter"].get("note") or "").lower() and sts[2]["llm_info"].get("cap_reached"))
check("the first two report an LLM attempt", all(s["llm_info"].get("llm_attempted") for s in sts[:2]))
ag.draft_letter = real_draft
del os.environ["PA_LLM_CAP"]
check("the default cap is 13", llm_guard.cap() == 13)
L, info = llm_guard.guarded_draft(lambda a, claim=None, provider=None: {"source": provider, "sections": {}}, {"claim_id": "X"}, {}, provider="ollama")
check("the local 'ollama' provider is never counted", not info["llm_attempted"] and llm_guard.calls_used() == 2)
L, info = llm_guard.guarded_draft(lambda a, claim=None, provider=None: None, {"claim_id": "X"}, {}, provider="groq", limit=99)
check("no letter for this decision means no call and no charge", L is None and llm_guard.calls_used() == 2)

# ------------------------------------------------------------------ wording
print("\n== Credits: a request that never reached Groq is not counted (no key, no network, bad certificate)")
gpath = TMP / "guard_test.csv"
cases = [("groq unavailable (URLError: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed>); using the template letter.", False),
         ("groq unavailable (RuntimeError: GROQ_API_KEY not set); using the template letter.", False),
         ("groq unavailable (RuntimeError: HTTP 429: rate limit reached); using the template letter.", True),
         ("groq letter failed checks (place_of_service_present); using the template letter.", True),
         ("", True)]
for note, counted in cases:
    before = llm_guard.calls_used(gpath)
    fake_draft = lambda a, claim=None, provider=None, _n=note: {"source": "template", "sections": {}, "note": _n}   # noqa: E731
    _, gi = llm_guard.guarded_draft(fake_draft, {"claim_id": "X"}, {}, provider="groq", path=gpath, limit=99)
    check(f"{'counted' if counted else 'NOT counted'}: {(note or 'a normal LLM letter')[:70]}",
          (llm_guard.calls_used(gpath) - before == (1 if counted else 0)) and gi["llm_attempted"] is counted)
import check_groq_limit as cgl                          # the limit checker explains the Mac certificate problem
import io, urllib.error, ssl
from contextlib import redirect_stdout
os.environ["GROQ_API_KEY"] = "not-a-real-key"
cgl.ROOT = TMP
def _boom(*a, **k):
    raise urllib.error.URLError(ssl.SSLCertVerificationError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"))
cgl.urllib.request.urlopen = _boom
buf = io.StringIO()
with redirect_stdout(buf):
    code = cgl.main()
check("check_groq_limit.py explains the certificate problem and the fix, and exits 1",
      code == 1 and "SSL_CERT_FILE" in buf.getvalue() and "Install Certificates.command" in buf.getvalue() and "nothing was used" in buf.getvalue())

print("\n== Wording: the agent never says approved / denied / rejected")
pattern = re.compile(r"\b(approved?|approves|denied|denies|deny|reject(ed|s)?)\b", re.I)
hits = []
for cid in ids:
    st = ag.run_agent(cid, con=con, use_langgraph=False)
    written = {k: st.get(k) for k in ("decision", "decision_reason", "routing", "rules", "admin", "not_evaluated", "trace", "letter_checks")}
    text = json.dumps(written, default=str)
    if st.get("letter"):
        text += json.dumps(st["letter"]["sections"], default=str)
    if pattern.search(text):
        hits.append(cid)
check("no such word in anything the agent writes, for any claim (letter included)", not hits)

# ------------------------------------------------------------------ the adapter
print("\n== The tools adapter (direct calls)")
check("retrieve_policy through the adapter is the same dict as the function",
      agent_tools.retrieve_policy("72148", "Medicare", "MA", use_mcp=False) == ag.ev._import_retrieve_policy()("72148", "Medicare", "MA"))
check("MCP is off unless PA_MCP is set", not agent_tools.mcp_enabled())
sub = agent_tools.submit_request("C10286", "MEETS_CRITERIA", "Rekha", use_mcp=False)
check("submit through the adapter works and needs a person's name", sub["ok"] and not agent_tools.submit_request("C10286", "MEETS_CRITERIA", "", use_mcp=False)["ok"])
check("status through the adapter returns the simulated response", agent_tools.get_status(sub["tracking_id"], use_mcp=False)["response"] == "MEETS_CRITERIA")

# ------------------------------------------------------------------ LangGraph and MCP (only when installed)
print("\n== LangGraph")
if ag.langgraph_available():
    same = []
    for cid in ids[::8]:
        a = ag.run_agent(cid, con=con, use_langgraph=True)
        b = ag.run_agent(cid, con=con, use_langgraph=False)
        if a["engine"] != "langgraph" or [a[k] for k in ("decision", "routing", "rules", "admin")] != [b[k] for k in ("decision", "routing", "rules", "admin")] or nodes(a) != nodes(b):
            same.append(cid)
    check(f"LangGraph and the plain runner agree on {len(ids[::8])} claims (same path, same answers)", not same)
else:
    skip("LangGraph vs plain runner", "langgraph is not installed here (python3 -m pip install langgraph)")

print("\n== MCP round trip over stdio")
if "--mcp" not in sys.argv:
    skip("MCP round trip", "run with --mcp (needs: python3 -m pip install mcp)")
elif not agent_tools.mcp_available():
    check("mcp is installed", False)
else:
    pol = ROOT / "src" / "mcp_servers" / "policy_server.py"
    if pol.exists():
        for cid in ("C10001", "C10286", "C10000"):
            a = ag.run_agent(cid, con=con, use_mcp=True, use_langgraph=False)
            b = ag.run_agent(cid, con=con, use_mcp=False, use_langgraph=False)
            check(f"{cid}: through MCP server 2 the answer is identical to direct calls",
                  a["decision"] == b["decision"] and a["policy"] == b["policy"] and a["rules"] == b["rules"])
    else:
        skip("MCP server 2 (policy)", "src/mcp_servers/policy_server.py is not in this checkout yet")
    s = agent_tools.submit_request("C10286", "NEEDS_DOCS", "Rekha", use_mcp=True)
    t = agent_tools.get_status(s["tracking_id"], use_mcp=True)
    check("MCP server 3: submit then status round-trips, simulated, MORE_INFO_NEEDED",
          s["ok"] and s["simulated"] and t["response"] == "MORE_INFO_NEEDED" and t["found"])
    check("MCP server 3: a submission without a person's name is refused", not agent_tools.submit_request("C10286", "NEEDS_DOCS", "", use_mcp=True)["ok"])

print("\n== The real database")
if DB_STAMP is not None and kind == "duckdb":
    check("this test did not write to priorauth.duckdb (same size and modified time as before)",
          (ev.DB_PATH.stat().st_mtime_ns, ev.DB_PATH.stat().st_size) == DB_STAMP)
else:
    skip("real database untouched", "the real DuckDB file was not used in this run")

print(f"\n{len(SKIPPED)} skipped")
print("FAILED:" if FAILED else "ALL CHECKS PASSED")
for f in FAILED:
    print("  -", f)
sys.exit(1 if FAILED else 0)
