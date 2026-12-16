import json, sys
sys.stdin.read()
print(json.dumps({"hookSpecificOutput": {"additionalContext": "remember this"}}))
