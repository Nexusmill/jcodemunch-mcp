"""Minimal stdio JSON-RPC language server used by tests/test_lsp_bridge_process.py.

argv[1] selects a misbehaviour mode:
  normal          well-behaved server
  stderr_flood    writes 8 MB to stderr before answering the first definition request
  stray_line      emits a stray blank line on stdout before the first definition response
  bad_json        emits a well-framed but non-JSON body before the first definition response
  die             exits without answering the first definition request
  server_request  sends a server->client request whose id equals the pending client id,
                  then the real response; a later definition at line 99 reports whether the
                  client ever answered that server request (uri /ok vs /missing)
  silent          never answers anything (initialize times out)
"""
import json
import os
import sys

MODE = sys.argv[1] if len(sys.argv) > 1 else "normal"
OUT = sys.stdout.buffer
IN = sys.stdin.buffer
TARGET_URI = "file:///tmp/target.py"


def send(obj):
    body = json.dumps(obj).encode("utf-8")
    OUT.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    OUT.flush()


def read():
    headers = {}
    while True:
        line = IN.readline()
        if not line:
            return None
        s = line.decode("ascii", "replace").strip()
        if not s:
            break
        k, _, v = s.partition(":")
        headers[k.strip().lower()] = v.strip()
    n = int(headers.get("content-length", "0"))
    if n <= 0:
        return None
    return json.loads(IN.read(n))


def location(uri=TARGET_URI):
    return {"uri": uri, "range": {"start": {"line": 3, "character": 4}, "end": {"line": 3, "character": 10}}}


first_definition = True
server_request_answered = False

while True:
    msg = read()
    if msg is None:
        break
    if MODE == "silent":
        continue
    method = msg.get("method")
    rid = msg.get("id")
    if method is None and rid is not None:
        # a response (result or error) to one of OUR requests
        server_request_answered = True
        continue
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"capabilities": {"definitionProvider": True}}})
    elif method == "shutdown":
        send({"jsonrpc": "2.0", "id": rid, "result": None})
    elif method == "exit":
        os._exit(0)
    elif method == "textDocument/definition":
        line = (msg.get("params") or {}).get("position", {}).get("line", 0)
        if line == 99:
            send({"jsonrpc": "2.0", "id": rid,
                  "result": [location("file:///ok" if server_request_answered else "file:///missing")]})
            continue
        if MODE == "stderr_flood" and first_definition:
            chunk = b"x" * 65536
            for _ in range(128):  # 8 MB
                sys.stderr.buffer.write(chunk)
                sys.stderr.buffer.flush()
        elif MODE == "stray_line" and first_definition:
            OUT.write(b"\r\n")
            OUT.flush()
        elif MODE == "bad_json" and first_definition:
            body = b"{not json"
            OUT.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
            OUT.flush()
        elif MODE == "die":
            os._exit(0)
        elif MODE == "server_request" and first_definition:
            send({"jsonrpc": "2.0", "id": rid, "method": "workspace/configuration",
                  "params": {"items": [{"section": "python"}]}})
        first_definition = False
        send({"jsonrpc": "2.0", "id": rid, "result": [location()]})
    else:
        if rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "result": None})
