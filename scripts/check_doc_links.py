"""Check local links and images in tracked Markdown, including guides outside the site."""
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import markdown


class Links(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.missing = []

    def handle_starttag(self, tag, attrs):
        target = dict(attrs).get({"a": "href", "img": "src"}.get(tag))
        if not target:
            return
        url = urlsplit(target)
        if url.scheme or url.netloc or not url.path:
            return
        base = Path.cwd() if url.path.startswith("/") else self.source.parent
        if not (base / unquote(url.path.lstrip("/"))).exists():
            self.missing.append(f"{self.source}: {target}")


if __name__ == "__main__":
    files = subprocess.check_output(["git", "ls-files", "-z", "*.md"]).decode().strip("\0").split("\0")
    errors = []
    for filename in files:
        page = Links(Path(filename))
        page.feed(markdown.markdown(page.source.read_text(), extensions=["fenced_code", "tables"]))
        page.close()
        errors.extend(page.missing)
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked local links in {len(files)} Markdown files")
