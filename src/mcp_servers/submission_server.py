"""
MCP server 3: simulated submission and status tracking (owner: Rekha).

    python src/mcp_servers/submission_server.py        # stdio transport

Tools (all return the same dicts as submission_core.py, as JSON text):
    submit_request(claim_id, assessment_decision, submitted_by)
    get_status(tracking_id)
    list_submissions(claim_id="")

EVERYTHING is SIMULATED. A person must submit (submitted_by is required). Responses use only
MEETS_CRITERIA / MORE_INFO_NEEDED / DOES_NOT_MEET_CRITERIA. Nothing is printed to stdout except the MCP
protocol; diagnostics go to stderr so they cannot corrupt the stream.

Which server runs: the official `mcp` SDK if its server class can be found (names tried: FastMCP, MCPServer),
otherwise the built-in minimal server in mini_mcp.py, which speaks the same protocol. Force one with the
environment variable PA_MCP_SERVER=sdk or PA_MCP_SERVER=mini.
"""
import importlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import submission_core as core  # noqa: E402


def submit_request(claim_id: str, assessment_decision: str, submitted_by: str) -> str:
    """Record a SIMULATED submission made by a person. assessment_decision is MEETS_CRITERIA, NEEDS_DOCS or
    DOES_NOT_MEET_CRITERIA. submitted_by is the name of the person sending it (required)."""
    return core.submit_request_json(claim_id, assessment_decision, submitted_by)


def get_status(tracking_id: str) -> str:
    """Get the SIMULATED response for a submission: MEETS_CRITERIA, MORE_INFO_NEEDED or DOES_NOT_MEET_CRITERIA."""
    return core.get_status_json(tracking_id)


def list_submissions(claim_id: str = "") -> str:
    """List SIMULATED submissions, optionally only for one claim."""
    return core.list_submissions_json(claim_id or None)


TOOLS = [
    (submit_request, {"claim_id": {"type": "string"}, "assessment_decision": {"type": "string"},
                      "submitted_by": {"type": "string"}}, ["claim_id", "assessment_decision", "submitted_by"]),
    (get_status, {"tracking_id": {"type": "string"}}, ["tracking_id"]),
    (list_submissions, {"claim_id": {"type": "string"}}, []),
]


def _setup_sdk():
    """Return (server, None) if an SDK server class works, else (None, [reasons])."""
    reasons = []
    for module, cls in (("mcp.server.fastmcp", "FastMCP"), ("mcp.server.mcpserver", "MCPServer")):
        try:
            server = getattr(importlib.import_module(module), cls)("priorauth-submission")
            for fn, _props, _req in TOOLS:
                server.tool()(fn)
            return server, None
        except Exception as e:  # noqa: BLE001
            reasons.append(f"{module}.{cls}: {type(e).__name__}: {str(e)[:100]}")
    return None, reasons


def main():
    mode = os.environ.get("PA_MCP_SERVER", "").strip().lower()
    if mode != "mini":
        server, reasons = _setup_sdk()
        if server is not None:
            try:
                server.run()                               # stdio
            except TypeError:
                server.run("stdio")
            return
        if mode == "sdk":
            sys.stderr.write("PA_MCP_SERVER=sdk but no usable SDK server class: " + "; ".join(reasons) + "\n")
            sys.exit(1)
        sys.stderr.write("[submission_server] SDK server class not usable (" + "; ".join(reasons)
                         + "). Using the built-in minimal MCP server (same protocol).\n")
    from mini_mcp import MiniServer
    mini = MiniServer("priorauth-submission")
    for fn, props, required in TOOLS:
        mini.tool(fn.__name__, " ".join((fn.__doc__ or "").split()), props, required)(fn)
    mini.run()


if __name__ == "__main__":
    main()
