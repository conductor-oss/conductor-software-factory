import io
import json
from email.message import Message
from urllib.error import HTTPError

import pytest

from common import git, github_attachments as uploads, linked_context

FILE = "https://github.com/user-attachments/files/10001/issues.md"
ASSET = "https://github.com/user-attachments/assets/00000000-0000-4000-8000-000000000001"


def test_uploads_in_markdown_html_and_signed_image_links_are_deduplicated_before_link_limits():
    signed = "https://private-user-images.githubusercontent.com/1/2-00000000-0000-4000-8000-000000000001.png?jwt=fixture"
    bodies = [" ".join(f"https://example.com/{n}" for n in range(12)), f"[log]({FILE})", f'<img src="{signed}">', ASSET, FILE]
    assert uploads.references(bodies) == [FILE, ASSET]
    assert linked_context.extract_urls(bodies[1:]) == ([], [])


class Response(io.BytesIO):
    def __init__(self, data, name, length=None):
        super().__init__(data)
        self.headers = Message()
        self.headers["Content-Disposition"] = f'attachment; filename="{name}"'
        self.headers["Content-Length"] = str(len(data) if length is None else length)


def test_binary_uploads_arrive_intact_and_partial_and_oversized_files_are_reported(tmp_git_repo, monkeypatch):
    data = bytes(range(256))
    second, third = (FILE.replace("10001", i) for i in ("501", "502"))
    bodies = {FILE: Response(data, "../report.zip"), second: Response(b"x", "short.txt", 2),
              third: Response(data*2, "large.zip")}
    monkeypatch.setattr(uploads, "_open", lambda _, url, credential: bodies[url])
    monkeypatch.setattr(uploads, "MAX_FILE", len(data))
    rows = uploads.materialize(str(tmp_git_repo), {"repo": "o/r", "urls": [FILE, second, FILE, third]})
    assert len(rows) == 3
    assert rows[0]["bytes"] == len(data)
    assert (tmp_git_repo / rows[0]["path"]).read_bytes() == data
    assert rows[0]["path"].endswith("-report.zip")
    assert rows[1]["error"] == "incomplete attachment download"
    assert "size limit" in rows[2]["error"]
    assert json.loads((tmp_git_repo / uploads.FOLDER / "index.json").read_text()) == rows
    assert len(list((tmp_git_repo / uploads.FOLDER).iterdir())) == 2
    git.stage_all(str(tmp_git_repo))
    assert not git.git(str(tmp_git_repo), "ls-files", "--", uploads.FOLDER).stdout


def test_only_anonymous_requests_reach_the_public_download_path(tmp_git_repo, monkeypatch):
    def missing(opener, url, credential):
        assert not credential()
        raise HTTPError(url, 404, "Not Found", {}, None)
    from common.worker_policy import policy
    monkeypatch.setattr(policy, "use_host_credentials", False)
    monkeypatch.setattr(uploads, "_open", missing)
    rows = uploads.materialize(str(tmp_git_repo), {"repo": "o/r", "urls": [FILE]})
    assert rows == [{"url": FILE, "error": "GitHub returned HTTP 404"}]


def test_credentials_are_sent_only_to_the_private_upload_origin_and_dropped_on_redirect():
    requests = []
    class Opener:
        def open(self, request):
            requests.append(request.get_header("Authorization"))
            if len(requests) == 1:
                raise HTTPError(request.full_url, 404, "Not Found", {}, None)
            dest = "https://objects.githubusercontent.com/test"
            redirected = uploads._AssetRedirect().redirect_request(request, None, 302, "", {}, dest)
            assert redirected.get_header("Authorization") is None
            with pytest.raises(ValueError):
                uploads._AssetRedirect().redirect_request(request, None, 302, "", {}, "https://example.com/")
            return Response(b"authorized", "test")
    with uploads._open(Opener(), FILE, lambda: "fixture") as received:
        assert received.read() == b"authorized"
    assert requests == [None, "Bearer fixture"]


def test_a_repository_cannot_redirect_download_writes_out_of_the_checkout(tmp_git_repo, tmp_path):
    (tmp_git_repo / ".cc-cache").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="controls the attachment storage path"):
        uploads.materialize(str(tmp_git_repo), {"repo": "o/r", "urls": [FILE]})
    assert not (tmp_path / "github-attachments").exists()
