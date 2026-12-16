import sys


def main():
    sys.stdin.read()
    print("boom happened", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
