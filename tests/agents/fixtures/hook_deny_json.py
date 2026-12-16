import json, sys
sys.stdin.read()
print(json.dumps({"decision": "block", "reason": "blocked by json"}))
