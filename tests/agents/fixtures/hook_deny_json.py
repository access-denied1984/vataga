import json, sys


def main():
    sys.stdin.read()
    print(json.dumps({"decision": "block", "reason": "blocked by json"}))


if __name__ == "__main__":
    main()
