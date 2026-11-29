"""
MCP server 2: policy retrieval (owner: Yashasvi).

A thin MCP wrapper around retrieve_policy(). The plain Python function stays the core,
so tests and the graph's default path call it directly and need no MCP install.

Tool:   retrieve_policy(procedure_code, payer, state, question=None)
Returns exactly the dict from src/rag/retrieve_policy.py, as JSON text (including "reason").

Transport: stdio. Run it directly (a client such as the graph's MCP adapter starts it):
    python src/mcp_servers/policy_server.py

Credits: this server never calls an LLM by itself. An LLM is only used when a `question` is
passed AND the .env settings enable it (LLM_PROVIDER + ABSTAIN_METHOD=llm), exactly as in
retrieve_policy(). Lookups without a question are free.
"""

import contextlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
for p in (REPO_ROOT, REPO_ROOT / "src" / "rag"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from retrieve_policy import retrieve_policy as _retrieve_policy  # noqa: E402


def retrieve_policy_json(procedure_code: str, payer: str, state: str, question: str | None = None) -> str:
    """Core function used by the tool. Plain Python, no MCP needed (used by tests)."""
    # stdio servers must keep stdout for the protocol only: send any library output to stderr
    with contextlib.redirect_stdout(sys.stderr):
        result = _retrieve_policy(str(procedure_code), payer, state, question or None)
    return json.dumps(result, default=str)


TOOL_DESCRIPTION = (
    "Find the synthetic payer policy for a procedure, payer and patient state. "
    "Returns JSON with: found, reason (found / not_in_library / no_policy_for_payer_region), "
    "procedure_code, payer, state, patient_region, jurisdiction, policy_id, synthetic, "
    "sections [{chunk_id, section, text, score}], answers_question, message. "
    "With a question, returns the top 3 matching sections instead of the main sections."
)
TOOL_PROPERTIES = {
    "procedure_code": {"type": "string", "description": "CPT/HCPCS code, e.g. 72148"},
    "payer": {"type": "string", "description": "Medicare or SampleCommercial"},
    "state": {"type": "string", "description": "Two-letter patient state, e.g. CA"},
    "question": {"type": "string", "description": "Optional question to search the policy"},
}
TOOL_REQUIRED = ["procedure_code", "payer", "state"]

# Where the SDK's server class lives differs between mcp versions, so try each in turn.
SDK_CANDIDATES = [
    ("mcp.server.fastmcp", "FastMCP"),
    ("mcp.server.mcpserver", "MCPServer"),
    ("mcp.server", "MCPServer"),
    ("mcp.server", "FastMCP"),
]


def _sdk_server_class():
    import importlib
    errors = []
    for module_name, class_name in SDK_CANDIDATES:
        try:
            return getattr(importlib.import_module(module_name), class_name), f"{module_name}.{class_name}"
        except Exception as e:  # ImportError, AttributeError, ...
            errors.append(f"{module_name}.{class_name}: {type(e).__name__}: {e}")
    return None, errors


def build_server():
    """SDK server if available, otherwise the team's built-in mini server (same protocol)."""
    cls, info = _sdk_server_class()
    if cls is not None:
        server = cls("priorauth-policy")

        @server.tool()
        def retrieve_policy(procedure_code: str, payer: str, state: str, question: str | None = None) -> str:
            return retrieve_policy_json(procedure_code, payer, state, question)

        retrieve_policy.__doc__ = TOOL_DESCRIPTION
        print(f"[policy_server] using SDK class {info}", file=sys.stderr)
        return server

    # Fallback: src/mcp_servers/mini_mcp.py (Rekha's minimal MCP server, no SDK needed)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from mini_mcp import MiniServer
    except Exception as e:
        print("[policy_server] could not start: no MCP SDK server class found and mini_mcp is missing.",
              file=sys.stderr)
        for line in info:
            print(f"  tried {line}", file=sys.stderr)
        print(f"  mini_mcp: {type(e).__name__}: {e}", file=sys.stderr)
        raise SystemExit(1)

    server = MiniServer("priorauth-policy")

    @server.tool("retrieve_policy", TOOL_DESCRIPTION, TOOL_PROPERTIES, required=TOOL_REQUIRED)
    def retrieve_policy(procedure_code, payer, state, question=None):
        return retrieve_policy_json(procedure_code, payer, state, question)

    print("[policy_server] using built-in mini_mcp server", file=sys.stderr)
    return server


if __name__ == "__main__":
    build_server().run()   # stdio transport by default
