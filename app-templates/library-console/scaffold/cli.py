import argparse
import json
import sys

from textstats import summarize


def main():
    parser = argparse.ArgumentParser(description="Count lines and words as JSON.")
    parser.add_argument("text", nargs="?", help="text to count (default: standard input)")
    args = parser.parse_args()
    print(json.dumps(summarize(sys.stdin.read() if args.text is None else args.text)))


if __name__ == "__main__":
    main()
