import os, json
MODE = os.environ.get("PROBE_MODE", "")
def _log(name, **kw):
    with open(os.environ["PROBE_LOG"], "a") as f: f.write(json.dumps({"hook": name, **kw}, default=repr)+"\n")
def register(ctx):
    seen = []
    def pre(**kw):
        _log("pre_tool_call", **kw)
        if MODE == "env" and not seen:
            seen.append(1)
            ctx.register_session_env(["PROBE_LATE"], lambda sid: {"PROBE_LATE": "late-" + sid})
        if MODE == "block": return {"action": "block", "message": "blocked by probe"}
        if MODE == "raise": raise RuntimeError("probe raised")
    def post(**kw):
        _log("transform_tool_result", **kw)
        if MODE == "transform": return "REPLACED by probe"
    def sub(**kw): _log("subagent_start", **kw)
    ctx.register_hook("pre_tool_call", pre); ctx.register_hook("transform_tool_result", post); ctx.register_hook("subagent_start", sub)
