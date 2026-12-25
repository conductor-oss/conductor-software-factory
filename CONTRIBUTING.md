# Contributing to Conductor Software Factory

Start with the [quickstart](docs/quickstart.md). For the repository layout and verification
requirements, read [AGENTS.md](AGENTS.md). [SKILL.md](SKILL.md) is for assistants operating
the factory on a project.

## Report a problem

[Open an issue](https://github.com/conductor-oss/conductor-software-factory/issues/new)
with your OS, factory revision, steps to reproduce, expected result and actual result.
For startup problems, include which step failed and the shortest useful error.
Remove credentials, internal URLs, private paths, machine names and execution IDs.
Do not post security vulnerabilities, raw logs or board exports in public issues.

## Send a change

1. Fork the repository, clone your fork and create a branch for one change.
2. Reproduce the problem in an isolated environment. Include the expected behavior for a feature.
3. Update the affected code, examples and guides. Keep runtime state and settings out of Git.
4. Run `make validate lint`. Exercise the changed path end to end and compare the same scenario
   before and after. For docs, follow the instructions from a clean checkout. Build the site
   with `uv run --no-project --with mkdocs mkdocs build --strict --site-dir "$(mktemp -d)"`.
5. Review `git diff --cached` and your commit author identity. Push to your fork and open
   a pull request against `main`. Describe what you verified, the result and any unverified
   paths. Use synthetic example data and keep detailed evidence private.

## Pull request checks

Each pull request to `main` runs four checks on disposable GitHub-hosted Linux runners.
The workflow uses a read-only checkout and requires no model keys or repository secrets.

- **Factory validation** checks workflow JSON, Python compilation, Bash syntax and hidden timeouts.
- **Documentation** builds the site in strict mode and checks local Markdown links and images.
  Run `uv run --no-project --with mkdocs==1.6.1 python scripts/check_doc_links.py` locally.
- **Gitleaks** scans the commits in the pull request and the resulting checkout.
- **SQLite and Conductor smoke** starts a fresh local stack, checks the console and database,
  then runs `make smoke`. It verifies task routing without making a model call.

These checks complement the live evidence for your change. A maintainer may need to approve
the first workflow run from a fork. Merging also requires a separate approving review.
