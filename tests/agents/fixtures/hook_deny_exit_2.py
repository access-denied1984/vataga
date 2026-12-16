import sys


def main():
    sys.stdin.read()
    print("no shell today", file=sys.stderr)
    sys.exit(2)


if __name__ == "__main__":
    main()
