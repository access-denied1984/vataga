import json, os, sys


def main():
    payload = json.loads(sys.stdin.read())
    with open(os.environ["HOOK_LOG"], "a") as out:
        out.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    main()
