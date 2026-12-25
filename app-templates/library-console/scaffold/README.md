# Text stats

Run `python3 cli.py 'hello world'` or pipe a file into `python3 cli.py` to get line and word counts as JSON. No installation, server or container is needed.

Use the same operation from another Python program: `from textstats import summarize`, then `summarize('hello world')`. Run `sh scripts/check.sh` to check both interfaces.
