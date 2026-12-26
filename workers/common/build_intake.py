"""Install optional authentication before build planning."""
import shutil
from pathlib import Path

from common import app_templates


def enable_auth(work, template):
    root = Path(work)
    assets = Path(app_templates.BUNDLED) / '_auth'
    from common import auth_gateway
    stamped = app_templates.in_tree(str(root)).get('id')
    if not template or not stamped or stamped != template['id']:
        raise ValueError(f'Managed sign-in needs a matching app template (checkout: {stamped or "unstamped"}).')
    marker = root / '.app-template/oidc-enabled'
    if marker.is_symlink() or not marker.resolve().is_relative_to(root.resolve()):
        raise ValueError('Invalid auth marker location')
    if marker.is_file():
        return
    if not auth_gateway.supported(stamped):
        raise ValueError(f'{stamped} does not have a supported HTTP sign-in entry point.')
    if stamped != 'webapp-django':
        auth_gateway.install(root, stamped)
        marker.touch()
        return
    library = Path(app_templates.BUNDLED) / 'auth-python/scaffold/src/factory_auth'
    edits = {}
    def replace(name, old, new):
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'Cannot edit external file {name}')
        text = edits[path] if path in edits else path.read_text()
        if text.count(old) != 1:
            raise ValueError(f'Cannot safely integrate authentication in {name}')
        edits[path] = text.replace(old, new)
    replace('config/urls.py', 'from django.urls import include, path', 'from django.urls import include, path\nfrom django.views.generic import TemplateView')
    replace('config/urls.py', 'urlpatterns = [', 'urlpatterns = [\n    path("auth/welcome", TemplateView.as_view(template_name="sign_in.html")),\n    path("auth/", include("factory_auth.django_urls")),')
    replace('config/settings/base.py', '    "django.middleware.common.CommonMiddleware",',
            '    "factory_auth.access.RequireLogin",\n    "django.middleware.common.CommonMiddleware",')
    replace('pyproject.toml', 'dependencies = [', 'dependencies = [\n    "PyJWT[crypto]>=2.15,<3",\n    "oauthlib>=3.3.1,<4",')
    replace('start.sh', '\nlaunch_env\n', '\nlaunch_env\nexport DEX_PORT="${DEX_PORT:-18956}"\n. scripts/dex.sh\nauth_start\n')
    replace('start.sh', 'launch_running web || launch_port', '.venv/bin/python manage.py collectstatic --noinput --verbosity 0\n\nlaunch_running web || launch_port')
    replace('pyproject.toml', 'extend-exclude = [', 'extend-exclude = ["factory_auth", ')
    replace('templates/base.html', '    </header>', '''      {% if request.session.factory_identity %}<form method="post" action="/auth/logout">{% csrf_token %}<button class="ui-button" type="submit">Sign out</button></form>{% endif %}
    </header>''')
    replace('tests/test_views.py', 'from tests.conftest import RecordingWorkflows', 'from tests.conftest import RecordingWorkflows\nfrom tests.signed_in import signed_in')
    replace('tests/test_views.py', 'pytestmark = pytest.mark.django_db', '''pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def authenticated_page_clients(client: Client, admin_client: Client) -> None:
    signed_in(client)
    signed_in(admin_client)''')
    replace('tests/test_views.py', 'Client(enforce_csrf_checks=True).post', 'signed_in(Client(enforce_csrf_checks=True)).post')
    replace('tests/test_views.py', 'Client().get(', 'signed_in(Client()).get(')
    replace('.env.example', 'WEB_PORT=18120', 'WEB_PORT=18120\nDEX_PORT=18956')
    replace('start.sh', '"http://127.0.0.1:$WEB_PORT/"', '"${AUTH_READY_URL:-http://127.0.0.1:$WEB_PORT/healthz}"')
    replace('stop.sh', '\nlaunch_env\n', '\nlaunch_env\n. scripts/dex.sh\nauth_stop\n')
    targets = {'scripts/dex.sh': 'dex.sh', 'scripts/dex-user.sh': 'dex-user.sh', 'auth_config.md': 'auth_config.md',
               'templates/sign_in.html': 'sign_in.html', 'tests/signed_in.py': 'signed_in.py', 'tests/test_login_required.py': 'login_contract.py'}
    for name in ('factory_auth', *targets, '.app-template/oidc-enabled'):
        dest = root / name
        if dest.exists() or dest.is_symlink() or not dest.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'Cannot safely install authentication at {name}')
    shutil.copytree(library, root / 'factory_auth', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copy2(assets / 'access.py', root / 'factory_auth/access.py')
    for name, source in targets.items():
        shutil.copy2(assets / source, root / name)
    for path, text in edits.items():
        path.write_text(text)
    marker.touch()
