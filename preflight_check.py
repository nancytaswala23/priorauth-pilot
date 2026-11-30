#!/usr/bin/env python3
"""
preflight_check.py -- one command that checks the whole PriorAuthPilot demo
(Nancy's data + app, Yashasvi's retrieval, Rekha's evaluation).

Run from the repo root, with the Streamlit app STOPPED (Ctrl+C in its terminal):

    python3 preflight_check.py

It cannot click through the browser. After it passes, do the short on-screen
checklist (see the end of its output).
"""
import ast
import os
import py_compile
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
os.environ["LLM_PROVIDER"] = "none"      # nothing in this script may call Groq (or any LLM): letters use the template
sys.path.insert(0, str(ROOT / "src" / "agent"))
sys.path.insert(0, str(ROOT / "src" / "rag"))

COUNT = {"PASS": 0, "FAIL": 0, "WARN": 0, "SKIP": 0}


def rep(status, label, note=""):
    COUNT[status] += 1
    print(f"  [{status}] {label}" + (f"  -- {note}" if note else ""))


def check(cond, label, note_if_fail=""):
    rep("PASS" if cond else "FAIL", label, "" if cond else note_if_fail)
    return cond


def head(title):
    print(f"\n=== {title}")


# ---------------------------------------------------------------- database
def open_db():
    """The real DuckDB file if possible, otherwise the CSVs in SQLite (same SQL)."""
    db_path = ROOT / "priorauth.duckdb"
    try:
        import duckdb
    except ImportError:
        duckdb = None
        rep("WARN", "duckdb is not installed", "run: python3 -m pip install -r requirements.txt")
    if duckdb and db_path.exists():
        try:
            return duckdb.connect(str(db_path)), "duckdb"
        except Exception as e:  # noqa: BLE001
            rep("FAIL", "could not open priorauth.duckdb",
                f"{str(e)[:90]} -- is the Streamlit app still running? Press Ctrl+C in its terminal")
    elif duckdb:
        rep("FAIL", "priorauth.duckdb not found",
            "the database is not stored in git any more: build it from the CSVs on this computer (python3 setup_duckdb.py; read the script first)")
    import sqlite3
    import pandas as pd
    rep("WARN", "using the CSV files in SQLite instead of the real DuckDB file (results below are less conclusive)")
    con = sqlite3.connect(":memory:")
    for table, name in (("patients", "patients_sample.csv"), ("claims", "claims_sample.csv"),
                        ("claim_clinical", "claim_clinical_sample.csv"), ("procedures", "procedures_sample.csv")):
        if (ROOT / "data" / name).exists():
            pd.read_csv(ROOT / "data" / name).to_sql(table, con, index=False)
    return con, "sqlite"


def one(con, sql, params=()):
    return con.execute(sql, list(params)).fetchone()


def all_(con, sql):
    return con.execute(sql).fetchall()


# ------------------------------------------------------------ Nancy: data
def check_data(con, kind):
    head("NANCY - data layer (DuckDB)")
    counts = {}
    for table, want in [("patients", 100), ("claims", 313), ("procedures", 5), ("policies", 14)]:
        try:
            counts[table] = one(con, f"SELECT COUNT(*) FROM {table}")[0]
            if table in ("claims", "procedures"):        # these grow when new procedures are added
                check(counts[table] >= want, f"table {table}: {counts[table]} rows (at least {want})")
            else:
                check(counts[table] == want, f"table {table}: {counts[table]} rows (expected {want})")
        except Exception:  # noqa: BLE001
            if kind == "sqlite" and table in ("procedures", "policies"):
                rep("SKIP", f"table {table}", "not in the CSV fallback")
            else:
                rep("FAIL", f"table {table} is missing", "run: python3 setup_duckdb.py (it builds every table from the CSVs)")
    if kind == "duckdb":
        t = one(con, "SELECT typeof(red_flag_present) FROM claims LIMIT 1")[0]
        check(str(t).upper() == "BOOLEAN", f"claims.red_flag_present is {t} (expected BOOLEAN)")
    payers = {r[0] for r in all_(con, "SELECT DISTINCT insurance FROM patients")}
    check(payers == {"Medicare", "SampleCommercial"}, f"payers in data: {sorted(payers)}",
          "expected only Medicare and SampleCommercial (no Aetna etc.)")
    lo, hi = one(con, "SELECT MIN(age), MAX(age) FROM patients")
    check(lo >= 18 and hi <= 85, f"patient ages {lo}-{hi} (expected within 18-85)")
    check(one(con, "SELECT COUNT(*) - COUNT(DISTINCT claim_id) FROM claims")[0] == 0, "claim IDs are unique")
    john = one(con, "SELECT c.patient_id, c.procedure_code, c.conservative_treatment_weeks, c.red_flag_present, "
                    "p.insurance, p.state FROM claims c JOIN patients p ON p.patient_id = c.patient_id "
                    "WHERE c.claim_id = 'C10001'")
    ok = bool(john) and john[0] == "P1000" and int(john[1]) == 72149 and int(john[2]) == 3 \
        and not john[3] and john[4] == "SampleCommercial" and john[5] == "CA"
    check(ok, "John = C10001: P1000, SampleCommercial, CA, 72149, 3 weeks, no red flag", f"found {john}")
    # Day 1 data that Nancy still has to add. Missing is a WARN (a to-do), not a failure.
    try:
        con.execute("SELECT place_of_service FROM claims LIMIT 1").fetchone()
        rep("PASS", "claims.place_of_service exists")
    except Exception:  # noqa: BLE001
        rep("WARN", "claims.place_of_service is not in the data yet", "waiting for Nancy; letters cannot pass the place-of-service check until it exists")
    try:
        n = con.execute("SELECT COUNT(*) FROM claim_clinical").fetchone()[0]
        rep("PASS", f"claim_clinical table exists ({n} rows)")
    except Exception:  # noqa: BLE001
        rep("WARN", "claim_clinical table is not in the data yet", "waiting for Nancy; rules for the 6 new procedures cannot run on real claims yet")
    new = one(con, "SELECT COUNT(*) FROM claims WHERE CAST(procedure_code AS VARCHAR) NOT IN ('72148', '72149', '72158', '99213', '99214')")[0]
    if new:
        rep("PASS", f"claims for the new procedures: {new}")
    else:
        rep("WARN", "no claims for the 6 new procedures yet", "waiting for Nancy")
    # The database file must mirror the CSVs it is built from. If the CSVs are newer, the app and every check here are out of date.
    for table, name in (("claims", "claims_sample.csv"), ("claim_clinical", "claim_clinical_sample.csv")):
        f = ROOT / "data" / name
        try:
            n_db = one(con, f"SELECT COUNT(*) FROM {table}")[0]
        except Exception:  # noqa: BLE001
            continue                                          # table not in this database (the CSV fallback has no claim_clinical)
        if f.exists():
            n_csv = sum(1 for line in open(f, encoding="utf-8-sig") if line.strip()) - 1
            if n_csv != n_db:
                rep("WARN", f"the database has {n_db} rows in {table} but data/{name} has {n_csv}",
                    "the database file is OUT OF DATE: rebuild it from the CSVs and commit it (Nancy); the app shows only what is in the database")
            else:
                rep("PASS", f"database table {table} matches data/{name} ({n_db} rows)")
    # Nancy appends new claims: the original 313 must stay exactly as they were (nothing regenerated)
    orig = {str(r[0]): r[1] for r in all_(con, "SELECT CAST(procedure_code AS VARCHAR), COUNT(*) FROM claims WHERE claim_id <= 'C10312' GROUP BY 1")}
    check(orig == {"72148": 73, "72149": 65, "72158": 61, "99213": 59, "99214": 55},
          "the original 313 claims (C10000 to C10312) are unchanged", f"found {orig}; new claims must be appended, not regenerated")
    # every code a rule expects should have claims, and every code a claim uses should be in the procedures table
    try:
        import evaluate_claim as _ev
        used = {str(r[0]) for r in all_(con, "SELECT DISTINCT CAST(procedure_code AS VARCHAR) FROM claims")}
        wanted = {c for g in _ev.load_rules()["procedures"].values() for c in g["procedure_codes"]}
        empty = sorted(wanted - used)
        if empty:
            rep("WARN", f"rule codes with no claims yet: {empty}", "waiting for Nancy (a code such as E0601 or G0399 may have been stored as a number)")
        else:
            rep("PASS", "every procedure code the rules cover has claims")
    except Exception:  # noqa: BLE001
        pass
    try:
        listed = {str(r[0]) for r in all_(con, "SELECT CAST(procedure_code AS VARCHAR) FROM procedures")}
        used = {str(r[0]) for r in all_(con, "SELECT DISTINCT CAST(procedure_code AS VARCHAR) FROM claims")}
        missing = sorted(used - listed)
        if missing:
            rep("WARN", f"{len(missing)} procedure codes used by claims are not in the procedures table: {missing}",
                "waiting for Nancy (data/procedures_sample.csv); the app has no name or cost for them")
        else:
            rep("PASS", "every procedure code used by a claim is in the procedures table")
    except Exception:  # noqa: BLE001
        pass                                          # the CSV fallback has no procedures table


# -------------------------------------------------------- Yashasvi: policy
def check_policy(con):
    head("YASHASVI - retrieve_policy()")
    try:
        from retrieve_policy import retrieve_policy
    except Exception as e:  # noqa: BLE001
        rep("FAIL", "cannot import retrieve_policy", str(e)[:100])
        return None
    keys = {"found", "procedure_code", "payer", "state", "patient_region", "jurisdiction",
            "policy_id", "synthetic", "sections", "message", "reason"}
    a = retrieve_policy("72148", "Medicare", "MA")
    check(keys <= set(a), "output has every field of the agreed format")
    check(a["found"] and a["policy_id"] == "medicare_lcd_lumbar_mri" and a["jurisdiction"] == "JK"
          and a["synthetic"] is True, "72148 / Medicare / MA -> Medicare LCD, region JK, synthetic")
    check(len(a["sections"]) == 4 and all(s["chunk_id"].startswith("medicare_lcd_lumbar_mri::") for s in a["sections"]),
          "Medicare policy returns 4 sections with chunk IDs")
    b = retrieve_policy("72148", "SampleCommercial", "TX")
    check(b["found"] and b["policy_id"] == "commercial_lumbar_mri" and b["jurisdiction"] == "national",
          "72148 / SampleCommercial / TX -> commercial lumbar MRI, national")
    c = retrieve_policy("72148", "Medicare", "CA")
    check(c["found"] is False and c["sections"] == [] and "human review" in c["message"].lower(),
          "72148 / Medicare / CA -> not found, message says route to human review")
    d = retrieve_policy("72149", "SampleCommercial", "CA")
    check(d["found"] and d["policy_id"] == "commercial_lumbar_mri", "72149 / SampleCommercial / CA (John) -> commercial policy")
    rows = all_(con, "SELECT c.procedure_code, p.insurance, p.state FROM claims c "
                     "JOIN patients p ON p.patient_id = c.patient_id "
                     "WHERE CAST(c.procedure_code AS VARCHAR) IN ('72148', '72149', '72158')")
    check(a["reason"] == "found" and c["reason"] == "no_policy_for_payer_region"
          and retrieve_policy("99214", "SampleCommercial", "CA")["reason"] == "not_in_library",
          "reason field: found / no_policy_for_payer_region / not_in_library")
    hit = sum(1 for code, payer, st in rows if retrieve_policy(str(code), payer, st)["found"])
    if hit == len(rows):
        check(True, f"lumbar MRI claims that find a policy: {hit}/{len(rows)}")
    else:
        rep("WARN", f"lumbar MRI claims that find a policy: {hit}/{len(rows)}",
            "the rest are Medicare patients outside region JK, which correctly go to a person; check that this is intended")
    return retrieve_policy


# ---------------------------------------------------------- Rekha: evaluate
def claim_for_letter(con, cid):
    """The 7 claim keys the letter reads."""
    r = con.execute("SELECT c.patient_id, c.procedure_code, c.diagnosis_code, c.conservative_treatment_weeks, "
                    "c.red_flag_present, p.insurance FROM claims c JOIN patients p ON p.patient_id = c.patient_id "
                    "WHERE c.claim_id = ?", [cid]).fetchone()
    try:
        pos = con.execute("SELECT place_of_service FROM claims WHERE claim_id = ?", [cid]).fetchone()[0]
    except Exception:  # noqa: BLE001
        pos = None
    return {"patient_id": r[0], "procedure_code": str(r[1]), "diagnosis_code": r[2],
            "conservative_treatment_weeks": r[3], "red_flag_present": bool(r[4]), "insurance": r[5],
            "place_of_service": pos}


def check_agent(con):
    head("REKHA - evaluate_claim() on the plan test cases")
    try:
        import evaluate_claim as ev
    except Exception as e:  # noqa: BLE001
        rep("FAIL", "cannot import evaluate_claim", str(e)[:100])
        return

    def rule(r, rid):
        return next((x for x in r["rules"] if x["rule_id"] == rid), None)

    j = ev.evaluate_claim("C10001", con=con)
    check(j["decision"] == "DOES_NOT_MEET_CRITERIA" and j["routing"] == "HUMAN_REVIEW"
          and rule(j, "lumbar_r1")["result"] == "FAIL",
          "John C10001 -> DOES_NOT_MEET_CRITERIA, lumbar_r1 FAIL, HUMAN_REVIEW")
    check(j["policy"]["policy_id"] == "commercial_lumbar_mri" and [x["rule_id"] for x in j["rules"]] == ["lumbar_r1", "age_18"],
          "John uses the commercial policy and only 2 rules (radiculopathy rule is Medicare-only)")
    r = ev.evaluate_claim("C10286", con=con)
    x = rule(r, "lumbar_r1")
    check(x["result"] == "PASS" and x["via"] == "red_flag_exception" and r["decision"] == "MEETS_CRITERIA",
          "Red flag C10286 -> lumbar_r1 PASS via red-flag exception, MEETS_CRITERIA")
    c = ev.evaluate_claim("C10006", con=con)
    check(c["policy"]["policy_id"] == "commercial_lumbar_mri" and c["decision"] == "MEETS_CRITERIA",
          "Commercial C10006 -> commercial policy, MEETS_CRITERIA")
    m = ev.evaluate_claim("C10203", con=con)
    check(m["policy"]["jurisdiction"] == "JK" and rule(m, "lumbar_r1")["result"] == "FAIL"
          and rule(m, "lumbar_med_r2")["result"] == "PASS",
          "Medicare C10203 -> LCD region JK, lumbar_r1 FAIL, lumbar_med_r2 PASS")
    n = ev.evaluate_claim("C10000", con=con)
    check(n["decision"] == "NOT_ASSESSED" and n["policy"]["found"] is False and n["rules"] == []
          and "may not require prior authorization" in n["decision_reason"],
          "Office visit C10000 -> NOT_ASSESSED, 'may not require prior authorization'")
    np_ = ev.evaluate_case({"claim_id": "T", "patient_id": "P", "procedure_code": "72148", "payer": "Medicare",
                            "state": "CA", "patient_age": 60, "diagnosis_codes": ["M54.16"],
                            "conservative_treatment_weeks": 8, "red_flag_present": False},
                           __import__("retrieve_policy").retrieve_policy("72148", "Medicare", "CA"))
    check(np_["decision"] == "NOT_ASSESSED" and np_["routing"] == "HUMAN_REVIEW" and np_["rules"] == [],
          "No policy for the region (Medicare / CA / 72148) -> NOT_ASSESSED, routed to a human")
    for res in (j, r, c, m):
        a = res["admin"]
        check(a["auth_duration"] == {"value": "60 days", "basis": "team_assumption"}
              and a["follow_up_plan"]["basis"] == "team_assumption" and a["follow_up_plan"]["value"],
              f"{res['claim_id']}: authorization duration is '60 days' and follow-up present, both labeled team_assumption")
        check(all(x["description"] and x["observed"] for x in res["rules"]),
              f"{res['claim_id']}: every rule has a description and the values it saw")

    # The drafted letter's 10 checks, with the template only (0 credits).
    try:
        from letter import draft_letter
    except Exception as e:  # noqa: BLE001
        rep("FAIL", "cannot import the letter module", str(e)[:100])
        return
    for res in (r, c, ev.evaluate_claim("C10284", con=con)):
        claim = claim_for_letter(con, res["claim_id"])
        L = draft_letter(res, claim=claim, provider="none")
        failing = [k for k, v in L["checks"].items() if v is False and k != "all_passed"]
        label = f"{res['claim_id']}: template letter passes the 10 checks"
        if not failing:
            rep("PASS", label)
        elif failing == ["place_of_service_present"] and not claim["place_of_service"]:
            rep("WARN", label + " except place_of_service", "waiting for Nancy's place_of_service column")
        else:
            rep("FAIL", label, f"failing: {failing}")


# ------------------------------------------------- Rekha: agent graph, tools, MCP servers
def check_graph(con):
    head("REKHA - agent graph, tools adapter, MCP servers")
    try:
        import agent_graph as ag
        import agent_tools
    except Exception as e:  # noqa: BLE001
        rep("FAIL", "cannot import the agent graph", str(e)[:100])
        return
    nodes = lambda st: [x["node"] for x in st["trace"]]  # noqa: E731
    full = ["ingest", "retrieve_policy", "evaluate_rules", "decide", "draft_letter", "check_letter", "route"]
    j = ag.run_agent("C10001", con=con, use_langgraph=False)
    check(j["decision"] == "DOES_NOT_MEET_CRITERIA" and j["routing"] == "HUMAN_REVIEW"
          and nodes(j) == ["ingest", "retrieve_policy", "evaluate_rules", "decide", "route"] and j["letter"] is None,
          "graph: John C10001 -> DOES_NOT_MEET_CRITERIA, no letter steps")
    m = ag.run_agent("C10286", con=con, use_langgraph=False)
    check(m["decision"] == "MEETS_CRITERIA" and nodes(m) == full and m["letter"]["source"] == "template"
          and all(x["ms"] >= 0 for x in m["trace"]),
          f"graph: C10286 -> MEETS_CRITERIA, all 7 steps timed, template letter ({m['total_ms']} ms in total)")
    failing = {k for k, v in (m["letter_checks"] or {}).items() if v is False} - {"all_passed"}
    if not failing:
        rep("PASS", "graph: the letter passes all 10 checks")
    elif failing == {"place_of_service_present"}:
        rep("WARN", "graph: the letter passes the 10 checks except place_of_service", "waiting for Nancy's place_of_service column")
    else:
        rep("FAIL", "graph: letter checks failing", str(sorted(failing)))
    o = ag.run_agent("C10000", con=con, use_langgraph=False)
    check(o["decision"] == "NOT_ASSESSED" and nodes(o) == ["ingest", "retrieve_policy", "route"],
          "graph: office visit C10000 -> NOT_ASSESSED, straight to route")
    check(m["llm_info"].get("llm_attempted") is False,
          "graph: no LLM was asked (the default is the free template, whatever .env says)")
    if ag.langgraph_available():
        lg = ag.run_agent("C10286", con=con, use_langgraph=True)
        check(lg["engine"] == "langgraph" and nodes(lg) == nodes(m) and lg["decision"] == m["decision"] and lg["rules"] == m["rules"],
              "LangGraph gives the same path and answers as the plain runner")
    else:
        rep("WARN", "langgraph is not installed: the graph runs on its identical plain-Python runner",
            "run: python3 -m pip install langgraph")
    if agent_tools.mcp_available():
        rep("PASS", "the mcp package is installed")
    else:
        rep("WARN", "the mcp package is not installed: tools are called directly", "run: python3 -m pip install mcp")
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").lower()
    check("langgraph" in req and "mcp" in req, "requirements.txt lists langgraph and mcp", "add the two lines")
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8-sig")
    check("llm_usage_log.csv" in gi and "submissions.json" in gi,
          ".gitignore keeps the LLM usage log and the simulated submissions out of git", "add the two lines")
    for f in ("policy_server.py",):
        if (ROOT / "src" / "mcp_servers" / f).exists():
            rep("PASS", f"MCP server 2 file is present: src/mcp_servers/{f}")
        else:
            rep("WARN", f"src/mcp_servers/{f} is not in this checkout", "Yashasvi's MCP server 2; pull main")


# --------------------------------------------------- wiring, wording, files
FILES = ["app.py", "setup_duckdb.py", "src/agent/evaluate_claim.py",
         "src/rag/retrieve_policy.py", "src/ui/data_panel.py", "app_panels/policy_panel.py",
         "config/criteria_rules.yaml", "test_evaluate_claim.py", "test_rules.py", "test_agent_graph.py",
         "src/agent/agent_graph.py", "src/agent/agent_tools.py", "src/agent/llm_guard.py",
         "src/mcp_servers/submission_core.py", "src/mcp_servers/submission_server.py",
         "src/mcp_servers/test_submission_server.py", "src/agent/eval_tools.py", "test_evaluation_tools.py"]


def top_level_names(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
    names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    for n in tree.body:                      # constants such as DRAFT_FOR, NAVY, TEAL
        if isinstance(n, ast.Assign):
            names |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in n.names}
    return names


def check_static():
    head("APP WIRING, WORDING AND FILES")
    for f in FILES:
        check((ROOT / f).exists(), f"file exists: {f}", "missing -- copy it into the repo")
    bom = sorted(str(f.relative_to(ROOT)) for f in (ROOT / "src").rglob("*.py") if f.read_bytes().startswith(b"\xef\xbb\xbf"))
    bom_agent = [b for b in bom if b.startswith(("src/agent/", "src/mcp_servers/"))]
    check(not bom_agent, "no agent or MCP code starts with a byte-order mark",
          f"found in {bom_agent}: a Windows editor added an invisible character; save the file as UTF-8 without BOM")
    if [b for b in bom if b not in bom_agent]:
        rep("WARN", f"{len([b for b in bom if b not in bom_agent])} other files under src/ start with a byte-order mark (harmless, Python ignores it)",
            "save as UTF-8 without BOM when convenient: " + ", ".join(b for b in bom if b not in bom_agent))
    for f in [p for p in ROOT.rglob("*.py") if ".venv" not in p.parts and "site-packages" not in p.parts]:
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as e:
            rep("FAIL", f"syntax error in {f.relative_to(ROOT)}", str(e)[:80])
    rep("PASS", "every .py file compiles")

    app = (ROOT / "app.py").read_text(encoding="utf-8-sig")
    # every name app.py imports from our own modules must really exist
    for node in ast.walk(ast.parse(app)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in ("src", "app_panels"):
            path = ROOT / (node.module.replace(".", "/") + ".py")
            have = top_level_names(path) if path.exists() else set()
            missing = [a.name for a in node.names if a.name not in have]
            check(path.exists() and not missing, f"app.py import ok: from {node.module} import {', '.join(a.name for a in node.names)}",
                  f"missing {missing or path}")
    check("run_agent(" in app or "evaluate_claim(" in app, "app.py runs the assessment (run_agent, or evaluate_claim)")
    check("How It Works" not in app, "app.py has no 'How It Works' block")
    check(all(n in app for n in ("Nancy", "Yashasvi", "Rekha")), "app.py lists the three team members")
    ui_py = ROOT / "app_panels" / "ui.py"                     # the MISSING pill may live in the shared UI helpers
    shown = app + (ui_py.read_text(encoding="utf-8-sig") if ui_py.exists() else "")
    check("description" in app and "NOT_ASSESSED" in app and "MISSING" in shown,
          "the app shows rule descriptions, MISSING and NOT_ASSESSED (app.py + app_panels/ui.py)")

    banned = ["auto-approve", "auto_approve", "automatically approved", "medical director"]
    for f in ["app.py", "app_panels/policy_panel.py", "src/agent/evaluate_claim.py", "src/agent/agent_graph.py",
              "src/ui/data_panel.py"]:
        text = (ROOT / f).read_text(encoding="utf-8-sig").lower()
        bad = [w for w in banned if w in text]
        check(not bad, f"no forbidden wording in {f}", f"found {bad}")
    check("### 📋 decision" not in app.lower() and "evaluation & decision" not in app.lower(),
          "app.py has no 'Decision' headings (should say Assessment)")
    ui_text = app + (ROOT / "app_panels" / "report_pdf.py").read_text(encoding="utf-8-sig")
    banned_ui = re.compile(r"\b(approved?|approves|denied|denies|deny|reject(ed|s)?)\b", re.I)
    found = sorted({m.group(0).lower() for m in banned_ui.finditer(ui_text)})
    check(not found, "the app and the PDF never say approved / denied / rejected (a person makes the final decision)",
          f"found {found} in app.py or app_panels/report_pdf.py; use: 'A person makes the final decision.'")
    # The team's decision: the app and the PDF say a PERSON makes the final decision, not "the insurer".
    insurer_says = re.compile(r"insurer\s+(makes|decides)|only the insurer|the insurer makes", re.I)
    where = sorted({name for name, txt in (("app.py", app), ("app_panels/report_pdf.py", (ROOT / "app_panels" / "report_pdf.py").read_text(encoding="utf-8-sig")))
                    if insurer_says.search(txt)})
    check(not where, "the app and the PDF say 'a person makes the final decision' (not 'the insurer')",
          f"still says the insurer decides in: {where}. Search: grep -n -i insurer app.py app_panels/report_pdf.py")
    letter_py = ROOT / "src" / "rag" / "letter.py"
    if letter_py.exists() and re.search(r"FOOTER\s*=.*insurer", letter_py.read_text(encoding="utf-8-sig")):
        rep("WARN", "the letter footer still says 'The insurer makes the final decision.'",
            "the PDF includes the letter, so it would contain both phrases; change src/rag/letter.py FOOTER to match, unless the team decides otherwise")
    for f in ["README.md", "data/DATA_STRUCTURE.txt", "snowflake_schema.md", "app.py"]:
        p = ROOT / f
        if p.exists():
            check("aetna" not in p.read_text(encoding="utf-8-sig").lower(), f"no 'Aetna' in {f}")
    rd = (ROOT / "README.md").read_text(encoding="utf-8-sig")
    if "streamlit run app.py" in rd:
        rep("PASS", "README explains how to run the app")
    else:
        rep("WARN", "README has no 'how to run the app' section", "Nancy's plan item: pip install -> setup_duckdb -> streamlit run app.py")
    setup_txt = (ROOT / "setup_duckdb.py").read_text(encoding="utf-8-sig").upper() if (ROOT / "setup_duckdb.py").exists() else ""
    if setup_txt:
        if "OR REPLACE" in setup_txt or "DROP TABLE IF EXISTS" in setup_txt:
            rep("PASS", "setup_duckdb.py can be re-run safely")
        else:
            rep("WARN", "setup_duckdb.py uses plain CREATE TABLE", "second run will fail with 'table already exists'")
    for f in ("add_procedures.py", "src/add_procedures.py"):
        if (ROOT / f).exists():
            if "PROCEDURES_SAMPLE.CSV" in setup_txt:
                rep("WARN", f"{f} is obsolete and dangerous",
                    "setup_duckdb.py already loads all procedures from the CSV; running this file replaces them with 5 hard-coded rows. Delete it.")
            elif "OR REPLACE" in (ROOT / f).read_text(encoding="utf-8-sig").upper():
                rep("PASS", f"{f} can be re-run safely")
            else:
                rep("WARN", f"{f} uses plain CREATE TABLE", "second run will fail with 'table already exists'")
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").lower()
    check("streamlit" in req and "duckdb" in req, "requirements.txt lists streamlit and duckdb")

    # filter_claims needs no database, so it can be tested without streamlit if it imports
    try:
        import streamlit  # noqa: F401
        from src.ui.data_panel import filter_claims
        labels = ["a", "b", "c"]
        rows = [("C1", "P1", 72148, "Medicare", "NY"), ("C2", "P2", 72148, "SampleCommercial", "CA"),
                ("C3", "P3", 99214, "Medicare", "CA")]
        check(filter_claims(labels, rows, "medicare 72148")[0] == ["a"] and filter_claims(labels, rows, "ca")[0] == ["b", "c"],
              "claim search works ('medicare 72148', and 'ca' does not match Medicare)")
    except ImportError:
        rep("SKIP", "claim search unit check", "streamlit is not installed here")
    except Exception as e:  # noqa: BLE001
        rep("FAIL", "claim search (src/ui/data_panel.py filter_claims)", str(e)[:90])


# -------------------------------------------------------- run other tools
def run_tools():
    head("YOUR TEST SUITES AND THE CITATION CHECKER (run as separate programs; 0 Groq calls)")
    extra = []
    try:
        import agent_tools
        if agent_tools.mcp_available():           # only when the mcp package is installed
            extra = [("MCP round trip: servers 2 and 3 over stdio", [sys.executable, "test_agent_graph.py", "--mcp"], "ALL CHECKS PASSED"),
                     ("MCP round trip: submission server", [sys.executable, "src/mcp_servers/test_submission_server.py", "--mcp"], "ALL CHECKS PASSED")]
        pol_test = ROOT / "src" / "mcp_servers" / "test_policy_server.py"
        if pol_test.exists():
            extra.append(("test_policy_server.py (Yashasvi's MCP server 2, core functions)", [sys.executable, str(pol_test)], ""))
    except Exception:  # noqa: BLE001
        pass
    for label, cmd, ok_text in extra + [
        ("test_evaluate_claim.py", [sys.executable, "test_evaluate_claim.py"], "ALL CHECKS PASSED"),
        ("test_rules.py (all 8 procedure groups, letters)", [sys.executable, "test_rules.py"], "ALL CHECKS PASSED"),
        ("test_agent_graph.py (graph, credit guard, adapter)", [sys.executable, "test_agent_graph.py"], "ALL CHECKS PASSED"),
        ("test_evaluation_tools.py (labeling sheet, scoring, lock, latency)", [sys.executable, "test_evaluation_tools.py"], "ALL CHECKS PASSED"),
        ("test_submission_server.py (simulated submission)", [sys.executable, "src/mcp_servers/test_submission_server.py"], "ALL CHECKS PASSED"),
        ("verify-citations", [sys.executable, "src/rag/rag_pipeline.py", "verify-citations"], "0 missing"),
    ]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                               env={**os.environ, "LLM_PROVIDER": "none"})
            out = p.stdout + p.stderr
            lines = [l.strip(" |+-") for l in out.strip().splitlines()]
            hint = " / ".join(l for l in lines if l)[-300:] or "no output"
            check(p.returncode == 0 and ok_text in out, f"{label}" + (f" -> '{ok_text}'" if ok_text else " (exit code 0)"),
                  f"end of its output: {hint}")
        except Exception as e:  # noqa: BLE001
            rep("FAIL", label, str(e)[:90])


def main():
    con, kind = open_db()
    print(f"(database: {kind})")
    check_data(con, kind)
    check_policy(con)
    check_agent(con)
    check_graph(con)
    con.close()                      # release the DuckDB file before the next programs open it
    check_static()
    run_tools()
    print("\n" + "=" * 60)
    print(f"PASS {COUNT['PASS']}   FAIL {COUNT['FAIL']}   WARN {COUNT['WARN']}   SKIP {COUNT['SKIP']}")
    print("ALL GOOD" if COUNT["FAIL"] == 0 else "SOMETHING NEEDS FIXING -- see the [FAIL] lines above")
    print("""
Now check on screen (python3 -m streamlit run app.py). Keep LLM_PROVIDER unset so nothing calls Groq:
  1. Sidebar: pick C10001 -> Assessment tab -> Run assessment: "Does not meet criteria"; Rule 1 shows
     "At least 6 weeks of conservative treatment, or a red flag", FAIL, and "What the agent saw: ... 3".
  2. Pick C10203 WITHOUT clicking Run assessment: the Assessment tab asks you to click it (no stale result).
  3. Run it: Summary says medicare_lcd_lumbar_mri / region JK.
  4. C10286 -> Run assessment: Rule 1 PASS with a "via red-flag exception" chip.
  5. Turn OFF 'Only procedures in our policy library', pick an office visit (e.g. C10000) -> Run assessment:
     grey "Not assessed", "may not require prior authorization", and no letter offered.
  6. Summary tab, John: no letter is drafted (it goes to staff review first).""")
    sys.exit(1 if COUNT["FAIL"] else 0)


if __name__ == "__main__":
    main()
