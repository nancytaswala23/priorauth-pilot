"""
Tests for MCP server 3 (simulated submission and status). Run from anywhere:
    python src/mcp_servers/test_submission_server.py          # the core functions, no MCP install needed
    python src/mcp_servers/test_submission_server.py --mcp    # also starts the server and calls it over stdio
"""
import io
import json
import os
import re
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src" / "agent"))
STORE = Path(tempfile.mkdtemp(prefix="pa_sub_")) / "submissions.json"
os.environ["PA_SUBMISSIONS"] = str(STORE)
import submission_core as core  # noqa: E402

FAILED = []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILED.append(label)


banned = re.compile(r"\b(approved?|approves|denied|denies|deny|reject(ed|s)?)\b", re.I)
outputs = []

print("== Submitting (SIMULATED): a person must do it")
buf = io.StringIO()
with redirect_stdout(buf):
    a = core.submit_request("C10286", "MEETS_CRITERIA", "Rekha")
    b = core.submit_request("C10006", "NEEDS_DOCS", "Rekha")
    c = core.submit_request("C10001", "DOES_NOT_MEET_CRITERIA", "Rekha")
outputs += [a, b, c]
check("prints nothing to stdout (it would corrupt the MCP stream)", buf.getvalue() == "")
check("a submission by a named person works and is marked simulated", a["ok"] and a["simulated"] and a["status"] == "SUBMITTED")
check("tracking ids are sequential and readable", (a["tracking_id"], b["tracking_id"], c["tracking_id"]) == ("SIM-00001", "SIM-00002", "SIM-00003"))
for who in ("", "   ", None):
    r = core.submit_request("C10286", "MEETS_CRITERIA", who)
    outputs.append(r)
    check(f"submitted_by={who!r} is refused: the agent never submits on its own", not r["ok"] and "person" in r["error"])
r = core.submit_request("C10286", "APPROVED", "Rekha")
outputs.append(r)
check("an unknown decision value is refused", not r["ok"])
check("an empty claim id is refused", not core.submit_request("", "MEETS_CRITERIA", "Rekha")["ok"])
check("refused submissions are not stored", len(core.list_submissions()["submissions"]) == 3)

print("\n== Status (SIMULATED): only three phrases")
want = {a["tracking_id"]: ("MEETS_CRITERIA", "Meets criteria", None),
        b["tracking_id"]: ("MORE_INFO_NEEDED", "More info needed", "CARC 16 (simulated)"),
        c["tracking_id"]: ("DOES_NOT_MEET_CRITERIA", "Doesn't meet criteria", None)}
for tid, (resp, label, code) in want.items():
    s = core.get_status(tid)
    outputs.append(s)
    check(f"{tid}: {resp} / '{label}'" + (f" / {code}" if code else ""),
          s["found"] and s["simulated"] and s["response"] == resp and s["response_label"] == label and s["reason_code"] == code)
check("every status says it is simulated and that a person decides", all("SIMULATED" in core.get_status(t)["message"] and "person" in core.get_status(t)["message"] for t in want))
s = core.get_status("SIM-99999")
outputs.append(s)
check("an unknown tracking id is reported as not found", s["found"] is False)

print("\n== Listing and storage")
check("list for one claim", core.list_submissions("C10286")["count"] == 1)
check("list all", core.list_submissions()["count"] == 3)
data = json.loads(STORE.read_text(encoding="utf-8"))
check("the store is valid JSON with one record per submission", isinstance(data, list) and len(data) == 3)
check("no temp file is left behind", not list(STORE.parent.glob("*.tmp")))
check("the JSON-string versions (what the MCP tools return) parse to the same dicts",
      json.loads(core.get_status_json("SIM-00002")) == core.get_status("SIM-00002")
      and json.loads(core.list_submissions_json())["count"] == 3)

print("\n== Wording")
outputs += [core.list_submissions(), json.loads(core.get_status_json("SIM-00001"))]
check("no output ever says approved / denied / rejected",
      not any(banned.search(json.dumps(o, default=str)) for o in outputs) and not banned.search(core.SIM_NOTE))
check("the only response words are the three agreed phrases",
      set(core.RESPONSE_FOR.values()) == {"MEETS_CRITERIA", "MORE_INFO_NEEDED", "DOES_NOT_MEET_CRITERIA"})

print("\n== The built-in minimal MCP server speaks the protocol (no SDK needed)")
import subprocess


def rpc(lines):
    """Start the server in 'mini' mode, send JSON-RPC lines, return (process, parsed stdout lines)."""
    env = {**os.environ, "PA_SUBMISSIONS": str(STORE.parent / "mini_store.json"), "PA_MCP_SERVER": "mini"}
    text = "\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines) + "\n"
    p = subprocess.run([sys.executable, str(HERE / "submission_server.py")], input=text, capture_output=True,
                       text=True, timeout=30, env=env)
    return p, [json.loads(x) for x in p.stdout.splitlines() if x.strip()]


call = lambda i, name, args: {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}  # noqa: E731
p, out = rpc([
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01", "capabilities": {}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "ping"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    call(4, "submit_request", {"claim_id": "C10286", "assessment_decision": "NEEDS_DOCS", "submitted_by": "Rekha"}),
    call(5, "submit_request", {"claim_id": "C10286", "assessment_decision": "NEEDS_DOCS", "submitted_by": ""}),
    call(6, "get_status", {"tracking_id": "SIM-00001"}),
    call(7, "no_such_tool", {}),
    {"jsonrpc": "2.0", "id": 8, "method": "no/such/method"},
    "this is not json",
])
by_id = {m.get("id"): m for m in out}
check("exits cleanly at the end of input, with nothing but protocol messages on stdout",
      p.returncode == 0 and len(out) == 9 and all(m.get("jsonrpc") == "2.0" for m in out))   # 8 requests + 1 garbage line
check("initialize: echoes the client's protocol version and advertises tools",
      by_id[1]["result"]["protocolVersion"] == "2099-01-01" and "tools" in by_id[1]["result"]["capabilities"]
      and by_id[1]["result"]["serverInfo"]["name"] == "priorauth-submission")
check("the 'initialized' notification gets no reply (9 replies: 8 requests and 1 garbage line)", len(out) == 9 and all(m.get("id") != 99 for m in out))
check("ping answers with an empty result", by_id[2]["result"] == {})
tools = {t_["name"]: t_ for t_ in by_id[3]["result"]["tools"]}
check("tools/list: the 3 tools, each with a description and a JSON schema",
      set(tools) == {"submit_request", "get_status", "list_submissions"}
      and all(t_["description"] and t_["inputSchema"]["type"] == "object" for t_ in tools.values())
      and tools["submit_request"]["inputSchema"]["required"] == ["claim_id", "assessment_decision", "submitted_by"])
r4 = json.loads(by_id[4]["result"]["content"][0]["text"])
check("tools/call submit_request: a result with text content and the tracking id", by_id[4]["result"]["isError"] is False and r4["ok"] and r4["tracking_id"] == "SIM-00001")
r5 = json.loads(by_id[5]["result"]["content"][0]["text"])
check("tools/call: a submission without a person's name is refused inside the result", r5["ok"] is False)
r6 = json.loads(by_id[6]["result"]["content"][0]["text"])
check("tools/call get_status: MORE_INFO_NEEDED with CARC 16 (simulated)", r6["response"] == "MORE_INFO_NEEDED" and r6["reason_code"] == "CARC 16 (simulated)")
check("an unknown tool is a JSON-RPC error (-32602)", by_id[7]["error"]["code"] == -32602)
check("an unknown method is a JSON-RPC error (-32601)", by_id[8]["error"]["code"] == -32601)
check("garbage input is a parse error (-32700) and does not stop the server", by_id[None]["error"]["code"] == -32700)
outputs += [json.loads(m["result"]["content"][0]["text"]) for m in out if "result" in m and "content" in m["result"]]
check("no reply from the built-in server says approved / denied / rejected", not any(banned.search(json.dumps(m)) for m in out))

if "--mcp" in sys.argv:
    print("\n== Over MCP (stdio)")
    import agent_tools
    if not agent_tools.mcp_available():
        check("mcp is installed (python3 -m pip install mcp)", False)
    else:
        s = agent_tools.submit_request("C10286", "MEETS_CRITERIA", "Rekha", use_mcp=True)
        t = agent_tools.get_status(s["tracking_id"], use_mcp=True)
        check("submit then status over MCP", s["ok"] and s["simulated"] and t["response"] == "MEETS_CRITERIA")
        check("a submission without a person's name is refused over MCP", not agent_tools.submit_request("C10286", "MEETS_CRITERIA", "", use_mcp=True)["ok"])
        check("list over MCP", agent_tools.list_submissions(use_mcp=True)["count"] >= 1)

print("\nFAILED:" if FAILED else "\nALL CHECKS PASSED")
for f in FAILED:
    print("  -", f)
sys.exit(1 if FAILED else 0)
