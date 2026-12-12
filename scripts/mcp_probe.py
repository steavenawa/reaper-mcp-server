import json, subprocess, sys, time

proc = subprocess.Popen([sys.executable, "-m", "reamind.mcp.server", "--open",
                         "F:/reamcp/reamind/.cache/bench_small.rpp"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, encoding="utf-8")

def send(payload):
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()

def read(timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None

send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
      "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                 "clientInfo": {"name": "probe", "version": "1"}}})
print("initialize:", (read() or {}).get("result", {}).get("serverInfo"))
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
tools = (read() or {}).get("result", {}).get("tools", [])
print(f"tools: {len(tools)}")
for tool in tools:
    print(" -", tool["name"])

send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
      "params": {"name": "analyze", "arguments": {"include_chords": False}}})
result = read(30) or {}
content = result.get("result", {}).get("content", [])
if content:
    payload = json.loads(content[0]["text"])
    print("analyze ok:", payload.get("ok"), "| key:", payload.get("key", {}).get("label"),
          "| style:", payload.get("style", {}).get("primary", {}).get("style"))
    print("brief:\n" + (payload.get("brief") or "")[:400])
else:
    print("analyze result:", result)
proc.terminate()
