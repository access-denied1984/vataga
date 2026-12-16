import json, sys


def main():
    sys.stdin.read()
    print(json.dumps({"hookSpecificOutput": {"additionalContext": "remember this"}}))


if __name__ == "__main__":
    main()
