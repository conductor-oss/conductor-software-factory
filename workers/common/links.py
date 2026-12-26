"""What a pasted link points at: a repository, an issue or a pull request (docs/WORK_FROM_LINK.md).

Only configured authorities can supply API URLs or receive credentials.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


class LinkError(ValueError):
    """A link the harness cannot work from, said in words a person can act on."""


@dataclass(frozen=True)
class Link:
    provider: str
    slug: str              # owner/repo
    kind: str              # "repo" | "issue" | "pull" | "ci_run" (number = run id) | "number" (owner/repo#12: issue or pull, resolved later)
    number: int = 0
    base: str = ""         # a branch named by the link (…/tree/<branch>)
    url: str = ""
    host: str = "github.com"

    @property
    def key(self):
        return repository_key(self.provider, self.host, self.slug)

    def as_dict(self) -> dict:
        return {"provider": self.provider, "host": self.host, "repositoryKey": self.key, "slug": self.slug, "kind": self.kind, "number": self.number,
                "base": self.base, "url": self.url}


_NAME = r"[A-Za-z0-9_.-]+"
_SHORT = re.compile(rf"^({_NAME})/({_NAME})(?:#(\d+))?$")
_OTHER_HOSTS = {
    "gitlab.com": "GitLab", "bitbucket.org": "Bitbucket", "dev.azure.com": "Azure DevOps",
    "visualstudio.com": "Azure DevOps", "atlassian.net": "Jira", "linear.app": "Linear",
}


def _repo_name(name: str) -> str:
    return name[:-4] if name.endswith(".git") else name


def _github(link: str) -> Link:
    """``https://github.com/o/r[/issues/N | /pull/N[/…] | /tree/<branch>]``, ``git@github.com:o/r.git``,
    ``o/r`` or ``o/r#N``."""
    s = str(link or "").strip()
    if not s:
        raise LinkError("No link given.")
    if s.startswith("git@"):
        host, _, path = s[4:].partition(":")
        if host.lower() != "github.com":
            raise LinkError(_unsupported(host, s))
        owner, _, name = path.strip("/").partition("/")
        if not owner or not name:
            raise LinkError(f"Not a repository link: {s}")
        return Link("github", f"{owner}/{_repo_name(name)}", "repo", url=f"https://github.com/{owner}/{_repo_name(name)}")
    m = _SHORT.match(s)
    if m:
        slug = f"{m.group(1)}/{_repo_name(m.group(2))}"
        if m.group(3):
            return Link("github", slug, "number", int(m.group(3)), url=f"https://github.com/{slug}/issues/{m.group(3)}")
        return Link("github", slug, "repo", url=f"https://github.com/{slug}")
    if "://" not in s:
        s = "https://" + s
    try:
        parts = urlsplit(s)
        host = (parts.hostname or "").lower().removeprefix("www.")
    except ValueError as e:
        # urlsplit raises ValueError on a malformed URL (an unclosed "[", a bad port): a plain ValueError here was not
        # a LinkError, so intake retried it and the console's launch raised instead of showing it on the form.
        raise LinkError(f"Not a valid link ({e}): {s}") from None
    if host != "github.com":
        raise LinkError(_unsupported(host, s))
    segs = [unquote(p) for p in parts.path.split("/") if p]
    if len(segs) < 2:
        raise LinkError(f"Not a repository, issue or pull request link: {s}")
    slug = f"{segs[0]}/{_repo_name(segs[1])}"
    rest = segs[2:]
    clean = f"https://github.com/{slug}"
    if not rest:
        return Link("github", slug, "repo", url=clean)
    if rest[0] in ("issues", "pull", "pulls") and len(rest) > 1 and rest[1].isdigit():
        kind = "issue" if rest[0] == "issues" else "pull"
        return Link("github", slug, kind, int(rest[1]), url=f"{clean}/{'issues' if kind == 'issue' else 'pull'}/{rest[1]}")
    if rest[0] in ("tree", "blob") and len(rest) > 1:
        # A branch name may contain slashes; for a blob link the file path follows it, and the two cannot be
        # told apart from the URL alone, so a blob link names its first segment as the branch.
        branch = "/".join(rest[1:]) if rest[0] == "tree" else rest[1]
        return Link("github", slug, "repo", base=branch, url=clean)
    if (rest[0] == "actions" and len(rest) >= 3 and rest[1] == "runs" and rest[2].isdigit()
            and (len(rest) == 3 or (len(rest) == 5 and rest[3] == "job" and rest[4].isdigit()))):
        # The job segment (…/job/<job>) is accepted but not stored: intake reads the whole run's failed jobs,
        # not one job, so the run id (rest[2]) is the only number a "ci_run" link carries.
        run_url = f"{clean}/actions/runs/{rest[2]}"
        return Link("github", slug, "ci_run", int(rest[2]), url=run_url)
    raise LinkError(f"Not a repository, issue or pull request link: {s}")


# A self-hosted forge is named for its software (gitlab.example.com): its slug, looked up on github.com, could name an
# unrelated repository there instead of failing.
_FORGE_WORDS = {"gitlab": "GitLab", "bitbucket": "Bitbucket", "gitea": "Gitea", "forgejo": "Forgejo",
                "codeberg": "Codeberg"}


def _other_host(host: str) -> str:
    """The name of a known host that is not GitHub (``gitlab.com`` → GitLab, ``gitlab.example.com`` → GitLab), ""
    for any other host."""
    host = host.lower()
    return (next((v for k, v in _OTHER_HOSTS.items() if host == k or host.endswith("." + k)), "")
            or next((v for k, v in _FORGE_WORDS.items() if k in host), ""))


def foreign_host(remote: str) -> str:
    """The name of the known non-GitHub host a git remote points at, "" otherwise. Lenient where ``parse`` is strict:
    an SSH alias (``git@github.com-work:o/r``) or GitHub's SSH over 443 (``ssh.github.com:443``) is a GitHub remote
    that ``parse`` would refuse, so a remote is refused only for a host known to be elsewhere."""
    s = str(remote or "").strip()
    if "://" in s:
        try:
            return _other_host(urlsplit(s).hostname or "")
        except ValueError:
            return ""
    if "@" in s.split(":", 1)[0]:
        return _other_host(s.split(":", 1)[0].rsplit("@", 1)[-1])
    return ""


def _unsupported(host: str, link: str) -> str:
    name = _other_host(host) or host or "this host"
    return (f"{name} links are not supported yet ({link}). GitHub issue, pull request and repository links "
            "work today; for another host, give a local checkout as the repository path and the request as text.")


_PROVIDERS = {"github.com": "github", "gitlab.com": "gitlab", "bitbucket.org": "bitbucket",
              "dev.azure.com": "azure"}


def providers():
    result = dict(_PROVIDERS)
    configured = json.loads(os.environ.get("CSF_GIT_HOSTS") or "{}")
    for host, provider in configured.items():
        if (host in result or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", host)
                or provider not in {"gitlab", "github", "bitbucket-server", "git", "gitea", "forgejo"}):
            raise LinkError("Invalid CSF_GIT_HOSTS entry")
        result[host] = provider
    return result


def repository_key(provider, host, slug):
    # Keep existing github.com standing grants. A self-managed installation is a different authority.
    if host == "github.com" and provider == "github":
        return f"github:{slug}"
    return f"{provider}:{host}/{slug}"


def parse(link: str) -> Link:
    value = str(link or "").strip()
    if not value or _SHORT.fullmatch(value):
        ref = _github(value)
        if any(p in ("", ".", "..") for p in ref.slug.split("/")):
            raise LinkError("Invalid repository name")
        return ref
    if value.startswith("git@"):
        host, sep, path = value[4:].partition(":")
        if not sep:
            raise LinkError("Invalid SSH remote")
        value = "https://" + host + "/" + path
    try:
        u = urlsplit(value if "://" in value else "https://" + value)
        host = (u.hostname or "").lower().removeprefix("www.")
        if u.port and (u.scheme, u.port) not in (("https", 443), ("ssh", 22)):
            host += f":{u.port}"
    except ValueError:
        raise LinkError("Invalid repository address") from None
    if u.scheme not in ("https", "ssh") or u.password is not None or (u.username is not None and
            (u.scheme != "ssh" or u.username != "git")):
        raise LinkError("Use an HTTPS repository link without credentials or a Git SSH remote")
    provider = providers().get(host)
    if not provider:
        raise LinkError(f"Unsupported repository host {host}. Configure CSF_GIT_HOSTS or use a local checkout.")
    parts = [unquote(x) for x in u.path.strip("/").split("/")]
    if len(parts) < 2 or any(x in ("", ".", "..") or not re.fullmatch(_NAME, x) for x in parts):
        raise LinkError("Invalid repository path")
    if provider == "github":
        if _repo_name(parts[1]) in ("", ".", ".."):
            raise LinkError("Invalid repository name")
        ref = _github("https://github.com/" + "/".join(parts))
        return Link(provider, ref.slug, ref.kind, ref.number, ref.base, ref.url.replace("github.com", host, 1), host)
    if provider == "gitlab":
        end = parts.index("-") if "-" in parts else len(parts)
        repo, rest = parts[:end], parts[end + 1:]
    elif provider == "azure":
        if len(parts) < 4 or parts[2] != "_git":
            raise LinkError("Use an Azure DevOps organization/project/_git/repository URL")
        repo, rest = parts[:4], parts[4:]
    elif provider == "bitbucket-server":
        if len(parts) == 3 and parts[0] == "scm":
            parts = ["projects", parts[1], "repos", parts[2]]
        if len(parts) < 4 or parts[0] != "projects" or parts[2] != "repos":
            raise LinkError("Use a Bitbucket projects/PROJECT/repos/repository URL")
        repo, rest = parts[:4], parts[4:]
    elif provider == "git":
        repo, rest = parts, []
    else:
        repo, rest = parts[:2], parts[2:]
    if len(repo) < 2:
        raise LinkError("Missing project or repository")
    slug = _repo_name("/".join(repo))
    if slug.split("/")[-1] in ("", ".", ".."):
        raise LinkError("Invalid repository name")
    kind, number, base = "repo", 0, ""
    if rest and rest[0] in ("src", "tree", "browse"):
        base = "/".join(rest[1:])
    elif len(rest) >= 2 and rest[1].isdigit() and rest[0] in ("pull-requests", "pullrequest", "merge_requests", "pulls", "issues"):
        kind = "issue" if rest[0] == "issues" else "pull"
        number = int(rest[1])
    elif rest:
        raise LinkError("Expected a repository, branch, issue or change request")
    return Link(provider, slug, kind, number, base, "https://" + host + u.path.rstrip("/"), host)


def linked_change(text):
    """A single explicit change link is context only. Never infer permission to publish."""
    found = {}
    for url in re.findall(r"https://[^\s<>\x60]+", text):
        try:
            ref = parse(url.rstrip(".,;:)]}'\""))
        except LinkError:
            continue
        if ref.kind in ("pull", "ci_run"):
            found[ref.key, ref.kind, ref.number] = ref
    if len(found) > 1:
        pulls = [ref for ref in found.values() if ref.kind == "pull"]
        if len(pulls) == 1 and all(ref.key == pulls[0].key for ref in found.values()):
            return pulls[0]
        raise LinkError("Several change requests found. Choose one explicit target.")
    return next(iter(found.values()), None)
