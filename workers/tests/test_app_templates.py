"""App templates (common/app_templates.py): every bundled template lays down an app that keeps to it, and the check
names each way an app can leave it."""
import json
import os
import subprocess

import pytest

from common import app_launch, app_templates as T


def _applied(tmp_path, tid, *, scaffold=True):
    work = str(tmp_path / tid)
    os.makedirs(work)
    template = T.resolve(work, tid)
    # The Flutter generator needs the SDK; the layout check of ios/ and android/ is covered by its own test below.
    template = {**template, "generate": []}
    return work, T.apply(work, template, scaffold=scaffold)


def test_there_is_a_template_for_every_app_type():
    assert {r["type"] for r in T.listing()} == set(T.TYPES)


def test_console_starter_runs_from_stdin_without_installing_or_hosting_anything(tmp_path):
    work, _ = _applied(tmp_path, 'library-console')
    assert json.loads(subprocess.check_output(['python3', 'cli.py'], input=b'one two\nthree', cwd=work)) == {'lines':2,'words':3}
    subprocess.run(['sh', 'scripts/check.sh'], cwd=work, check=True)
    assert not any(os.path.exists(os.path.join(work, name)) for name in ('design','Dockerfile','docker-compose.yml','start.sh','.ux-theme'))


def test_build_setup_for_the_generic_starter_does_not_create_a_product_brief(tmp_git_repo, fake_task_input):
    from swarm.tasks import swarm_setup
    result = swarm_setup(fake_task_input(repoPath=str(tmp_git_repo), template='library-console', description='Count words', runId='cli-example-01')).output_data
    assert (result['specs'], result['design'], result['team']) == ('none', 'none', 'solo')
    assert not os.path.exists(os.path.join(result['workdir'], 'product', 'brief.md'))
    subprocess.run(['python3', 'cli.py', 'two words'], cwd=result['workdir'], check=True)


@pytest.mark.parametrize("tid", [t for t in T.ids() if t != "mobile-flutter"])
def test_every_template_lays_down_an_app_that_keeps_to_it(tmp_path, tid):
    work, applied = _applied(tmp_path, tid)
    assert applied["scaffolded"] and applied["added"]
    scaffold = app_launch.check(work)
    assert scaffold["ok"], scaffold["problems"]
    result = T.check(work)
    assert result["applies"] and result["ok"], result["problems"]


def test_launch_files_ship_with_scaffolds_and_can_be_deleted_from_a_project(tmp_path):
    from pathlib import Path
    work, _ = _applied(tmp_path, "webapp-react-fastify")
    for name in ("start.sh", "stop.sh", "scripts/launch.sh", "server/Dockerfile", "web/Dockerfile", "docker-compose.yml"):
        (Path(work) / name).unlink()
    assert T.check(work)["ok"]
    (Path(work) / "server/migrations").rename(Path(work) / "server/sql")
    assert not T.check(work)["ok"]


def test_a_flutter_app_without_its_generated_platform_projects_is_named(tmp_path):
    work, _ = _applied(tmp_path, "mobile-flutter")
    assert app_launch.check(work)["ok"]
    problems = T.check(work)["problems"]
    assert all(any(f"`{d}` is missing" in p for p in problems) for d in ("ios", "android", "web"))
    for d in ("ios", "android", "web"):   # `flutter create --platforms=ios,android,web`: start.sh serves the web build
        os.makedirs(os.path.join(work, d))
    assert T.check(work)["ok"]


def test_every_template_check_runs_a_script_with_no_shell_operator():
    from common import check_execution
    for template in T.catalog().values():
        for c in template["checks"]:
            check_execution.check_argv(c["command"])
            assert os.path.isfile(os.path.join(template["_dir"], "scaffold", "scripts", "check.sh"))


def test_the_check_names_a_forbidden_library_a_missing_folder_a_dropped_check_and_a_stray_colour(tmp_path):
    work, _ = _applied(tmp_path, "webapp-react-fastify")
    pkg_path = os.path.join(work, "server", "package.json")
    pkg = json.load(open(pkg_path))
    pkg["dependencies"]["express"] = "^4.0.0"
    json.dump(pkg, open(pkg_path, "w"))
    os.rename(os.path.join(work, "server", "migrations"), os.path.join(work, "server", "sql"))
    json.dump([], open(os.path.join(work, ".cc", "checks.json"), "w"))
    with open(os.path.join(work, "web", "src", "App.tsx"), "a") as fh:
        fh.write('\nexport const x = <b style={{ color: "#ff0000" }} />;\n')
    problems = "\n".join(T.check(work)["problems"])
    assert "`express` (server/package.json) is forbidden for HTTP server" in problems
    assert "`server/migrations` is missing" in problems
    assert "`template-build-test` must stay in .cc/checks.json" in problems
    assert "#ff0000" in problems


def test_a_template_is_refused_for_code_that_already_exists(tmp_path):
    """The operator's rule (2026-11-25): a template is chosen only when a project starts."""
    work = str(tmp_path / "existing")
    os.makedirs(work)
    with open(os.path.join(work, "index.js"), "w") as fh:
        fh.write("console.log('mine')\n")
    with pytest.raises(ValueError, match="only when a project starts"):
        T.apply(work, T.resolve(work, "webapp-react-fastify"), scaffold=True)
    assert open(os.path.join(work, "index.js")).read() == "console.log('mine')\n"
    assert not os.path.exists(os.path.join(work, ".app-template"))


def test_an_app_built_on_a_template_keeps_it_on_every_later_run(tmp_path):
    work, _ = _applied(tmp_path, "library-python")
    assert T.refusal(work, "library-python") == ""
    assert "built on the template `library-python`" in T.refusal(work, "website-vite")


def test_a_product_run_writes_the_rules_and_design_but_no_scaffold(tmp_path):
    work, applied = _applied(tmp_path, "webapp-react-fastify", scaffold=False)
    assert not applied["scaffolded"]
    assert os.path.isfile(os.path.join(work, ".ux-theme", "web", "tokens.css"))
    assert not os.path.exists(os.path.join(work, "package.json"))
    assert not T.has_code(work), "a product hand-over still gets the scaffold in the build after it"


def test_the_template_stays_chosen_and_its_rules_are_one_agents_section(tmp_path):
    work, _ = _applied(tmp_path, "library-python")
    T.apply(work, T.resolve(work, ""), scaffold=True)
    assert T.resolve(work, None)["id"] == "library-python"
    text = open(os.path.join(work, "AGENTS.md")).read()
    assert text.count("app-template:begin") == 1 and "MUST keep to it" in text
    assert open(os.path.join(work, "CLAUDE.md")).read() == "@AGENTS.md\n"


def test_an_unknown_template_stops_the_run_instead_of_keeping_to_nothing(tmp_path):
    with pytest.raises(ValueError, match="no app template 'nope'"):
        T.resolve(str(tmp_path), "nope")


def test_an_enterprise_template_of_the_same_id_replaces_the_bundled_one(tmp_path, monkeypatch):
    folder = tmp_path / "ours" / "library-python"
    folder.mkdir(parents=True)
    (folder / "template.json").write_text(json.dumps({"id": "library-python", "name": "Ours", "type": "library",
                                                      "checks": [], "layout": {}}))
    monkeypatch.setenv("APP_TEMPLATES_DIRS", str(tmp_path / "ours"))
    assert T.catalog()["library-python"]["name"] == "Ours"


def test_python_dependencies_are_read_from_the_pyproject_lists_only(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "requests"\ndependencies = ["httpx>=0.27", "mcp[cli]<2"]\n'
                                             '[dependency-groups]\ndev = ["pytest>=8"]\n'
                                             '[build-system]\nrequires = ["hatchling"]\n')
    assert set(T.dependencies(str(tmp_path))) == {"httpx", "mcp", "pytest", "hatchling"}


def test_a_library_may_rename_its_package_and_still_keep_the_layout(tmp_path):
    """Run 02b0f7d2 renamed `mylib` to `isodur` as the template's rules say, and the layout check, naming `src/mylib`,
    then failed the delivery."""
    work, _ = _applied(tmp_path, "library-python")
    os.rename(os.path.join(work, "src", "mylib"), os.path.join(work, "src", "isodur"))
    assert T.check(work)["ok"]
    os.remove(os.path.join(work, "src", "isodur", "py.typed"))
    assert any("`src/*/py.typed` is missing" in p for p in T.check(work)["problems"])


def test_a_renamed_module_leaves_the_bytes_of_generated_protobuf_descriptors_alone():
    """protoc-gen-go embeds the module path in its raw descriptors as length-prefixed bytes: rewritten there, the
    renamed api-grpc-go panicked at init in filedesc.unmarshalSeed (2026-12-04). Its imports are still renamed."""
    gen = ('// Code generated by protoc-gen-go. DO NOT EDIT.\npackage v1\nimport (\n\tx "example.com/app/internal/x"\n)\n'
           'var raw = "\\x15example.com/app/gen/v1"\n')
    out = T._rename_module(gen, "example.com/app", "my-app")
    assert '"my-app/internal/x"' in out and "example.com/app/gen/v1" in out
    assert T._rename_module('import "example.com/app/x"\n', "example.com/app", "my-app") == 'import "my-app/x"\n'


@pytest.mark.parametrize("pom", ["api-rest-springboot/scaffold/pom.xml", "webapp-react-springboot/scaffold/api/pom.xml"])
def test_a_java_template_loads_mockito_as_an_agent_when_its_tests_start(pom):
    """Mockito attaching itself while the tests run writes into the OS temporary folder, which an agent's sandbox
    refuses: every test with a mock failed with "Could not self-attach to current VM" (six runs on record; proof on
    bookshelf, 2026-12-04: 6 errors of 53, then none)."""
    text = open(os.path.join(T.BUNDLED, pom), encoding="utf-8").read()
    assert "<goal>properties</goal>" in text and "-javaagent:${org.mockito:mockito-core:jar}" in text
    assert "EnableDynamicAgentLoading" not in text


def test_only_requested_container_work_needs_docker_on_the_host(tmp_path, fake_task_input, monkeypatch):
    from common import stacks
    from swarm.approval import swarm_host_check

    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    probed = []
    monkeypatch.setattr(stacks, "missing_tools", lambda packs, work="": probed.append(packs) or [])
    for declared in ([], ["docker"]):
        result = swarm_host_check(fake_task_input(workdir=str(tmp_path), planStacks=declared)).output_data
        assert "docker" in result["stacks"]
    assert probed == [[], ["docker"]]
