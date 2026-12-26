"""Repository APIs for explicitly selected hosts. Git credentials stay with native Git."""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote

import httpx

from . import links
from .worker_policy import policy


def _part(value):
    return quote(str(value), safe="")


def _bucket(status):
    status = str(status).lower()
    for bucket, known in {
        "pass": {"success", "successful", "succeeded", "passed"},
        "fail": {"failed", "failure", "error", "timed_out", "action_required", "stopped"},
        "cancel": {"cancelled", "canceled"},
        "skipping": {"skipped", "notapplicable", "neutral"},
        "pending": {"queued", "inprogress", "in_progress", "pending", "running", "created",
                    "waiting_for_resource", "preparing", "scheduled", "manual", "paused"},
    }.items():
        if status in known:
            return bucket
    return "unknown"


class Project:
    def __init__(self, target):
        host, slug = target["host"], target["slug"]
        ref = links.parse(f"https://{host}/{slug}")
        if (ref.host, ref.provider, ref.slug, ref.kind) != (host, target["provider"], slug, "repo"):
            raise links.LinkError("Repository identity mismatch")
        self.kind, self.host, self.slug = ref.provider, host, slug
        self.web = f"https://{host}/{slug}"
        self.clone = self.web + ("" if self.kind == "azure" else ".git")
        root = "https://" + host
        self.api = root + "/api/v1/repos/" + slug
        if self.kind == "gitlab":
            self.api = root + "/api/v4/projects/" + _part(slug)
        elif self.kind == "bitbucket":
            self.api = "https://api.bitbucket.org/2.0/repositories/" + slug
        elif self.kind == "azure":
            org, project, _, repo = slug.split("/")
            self.api = f"{root}/{org}/{project}/_apis/git/repositories/{repo}"
        elif self.kind == "bitbucket-server":
            _, project, _, repo = slug.split("/")
            self.api = f"{root}/rest/api/latest/{slug}"
            self.clone = f"{root}/scm/{project}/{repo}.git"
        elif self.kind == "github":
            self.api = root + "/api/v3/repos/" + slug

    def _token(self, method):
        if self.kind == "git" or not policy.use_host_credentials:
            raise links.LinkError("No provider API for this execution profile")
        config = json.loads(os.getenv("CSF_GIT_CREDENTIALS") or "{}").get(self.host, {})
        name = config.get("read" if method == "GET" else "write")
        token = os.getenv(name) if name else None
        if (name or method != "GET") and not token:
            raise links.LinkError(f"Missing {self.host} credential for this operation")
        return token

    def require_writer(self):
        # Check the write identity before publishing a branch that needs a new change request.
        self._token("POST")

    def _request(self, path="", *, method="GET", **kwargs):
        token = self._token(method)
        headers = {"Authorization": "Bearer " + token} if token else {}
        if self.kind == "azure":
            kwargs.setdefault("params", {})["api-version"] = "7.1"
        response = httpx.request(method, self.api + path, headers=headers, follow_redirects=False, **kwargs)
        if not response.is_success:
            raise links.LinkError(f"{self.host} {method} {path} returned HTTP {response.status_code}")
        return response

    def _get(self, path="", **params):
        return self._request(path, params=params).json()

    def _pages(self, path, **params):
        # Only copy the pagination parameter. A response URL cannot choose a credential destination.
        page = 1
        while True:
            q = {"page": page, "per_page": 100, **params}
            if self.kind == "bitbucket":
                q = {"page": page, "pagelen": 100, **params}
            resp = self._request(path, params=q)
            data = resp.json()
            if isinstance(data, dict):
                yield from data["values"]
                if not data.get("next"):
                    break
            else:
                yield from data
                if not resp.headers.get("x-next-page") and "next" not in resp.links and len(data) < 100:
                    break
                if not data:
                    break
            page += 1

    def default(self):
        if self.kind == "git":
            return ""
        info = self._get()
        if self.kind == "bitbucket-server":
            return self._get("/branches/default")["displayId"]
        if self.kind == "bitbucket":
            return info["mainbranch"]["name"]
        return (info.get("default_branch") or info["defaultBranch"]).removeprefix("refs/heads/")

    def pull(self, n):
        if self.kind == "gitlab":
            prefix = f"/merge_requests/{int(n)}"
            d = self._get(prefix)
            if d.get("source_project_id") != d.get("target_project_id"):
                raise links.LinkError("A fork needs separate source project authorization")
            head, base, sha = d["source_branch"], d["target_branch"], d["sha"]
            draft, url = d["draft"], d["web_url"]
        elif self.kind == "bitbucket":
            d = self._get(f"/pullrequests/{int(n)}")
            src, dest = d["source"], d["destination"]
            if not src.get("repository") or not dest.get("repository"):
                raise links.LinkError("Change request repository is no longer available")
            if src["repository"]["uuid"] != dest["repository"]["uuid"]:
                raise links.LinkError("A fork needs separate source repository authorization")
            head, base, sha = src["branch"]["name"], dest["branch"]["name"], src["commit"]["hash"]
            draft, url = d.get("draft", False), d["links"]["html"]["href"]
        elif self.kind == "azure":
            d = self._get(f"/pullrequests/{int(n)}")
            if d.get("forkSource"):
                raise links.LinkError("A fork needs separate source repository authorization")
            head, base = (d[k+"RefName"].removeprefix("refs/heads/") for k in ("source", "target"))
            sha, draft, url = d["lastMergeSourceCommit"]["commitId"], d["isDraft"], f"{self.web}/pullrequest/{n}"
        elif self.kind == "bitbucket-server":
            d = self._get(f"/pull-requests/{int(n)}")
            a, b = d["fromRef"], d["toRef"]
            if a["repository"]["id"] != b["repository"]["id"]:
                raise links.LinkError("Cross-repository change requests need separate authorization")
            head, base, sha = a["displayId"], b["displayId"], a["latestCommit"]
            draft, url = d.get("draft", False), f"{self.web}/pull-requests/{n}"
        else:
            d = self._get(f"/pulls/{int(n)}")
            if d["head"]["repo"]["id"] != d["base"]["repo"]["id"]:
                raise links.LinkError("Cross-repository change requests need separate authorization")
            head, base, sha = d["head"]["ref"], d["base"]["ref"], d["head"]["sha"]
            draft, url = d.get("draft", False), d["html_url"]
        if str(d.get("state", d.get("status"))).lower() not in ("open", "opened", "active"):
            raise links.LinkError("Change request is no longer open")
        ref = links.parse(url)
        if ref.kind != "pull" or ref.number != int(n) or ref.key != links.parse(self.web).key:
            raise links.LinkError("Change request is for another repository")
        return {"head": head, "base": base, "headSha": sha, "headRepo": self.slug, "number": int(n),
                "url": url, "title": d["title"], "draft": draft, "body": d.get("description") or d.get("body") or "",
                "pipeline": d.get("head_pipeline") or {},
                **({"targetProject": d["target_project_id"]} if self.kind == "gitlab" else {})}

    def discussion(self, n, *, issue=False):
        if self.kind == "gitlab":
            path = f"/{'issues' if issue else 'merge_requests'}/{int(n)}/notes"
            return "\n".join(str(r.get("body") or "") for r in self._pages(path) if not r.get("system"))
        if self.kind == "bitbucket":
            path = f"/{'issues' if issue else 'pullrequests'}/{int(n)}/comments"
            return "\n".join(r.get("content", {}).get("raw", "") for r in self._pages(path))
        if self.kind == "azure":
            return "\n".join(c.get("content", "") for t in self._get(f"/pullrequests/{int(n)}/threads")["value"]
                             for c in t["comments"])
        if self.kind == "bitbucket-server":
            return "\n".join(t.get("comment", {}).get("text", "") for t in
                             self._get(f"/pull-requests/{int(n)}/activities")["values"])
        return "\n".join(c.get("body", "") for c in self._pages(f"/issues/{int(n)}/comments"))

    def issue(self, n, url):
        if self.kind in ("git", "azure", "bitbucket-server"):
            raise links.LinkError("This provider needs a linked repository and an explicit work description")
        d = self._get(f"/issues/{int(n)}")
        if str(d.get("state", "")).lower() in ("closed", "resolved", "merged"):
            raise links.LinkError("This issue is closed")
        return {"number": n, "url": url, "title": d["title"],
                "body": d.get("description") or d.get("body") or (d.get("content") or {}).get("raw")}

    def _merged_result(self, pr):
        # A GitLab merged-results pipeline tests a temporary commit. Its second parent
        # must be this exact source revision, even if the pipeline is still green.
        pipeline = pr["pipeline"]
        sha = pipeline.get("sha") or ""
        if not (re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha)
                and pipeline.get("source") == "merge_request_event"
                and pipeline.get("ref") == f"refs/merge-requests/{int(pr['number'])}/merge"
                and pr.get("targetProject") and pipeline.get("project_id") == pr["targetProject"]):
            return False
        commit = self._get("/repository/commits/" + sha)
        parents = commit.get("parent_ids") or []
        return commit.get("id") == sha and len(parents) == 2 and parents[1] == pr["headSha"]

    def checks(self, pr):
        n, sha = pr["number"], pr["headSha"]
        if self.kind == "gitlab":
            pipeline = pr["pipeline"]
            if not pipeline:
                return []
            if pipeline.get("sha") != sha and not self._merged_result(pr):
                raise links.LinkError("Cannot bind GitLab pipeline to the change request head")
            jobpath = f"/pipelines/{int(pipeline['id'])}/jobs"
            rows = [{"name": "pipeline", "bucket": _bucket(pipeline["status"]), "link": pipeline["web_url"]}]
            for job in self._pages(jobpath):
                if job.get("allow_failure"):
                    continue
                rows.append({"name": job["name"], "bucket": _bucket(job["status"]), "link": job["web_url"],
                             "trace": f"/jobs/{int(job['id'])}/trace"})
            return rows
        if self.kind == "bitbucket":
            return [{"name": d.get("name") or d["key"], "bucket": _bucket(d["state"]), "link": d.get("url", "")}
                    for d in self._pages(f"/commit/{_part(sha)}/statuses")]
        if self.kind == "azure":
            return [{"name": d["context"]["name"], "bucket": _bucket(d["state"]), "link": d.get("targetUrl", "")}
                    for d in self._get(f"/commits/{_part(sha)}/statuses")["value"]]
        if self.kind == "bitbucket-server":
            page = self._get(f"/commits/{_part(sha)}/builds")
            if not page.get("isLastPage", True):
                raise links.LinkError("Incomplete build status page")
            return [{"name": d["key"], "bucket": _bucket(d["state"]), "link": d["url"]} for d in page["values"]]
        statuses = self._get(f"/commits/{_part(sha)}/status")
        if statuses.get("total_count", len(statuses["statuses"])) != len(statuses["statuses"]):
            raise links.LinkError("Incomplete commit status page")
        rows = [{"name": s["context"], "bucket": _bucket(s["state"]), "link": s.get("target_url", "")}
                for s in statuses["statuses"]]
        if self.kind == "github":
            checks = self._get(f"/commits/{_part(sha)}/check-runs", per_page=100)
            if len(checks["check_runs"]) != checks["total_count"]:
                raise links.LinkError("Incomplete check run page")
            rows.extend({"name": r["name"], "bucket": _bucket(r.get("conclusion") or r["status"]),
                         "link": r.get("html_url")} for r in checks["check_runs"])
        return rows

    def failures(self, checks, sha):
        failed = [c for c in checks if c["bucket"] in {"fail", "cancel"}]
        logs = []
        for c in failed:
            logs.append(f"{c['name']}: {c['link']}")
            if c.get("trace"):
                logs.append(self._request(c["trace"]).text[-6000:])
        if failed and self.kind == "bitbucket":
            for pipeline in self._pages("/pipelines/", **{"target.commit.hash": sha, "sort": "-created_on"}):
                if pipeline["target"]["commit"]["hash"] != sha:
                    continue
                path = "/pipelines/" + _part(pipeline["uuid"]) + "/steps/"
                for step in self._pages(path):
                    if step["state"].get("result", {}).get("name") == "FAILED":
                        logs.append(self._request(path + _part(step["uuid"]) + "/log").text[-6000:])
                break
        return failed, "\n".join(logs)[:16000]

    def create(self, branch, base, title, body):
        """Reuse an open request for the same source and destination on retries."""
        if self.kind == "gitlab":
            path, src, dst = "/merge_requests", "source_branch", "target_branch"
            existing = self._pages(path, state="opened", source_branch=branch, target_branch=base)
            data = {src: branch, dst: base, "title": "Draft: " + title, "description": body}
            fields = ("iid", "web_url")
        elif self.kind == "bitbucket":
            path = "/pullrequests"
            existing = (p for p in self._pages(path, state="OPEN") if p["source"]["branch"]["name"] == branch
                        and p["destination"]["branch"]["name"] == base
                        and p["source"]["repository"]["uuid"] == p["destination"]["repository"]["uuid"])
            data = {"source": {"branch": {"name": branch}}, "destination": {"branch": {"name": base}},
                    "title": title, "description": body, "draft": True}
            fields = ("id", "")
        elif self.kind in ("github", "gitea", "forgejo"):
            path = "/pulls"
            existing = (p for p in self._pages(path, state="open") if p["head"]["ref"] == branch
                        and p["base"]["ref"] == base and p["head"]["repo"]["id"] == p["base"]["repo"]["id"])
            data = {"head": branch, "base": base, "title": title, "body": body, "draft": True}
            fields = ("number", "html_url")
        else:
            raise links.LinkError("This provider currently supports updating an existing request or publishing a branch")
        item = next(existing, None)
        created = not item
        if created:
            item = self._request(path, method="POST", json=data).json()
        number, key = fields
        return {"number": item[number], "url": item[key] if key else item["links"]["html"]["href"], "created": created}

    def mark_ready(self, pr):
        n = int(pr["number"])
        if self.kind == "gitlab":
            import re
            title = re.sub(r"^(?:Draft:|\[Draft\]|\(Draft\))\s*", "", pr["title"], flags=re.I)
            self._request(f"/merge_requests/{n}", method="PUT", json={"title": title})
        elif self.kind == "bitbucket":
            self._request(f"/pullrequests/{n}", method="PUT", json={"draft": False, "title": pr["title"]})
        elif self.kind == "azure":
            self._request(f"/pullrequests/{n}", method="PATCH", json={"isDraft": False})
        else:
            raise links.LinkError("Mark the draft ready on its provider before resuming this run")
        if self.pull(n)["draft"]:
            raise links.LinkError("Provider did not confirm readiness")
