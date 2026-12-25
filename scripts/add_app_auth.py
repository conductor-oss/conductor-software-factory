"""Add a native, server-only auth library to a project without changing its existing app or login policy."""

import argparse
import json
import shutil
from pathlib import Path


LANGUAGES = {
    "go": ("api-grpc-go", "api-rest-go", "distributed-go", "webapp-react-go"),
    "java": ("api-rest-springboot", "webapp-react-springboot"),
    "python": (
        "agent-harness-conductor",
        "api-mcp-python",
        "api-rest-fastapi",
        "api-rest-flask",
        "webapp-django",
        "webapp-react-fastapi",
        "data-pipeline-python",
        "ml-pipeline-python",
        "library-python",
    ),
    "typescript": (
        "api-rest-fastify",
        "api-rest-nestjs",
        "webapp-nextjs",
        "webapp-nuxt",
        "webapp-sveltekit",
        "webapp-react-fastify",
        "library-typescript",
    ),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument(
        "--language",
        choices=LANGUAGES,
        help="server language (inferred for factory backend projects)",
    )
    args = parser.parse_args()
    project = args.project.resolve()
    if not project.is_dir():
        parser.error("project must be an existing server project directory")
    manifest = project / ".app-template" / "template.json"
    template = json.loads(manifest.read_text())["id"] if manifest.exists() else None
    if template in {"frontend-react-vite", "website-vite", "mobile-flutter"}:
        parser.error(
            "install into the backend, not a browser bundle or native mobile client"
        )
    language = args.language or next(
        (name for name, ids in LANGUAGES.items() if template in ids), None
    )
    if not language:
        parser.error("specify --language for this server project")
    dest = project / "auth"
    if dest.exists() or dest.is_symlink():
        parser.error("auth already exists; no files were changed")
    source = (
        Path(__file__).resolve().parents[1]
        / "app-templates"
        / ("auth-" + language)
        / "scaffold"
    )
    files = json.loads((source.parent / "template.json").read_text())["layout"]
    dest.mkdir()
    try:
        for name in files:
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, dest / name)
    except Exception:
        shutil.rmtree(dest)
        raise
    print(
        f"Created {dest}. Follow auth/README.md to connect your routes; no endpoints were changed."
    )


if __name__ == "__main__":
    main()
