"""
A minimal MCP server over stdio, with NO SDK dependency (owner: Rekha).

MCP over stdio is newline-delimited JSON-RPC 2.0. This implements what a client needs to use tools:
initialize, ping, tools/list and tools/call (plus the "initialized" notification). Any MCP client, including
the official SDK client used by agent_tools.py, can talk to it.

It exists so a server still works when the installed `mcp` package names or moves its server class (that
happened between SDK versions). submission_server.py uses the SDK when it can and this when it cannot.

    server = MiniServer("my-server")
    @server.tool("echo", "Echo text back", {"text": {"type": "string"}}, required=["text"])
    def echo(text): return text
    server.run()

Nothing is ever written to stdout except protocol messages; diagnostics go to stderr.
"""
import json
import sys

DEFAULT_PROTOCOL = "2025-03-26"


class MiniServer:
    def __init__(self, name, version="1.0.0"):
        self.name, self.version = name, version
        self.tools = {}                                   # name -> (description, input schema, function)

    def tool(self, name, description, properties, required=()):
        schema = {"type": "object", "properties": properties, "required": list(required)}

        def register(fn):
            self.tools[name] = (description, schema, fn)
            return fn
        return register

    # --------------------------------------------------------------- one message in, zero or one out
    def handle(self, msg):
        if not isinstance(msg, dict) or "method" not in msg:
            return None                                   # a response or junk: nothing to answer
        method, params, mid = msg["method"], msg.get("params") or {}, msg.get("id")
        notification = "id" not in msg

        def ok(result):
            return {"jsonrpc": "2.0", "id": mid, "result": result}

        def err(code, message):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

        if method == "initialize":
            return ok({"protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                       "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": self.name, "version": self.version}})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s, _f) in self.tools.items()]})
        if method == "tools/call":
            name = params.get("name")
            if name not in self.tools:
                return err(-32602, f"Unknown tool: {name}")
            try:
                out = self.tools[name][2](**(params.get("arguments") or {}))
                text = out if isinstance(out, str) else json.dumps(out)
                return ok({"content": [{"type": "text", "text": text}], "isError": False})
            except Exception as e:  # noqa: BLE001  (a tool failing is reported to the client, like the SDK does)
                return ok({"content": [{"type": "text", "text": f"Error: {type(e).__name__}: {e}"}], "isError": True})
        if notification:
            return None                                   # notifications/initialized, cancelled, ...
        return err(-32601, f"Method not found: {method}")

    def run(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                reply = self.handle(json.loads(line))
            except ValueError:
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            if reply is not None:
                sys.stdout.write(json.dumps(reply) + "\n")
                sys.stdout.flush()
