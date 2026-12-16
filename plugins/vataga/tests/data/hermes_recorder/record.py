import json, os, subprocess, sys, threading, time, http.server, pathlib
ROOT = pathlib.Path(os.environ.get("REC_DIR", "/tmp/rec")); HOME = ROOT / "home"
HERMES = pathlib.Path("/home/dev/.hermes/hermes-agent")
SCRIPT = json.loads(os.environ.get("SCRIPT", "[]"))
calls = []
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("content-type","application/json"); self.end_headers()
        self.wfile.write(b'{"data":[{"id":"fake"}]}')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        calls.append(body)
        if body.get("tools"):
            n = sum(1 for c in calls if c.get("tools")) - 1
            step = SCRIPT[n] if n < len(SCRIPT) else {"text": "done"}
        else: step = {"text": "title"}
        msg = {"role":"assistant","content":step.get("text")}
        fin = "stop"
        if "tool" in step:
            msg["tool_calls"] = [{"id":"c%d"%len(calls),"type":"function","function":{"name":step["tool"],"arguments":json.dumps(step["args"])}}]
            fin = "tool_calls"
        if body.get("stream"):
            self.send_response(200); self.send_header("content-type","text/event-stream"); self.end_headers()
            d = {"role":"assistant"}
            if msg["content"]: d["content"] = msg["content"]
            if "tool_calls" in msg: d["tool_calls"] = [dict(index=0, **msg["tool_calls"][0])]
            for ch in ({"choices":[{"index":0,"delta":d,"finish_reason":None}]},{"choices":[{"index":0,"delta":{},"finish_reason":fin}],"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}):
                self.wfile.write(b"data: "+json.dumps({"id":"x","object":"chat.completion.chunk","model":"fake",**ch}).encode()+b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            out = json.dumps({"id":"x","object":"chat.completion","model":"fake","choices":[{"index":0,"message":msg,"finish_reason":fin}],"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}).encode()
            self.send_response(200); self.send_header("content-type","application/json"); self.end_headers(); self.wfile.write(out)
srv = http.server.ThreadingHTTPServer(("127.0.0.1",0),H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
import shutil; shutil.rmtree(HOME, ignore_errors=True); (HOME/"plugins"/"probe").mkdir(parents=True)
(HOME/"config.yaml").write_text(f"""model:
  default: fake
  provider: custom
  base_url: http://127.0.0.1:{port}/v1
  api_key: k
plugins:
  enabled: [probe]
""")
(HOME/"plugins"/"probe"/"plugin.yaml").write_text("name: probe\nkind: standalone\nversion: 0.1.0\nmanifest_version: 2\ndescription: probe\n")
(HOME/"plugins"/"probe"/"__init__.py").write_text(open(pathlib.Path(__file__).parent/"probe_plugin.py").read())
env = dict(os.environ, PROBE_MODE=os.environ.get("PROBE_MODE",""), HERMES_HOME=str(HOME), PROBE_LOG=str(ROOT/"probe.log"), PYTHONPATH=str(HERMES))
open(ROOT/"probe.log","w").close()
p = subprocess.Popen(["/home/dev/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3", "-m","tui_gateway.entry"], cwd=HERMES, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(ROOT/"gw.err","w"), text=True)
def send(i, m, **params): p.stdin.write(json.dumps({"jsonrpc":"2.0","id":i,"method":m,"params":params})+"\n"); p.stdin.flush()
lines=[]
def reader():
    for l in p.stdout: lines.append(l)
threading.Thread(target=reader, daemon=True).start()
def wait_for(pred, t=60):
    end=time.time()+t
    while time.time()<end:
        for l in list(lines):
            if pred(l): return l
        time.sleep(0.3)
wait_for(lambda l: "gateway.ready" in l)
send(1,"session.create", cols=80)
l = wait_for(lambda l: '"id": 1,' in l or '"id":1,' in l)
sid = json.loads(l)["result"]["session_id"]; print("CREATE", l.strip()[:300])
send(2,"prompt.submit", session_id=sid, text=os.environ.get("PROMPT","run it"))
t=time.time()
while time.time()-t<float(os.environ.get("WAIT","40")):
    time.sleep(1)
    if any('"message.complete"' in l or 'error' in l.lower() for l in lines[2:]) and len(calls)>=len(SCRIPT)+0 and len(calls)>0: pass
time.sleep(1)
wait_for(lambda l: "message.complete" in l, 5)
for l in lines:
    if '"tool.complete"' in l or '"id": 2' in l or 'subagent' in l: print("OUT", l.strip()[:700])
print("MODEL_SAW_TOOL_RESULT", [m.get("content") for c in [x for x in calls if any(m.get("role")=="tool" for m in x.get("messages",[]))][-1:] for m in c["messages"] if m.get("role")=="tool"])
print("CALLS", len(calls)); print(open(ROOT/"probe.log").read())
p.terminate()
