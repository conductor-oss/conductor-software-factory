#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 -c 'from textstats import summarize; assert summarize("") == {"words": 0, "lines": 0}'
result=$(printf 'first line\nsecond line\n' | python3 cli.py)
test "$result" = '{"lines": 2, "words": 4}'
