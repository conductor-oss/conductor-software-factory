from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from common import jvm_profile


def test_private_gradle_reads_native_settings_and_shares_only_the_runs_caches(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "worker"))
    monkeypatch.setenv("WORKER_DOMAINS", "on")
    monkeypatch.setenv("WORKER_DRAIN_SHARED", "off")
    profile = tmp_path / "custom profile"
    monkeypatch.setenv("GRADLE_USER_HOME", str(profile))
    profile.mkdir()
    credentials = profile / "gradle.properties"
    credentials.write_text("example.key=first")
    (profile / "init.d").mkdir()
    tree = tmp_path / "project"
    with ThreadPoolExecutor(4) as pool:
        homes = set(pool.map(jvm_profile.gradle_home, [str(tree)] * 4))
    home = Path(homes.pop())
    assert not homes and not home.is_relative_to(tree)
    assert (home / "gradle.properties").samefile(credentials)
    assert (home / "init.d").samefile(profile / "init.d")
    assert (home / "caches").resolve() == tree / ".cc-cache/gradle/caches"
    credentials.write_text("example.key=rotated")
    assert (home / "gradle.properties").read_text() == "example.key=rotated"
    assert not any(p.is_symlink() or p.is_file() for p in tree.rglob("*"))
    assert "-Duser.home=" not in jvm_profile.maven_options(str(tree))


@pytest.mark.parametrize("domains,drain", [("off", "off"), ("on", "on")])
def test_shared_workers_use_isolated_jvm_homes(tmp_path, monkeypatch, domains, drain):
    monkeypatch.setenv("WORKER_DOMAINS", domains)
    monkeypatch.setenv("WORKER_DRAIN_SHARED", drain)
    monkeypatch.delenv("MAVEN_OPTS", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    profile = tmp_path / ".gradle"
    profile.mkdir()
    (profile / "gradle.properties").write_text("example.key=private")
    tree = tmp_path / "run"
    assert Path(jvm_profile.gradle_home(str(tree))) == tree / ".cc-cache/gradle"
    assert f"-Duser.home={tree}/.cc-cache/maven-home" in jvm_profile.maven_options(str(tree))
