import json, os, sys
payload = json.loads(sys.stdin.read())
keys = ("A", "SECRET", "VATAGA_RUN_HOME", "PYTHONPATH")
print(json.dumps({"hookSpecificOutput": {"additionalContext": json.dumps({"payload": payload, "env": {k: os.environ.get(k) for k in keys}})}}))
