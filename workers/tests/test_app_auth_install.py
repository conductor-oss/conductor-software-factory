import subprocess
import sys
from pathlib import Path

import pytest

from common import app_templates
from common import build_intake


INSTALL = Path(__file__).resolve().parents[2] / "scripts" / "add_app_auth.py"


def test_build_context_uses_the_supplied_product_contract_without_creating_a_brief(tmp_path):
    from common import context_pack

    assert not list(context_pack.product_sources(tmp_path))
    (tmp_path / 'PRD.md').write_text('Agreed requirements')
    assert 'PRD.md' in context_pack.product_sources(tmp_path)
    assert not (tmp_path / 'product/brief.md').exists()


def test_enabling_login_is_repeatable_and_rejects_a_mismatched_stamp(tmp_path):
    django = app_templates.catalog()['webapp-django']
    app_templates.apply(str(tmp_path), django, scaffold=True)
    build_intake.enable_auth(tmp_path, django)
    build_intake.enable_auth(tmp_path, django)
    assert (tmp_path / 'config/urls.py').read_text().count('factory_auth.django_urls') == 1
    assert all((tmp_path / name).is_file() for name in ('auth_config.md','scripts/dex.sh','factory_auth/access.py'))
    with pytest.raises(ValueError, match='webapp-django'):
        build_intake.enable_auth(tmp_path, {'id':'webapp-nextjs'})


def test_all_bundled_templates_have_a_managed_auth_target():
    from common.auth_gateway import supported
    assert all(supported(key) for key in app_templates.catalog())


@pytest.mark.parametrize('key', ['webapp-nextjs', 'webapp-react-springboot', 'webapp-react-go', 'api-rest-flask', 'frontend-react-vite'])
def test_authenticated_http_starters_publish_only_the_gateway(tmp_path, key):
    import yaml
    from common import app_launch
    template = app_templates.catalog()[key]
    app_templates.apply(str(tmp_path), template, scaffold=True)
    build_intake.enable_auth(tmp_path, template)
    assert app_launch.check(str(tmp_path))['ok']
    services = yaml.safe_load((tmp_path / 'docker-compose.yml').read_text())['services']
    assert [name for name, service in services.items() if service.get('ports')] == ['login']
    assert 'dex' not in str(services)
    assert 'OIDC_CLIENT_SECRET' not in str({key: val for key, val in services.items() if key != 'login'})
    build_intake.enable_auth(tmp_path, template)


@pytest.mark.parametrize(
    "template,language",
    [
        ("webapp-react-go", "go"),
        ("webapp-react-springboot", "java"),
        ("webapp-django", "python"),
        ("api-mcp-python", "python"),
        ("webapp-react-fastapi", "python"),
        ("webapp-react-fastify", "typescript"),
    ],
)
def test_install_adds_only_the_backend_library_and_never_overwrites_it(
    tmp_path, template, language
):
    catalog = app_templates.catalog()
    app_templates.apply(str(tmp_path), catalog[template], scaffold=True)
    original = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    install = [sys.executable, str(INSTALL), str(tmp_path)]
    subprocess.run(install, check=True)
    assert app_templates.check(str(tmp_path))["ok"]
    folder = tmp_path / "auth"
    assert {
        str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()
    } == set(catalog["auth-" + language]["layout"])
    assert original == {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file() and folder not in path.parents
    }
    marker = folder / "README.md"
    marker.write_text("local changes")
    assert subprocess.run(install, capture_output=True).returncode != 0
    assert marker.read_text() == "local changes"


def test_client_only_projects_do_not_get_a_confidential_client_secret(tmp_path):
    app_templates.apply(
        str(tmp_path), app_templates.catalog()["frontend-react-vite"], scaffold=True
    )
    result = subprocess.run(
        [sys.executable, str(INSTALL), str(tmp_path), "--language", "typescript"],
        capture_output=True,
    )
    assert result.returncode != 0 and not (tmp_path / "auth").exists()
