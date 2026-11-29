"""
Adapter between the agent graph and its tools (owner: Rekha).

The graph never calls retrieve_policy() or the submission functions directly. It calls these wrappers, which
go straight to the Python function by default, and go through an MCP server over stdio when MCP is switched on
(environment variable PA_MCP=1, or use_mcp=True). Both paths return the SAME dict, so the graph does not change.

    server 2  src/mcp_servers/policy_server.py      retrieve_policy            (Yashasvi)
    server 3  src/mcp_servers/submission_server.py  submit_request, get_status (Rekha; SIMULATED)
"""
import asyncio
import json
import os
import sys
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "src" / "mcp_servers"
SERVER_FOR = {"retrieve_policy": "policy_server.py", "submit_request": "submission_server.py",
              "get_status": "submission_server.py", "list_submissions": "submission_server.py"}


def mcp_enabled():
    return os.environ.get("PA_MCP", "").strip().lower() in ("1", "true", "yes")


def mcp_available():
    try:
        import mcp  # noqa: F401
        return True
    except ImportError:
        return False


def _use(use_mcp):
    return mcp_enabled() if use_mcp is None else bool(use_mcp)


def _add(path):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


# ------------------------------------------------------------------ MCP client (stdio)
def _run(coro):
    """Run a coroutine even if an event loop is already running (e.g. inside a notebook)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box = {}

    def worker():
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as e:  # noqa: BLE001
            box["error"] = e
    t = threading.Thread(target=worker)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


def _leaves(exc):
    """The real errors inside nested ExceptionGroups (what the MCP client raises when a server fails)."""
    subs = getattr(exc, "exceptions", None)
    if subs:
        out = []
        for s in subs:
            out += _leaves(s)
        return out
    return [exc]


def call_mcp_tool(tool, arguments, timeout=120):
    """Start the right MCP server over stdio, call one tool, and return its JSON result as a dict."""
    script = MCP_DIR / SERVER_FOR[tool]
    if not script.exists():
        raise FileNotFoundError(f"MCP server file not found: {script}")
    try:
        return _call_mcp_tool(tool, arguments, timeout, script)
    except Exception as e:  # noqa: BLE001
        reasons = "; ".join(f"{type(x).__name__}: {x}" for x in _leaves(e))[:300]
        raise RuntimeError(f"MCP call to {tool} failed ({reasons}). To see why, start the server by hand: "
                           f"python3 {script} < /dev/null") from e


def _call_mcp_tool(tool, arguments, timeout, script):

    async def go():
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=[str(script)], env=dict(os.environ))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool(tool, arguments)
        text = "".join(getattr(c, "text", "") for c in (res.content or []))
        if getattr(res, "isError", False):
            raise RuntimeError(f"MCP tool {tool} failed: {text[:200]}")
        if text.strip():
            return json.loads(text)
        structured = getattr(res, "structuredContent", None)
        if structured:
            return structured.get("result", structured)
        raise RuntimeError(f"MCP tool {tool} returned nothing")
    return _run(asyncio.wait_for(go(), timeout))


# ------------------------------------------------------------------ the tools
def retrieve_policy(procedure_code, payer, state, question=None, use_mcp=None):
    if _use(use_mcp):
        args = {"procedure_code": str(procedure_code), "payer": str(payer), "state": str(state or "")}
        if question:
            args["question"] = question
        return call_mcp_tool("retrieve_policy", args)
    _add(REPO_ROOT / "src" / "rag")
    from retrieve_policy import retrieve_policy as direct
    return direct(procedure_code, payer, state, question)


def _core():
    _add(MCP_DIR)
    import submission_core
    return submission_core


def submit_request(claim_id, assessment_decision, submitted_by, use_mcp=None):
    """SIMULATED. A person submits: submitted_by is required."""
    if _use(use_mcp):
        return call_mcp_tool("submit_request", {"claim_id": str(claim_id), "assessment_decision": assessment_decision,
                                                "submitted_by": str(submitted_by or "")})
    return _core().submit_request(claim_id, assessment_decision, submitted_by)


def get_status(tracking_id, use_mcp=None):
    if _use(use_mcp):
        return call_mcp_tool("get_status", {"tracking_id": str(tracking_id)})
    return _core().get_status(tracking_id)


def list_submissions(claim_id=None, use_mcp=None):
    if _use(use_mcp):
        return call_mcp_tool("list_submissions", {"claim_id": claim_id or ""})
    return _core().list_submissions(claim_id)
