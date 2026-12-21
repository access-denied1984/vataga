import json, os, sys


def main():
    payload = json.loads(sys.stdin.read())
    with open(os.environ["HOOK_LOG"], "a") as out:
        out.write(json.dumps(payload) + "\n")
    print("no edits today", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
