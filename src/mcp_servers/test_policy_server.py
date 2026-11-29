"""
Tests for MCP server 2.

    python src/mcp_servers/test_policy_server.py          # plain-function test (no MCP needed)
    python src/mcp_servers/test_policy_server.py --mcp    # also starts the server over stdio and calls the tool

The --mcp test talks to the server with plain JSON-RPC over stdio (the MCP wire protocol),
so it works whether the server uses the mcp SDK or the built-in mini_mcp fallback.
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from policy_server import retrieve_policy_json  # noqa: E402

CASES = [
    (("72149", "SampleCommercial", "CA"), True, "found"),
    (("72148", "Medicare", "CA"), False, "no_policy_for_payer_region"),
    (("99214", "SampleCommercial", "CA"), False, "not_in_library"),
]


def check(result, found, reason, label):
    ok = result.get("found") == found and result.get("reason") == reason
    print(f"  {'PASS' if ok else 'FAIL'}  {label}: found={result.get('found')} reason={result.get('reason')}")
    return ok


def test_function():
    print("Plain function (no MCP):")
    return all(check(json.loads(retrieve_policy_json(*args)), f, r, " ".join(args)) for args, f, r in CASES)


class StdioClient:
    """Minimal MCP client: newline-delimited JSON-RPC 2.0 over the server's stdin/stdout."""

    def __init__(self, script):
        self.proc = subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.next_id = 1

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            msg["id"] = self.next_id
            self.next_id += 1
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read()
                raise RuntimeError(f"server closed the connection. Server error output:\n{err}")
            reply = json.loads(line)
            if reply.get("id") == msg["id"]:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed: {reply['error']}")
                return reply["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=30)


def test_mcp():
    print("\nOver MCP (stdio):")
    client = StdioClient(HERE / "policy_server.py")
    try:
        init = client.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                          "clientInfo": {"name": "test_policy_server", "version": "1.0"}})
        print(f"  server: {init.get('serverInfo', {})}")
        client.send("notifications/initialized", {}, notify=True)
        tools = [t["name"] for t in client.send("tools/list", {}).get("tools", [])]
        print(f"  tools: {tools}")
        ok = "retrieve_policy" in tools
        for args, f, r in CASES:
            res = client.send("tools/call", {"name": "retrieve_policy", "arguments":
                                             {"procedure_code": args[0], "payer": args[1], "state": args[2]}})
            text = next(c["text"] for c in res.get("content", []) if c.get("type") == "text")
            ok = check(json.loads(text), f, r, " ".join(args)) and ok
        return ok
    finally:
        client.close()


if __name__ == "__main__":
    ok = test_function()
    if "--mcp" in sys.argv:
        ok = test_mcp() and ok
    print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
    sys.exit(0 if ok else 1)
