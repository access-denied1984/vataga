import json, sys
payload = json.loads(sys.stdin.read())
seen = payload.get("tool_response")
suffix = sys.argv[1] if len(sys.argv) > 1 else "x"
print(json.dumps({"hookSpecificOutput": {"updatedToolOutput": f"{seen}+{suffix}"}}))
