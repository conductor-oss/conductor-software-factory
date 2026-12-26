"""Install a single confidential OIDC ingress in front of a generated HTTP application."""
import hashlib
import json
import re
import shutil
from pathlib import Path

from common import app_templates


SINGLE = {'frontend-react-vite': ('web', 18160), 'website-vite': ('web', 18170),
          'api-rest-fastapi': ('api', 18100), 'api-rest-flask': ('api', 18110),
          'api-mcp-python': ('mcp', 18130), 'agent-harness-conductor': ('agent', 18160),
          'mobile-flutter': ('web', 18150), 'data-pipeline-python': ('status', 18140),
          'ml-pipeline-python': ('status', 18150)}
COMPOSE = {'webapp-nextjs', 'webapp-nuxt', 'webapp-sveltekit', 'webapp-react-fastapi',
           'webapp-react-fastify', 'webapp-react-go', 'webapp-react-springboot',
           'api-rest-go', 'api-rest-springboot', 'api-rest-fastify', 'api-rest-nestjs',
           'api-grpc-go', 'distributed-go'}
LIBRARIES = {'library-python': 'python', 'library-console': 'python', 'library-typescript': 'typescript',
             **{'auth-' + lang: lang for lang in ('go', 'java', 'python', 'typescript')}}


def supported(template_id):
    return template_id == 'webapp-django' or template_id in SINGLE or template_id in COMPOSE or template_id in LIBRARIES


def install(root, template_id):
    import yaml

    assets = Path(app_templates.BUNDLED) / '_auth'
    if template_id in LIBRARIES:
        guide = root / 'auth_config.md'
        if guide.exists() or guide.is_symlink():
            raise ValueError('Cannot replace existing auth_config.md')
        sdk = assets.parent / ('auth-' + LIBRARIES[template_id]) / 'scaffold'
        if not template_id.startswith('auth-'):
            if (root / 'auth').exists() or (root / 'auth').is_symlink():
                raise ValueError('Cannot replace existing auth library')
            for name in json.loads((sdk.parent / 'template.json').read_text())['layout']:
                target = root / 'auth' / name
                target.parent.mkdir(exist_ok=True, parents=True)
                shutil.copy2(sdk / name, target)
        guide.write_text('# Authentication in the consuming application\n\nThis target is a library, not a running service. The host application owns its callback URL, secrets and session.\n\n' + (sdk / 'README.md').read_text())
        return
    source = assets.parent / template_id / 'scaffold'
    compose = 'docker-compose.yml'
    if (root / '.env.example').is_symlink():
        raise ValueError('Cannot edit an external environment example')
    for name in (compose, 'start.sh', 'stop.sh'):
        path = root / name
        baseline = source / name
        if path.is_symlink() or (path.exists() != baseline.exists()) or (path.exists() and path.read_bytes() != baseline.read_bytes()):
            raise ValueError(f'Cannot replace customized {name} with managed sign-in')
    for name in ('compose.dex.yml', 'auth_config.md', 'scripts/auth-gateway.sh', 'scripts/dex-user.sh'):
        path = root / name
        if path.exists() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'Cannot safely install authentication at {name}')
    if template_id in SINGLE:
        part, port = SINGLE[template_id]
        variable = part.upper() + '_PORT'
        spec = {'services': {part: {'build': '.'}}}
    else:
        spec = yaml.safe_load((source / compose).read_text())
        part = 'n1' if template_id == 'distributed-go' else 'web' if 'web' in spec['services'] else 'api'
        binding = spec['services'][part]['ports'][-1]
        variable, default, internal = re.fullmatch(r'\$\{(\w+):-([0-9]+)\}:([0-9]+)', binding).groups()
        port = int(default)
    services = spec['services']
    upstream = port if template_id in SINGLE else int(internal)
    example = (root / '.env.example').read_text()
    has_database = re.search(r'^DATABASE_URL=', example, re.M)
    for name, service in services.items():
        service.pop('ports', None)
        if name in ('postgres', 'db'):
            service['profiles'] = ['postgres']
            continue
        env = service.setdefault('environment', {})
        if 'DATABASE_URL' in env or has_database:
            if name != 'web' or 'api' not in services:
                env.update(DATABASE_URL='${DATABASE_URL:-}', DATA_DIR='/data')
                service.setdefault('volumes', []).append('${DATA_DIR:-./.run/data}:/data')
                service['user'] = '${APP_UID:-10001}:${APP_GID:-10001}'
        if 'ORIGIN' in env:
            env['ORIGIN'] = '${APP_ORIGIN:?set APP_ORIGIN}'
        for db in ('postgres', 'db'):
            service.get('depends_on', {}).pop(db, None)
        env.setdefault('CONDUCTOR_SERVER_URL', '${CONDUCTOR_SERVER_URL:-}')
    services['login'] = {
        'image': 'quay.io/oauth2-proxy/oauth2-proxy:v7.15.6', 'depends_on': [part],
        'ports': [f'127.0.0.1:${{{variable}:-{port}}}:4180'],
        'command': ['--provider=oidc', '--http-address=0.0.0.0:4180', f'--upstream=http://{part}:{upstream}/',
                    '--proxy-prefix=/auth', '--email-domain=*', '--scope=openid profile email',
                    '--code-challenge-method=S256', '--insecure-oidc-skip-nonce=false', '--pass-basic-auth=false',
                    '--skip-provider-button=true', '--approval-prompt=auto', '--cookie-samesite=lax', '--request-logging=false',
                    '--api-route=^/api(/|$)'],
        'environment': {'OAUTH2_PROXY_OIDC_ISSUER_URL': '${OIDC_ISSUER:?set OIDC_ISSUER}',
                        'OAUTH2_PROXY_REDIRECT_URL': '${APP_ORIGIN:?set APP_ORIGIN}/auth/callback',
                        'OAUTH2_PROXY_CLIENT_ID': '${OIDC_CLIENT_ID:?set OIDC_CLIENT_ID}',
                        'OAUTH2_PROXY_CLIENT_SECRET': '${OIDC_CLIENT_SECRET:?set OIDC_CLIENT_SECRET}',
                        'OAUTH2_PROXY_COOKIE_NAME': '${AUTH_COOKIE_NAME:-_factory_session}',
                        'OAUTH2_PROXY_COOKIE_SECRET': '${AUTH_COOKIE_SECRET:?set AUTH_COOKIE_SECRET}'}}
    extra_files = {}
    def edit(name, old, new):
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or path.read_text().count(old) != 1:
            raise ValueError(f'Cannot safely integrate sign-in in {name}')
        extra_files[name] = path.read_text().replace(old, new)

    extra_doc = ''
    landing = '/' if part in ('web', 'status') else '/healthz'
    if 'springboot' in template_id and part == 'api':
        landing = '/actuator/health'
    if template_id == 'api-grpc-go':
        edit('cmd/server/main.go', 'grpc.ChainUnaryInterceptor(logCalls(log))',
             'grpc.ChainUnaryInterceptor(authorizeUnary, logCalls(log)), grpc.ChainStreamInterceptor(authorizeStream)')
        extra_files['cmd/server/login.go'] = (assets / 'grpc_login.go').read_text()
        services[part]['ports'] = ['127.0.0.1:${GRPC_PORT:-18200}:18200']
        extra_doc = '\n## Native gRPC\n\nEvery RPC, including streaming and reflection, verifies the session with the gateway. Sign in at the HTTP URL, then send the session cookie as `cookie` metadata over TLS. Terminate HTTP/2 TLS at your proxy before forwarding to the loopback gRPC port. An anonymous RPC returns UNAUTHENTICATED.\n'
    if template_id == 'mobile-flutter':
        edit('pubspec.yaml', 'dependencies:\n  flutter:', 'dependencies:\n  flutter_appauth: 13.2.0\n  flutter:')
        edit('lib/main.dart', 'void main() {\n  runApp(const App());',
             "import 'package:flutter/foundation.dart' show kIsWeb;\nimport 'native_login.dart';\n\nvoid main() {\n  runApp(kIsWeb ? const App() : const NativeLogin(child: App()));")
        edit('android/app/build.gradle.kts', '    defaultConfig {', '    defaultConfig {\n        manifestPlaceholders["appAuthRedirectScheme"] = "com.example.factoryapp"')
        edit('ios/Runner/Info.plist', '<key>CFBundleDevelopmentRegion</key>', '<key>CFBundleURLTypes</key>\n\t<array><dict><key>CFBundleURLSchemes</key><array><string>com.example.factoryapp</string></array></dict></array>\n\t<key>CFBundleDevelopmentRegion</key>')
        extra_files['lib/native_login.dart'] = (assets / 'native_login.dart').read_text()
        extra_doc = '\n## Native iOS and Android\n\nRegister a separate **Native/public** client with no secret, authorization code + PKCE, and callback `com.example.factoryapp:/callback`. Replace that example scheme in Dart, Android and iOS with one you own before shipping. Run `flutter run --dart-define=OIDC_ISSUER=https://YOUR-ISSUER --dart-define=OIDC_CLIENT_ID=YOUR-NATIVE-CLIENT`. Native login opens the system browser; the web build uses the server gateway. Protect any remote API separately; gating a native screen does not secure a server.\n'
    if part == 'status':
        module = 'pipeline' if template_id == 'data-pipeline-python' else 'mlpipeline'
        date_var = 'PIPELINE_SAMPLE_DATE' if module == 'pipeline' else 'ML_SAMPLE_DATE'
        service = services[part]
        service.update(user='${APP_UID:-10001}:${APP_GID:-10001}', volumes=['${DATA_DIR:-./.run/data}:/data'],
                       command=['python', '-m', module + '.status'])
        services['sample'] = {**service, 'command': ['python', '-m', module + '.run', '--date', f'${{{date_var}:-2026-01-15}}']}
        services['worker'] = {**service, 'command': ['python', '-m', module + '.main'], 'profiles': ['worker']}
        service['depends_on'] = {'sample': {'condition': 'service_completed_successfully'}}
    if template_id == 'distributed-go':
        extra_doc = '\nThe three nodes communicate on the private Compose network. Only node one is published through sign-in.\n'
    for name in ('cmd/server/login.go', 'lib/native_login.dart'):
        if name in extra_files and ((root/name).exists() or (root/name).is_symlink() or not (root/name).resolve().is_relative_to(root.resolve())):
            raise ValueError(f'Cannot safely install {name}')
    for name, content in extra_files.items():
        (root / name).write_text(content)
    (root / compose).write_text(yaml.safe_dump(spec, sort_keys=False))
    for name, asset in [('compose.dex.yml', 'compose.dex.yml'), ('auth_config.md', 'gateway.md'), ('scripts/auth-gateway.sh', 'gateway.sh'),
                        ('scripts/dex-user.sh', 'dex-user.sh')]:
        (root / name).write_text((assets / asset).read_text())
    if extra_doc:
        with (root / 'auth_config.md').open('a') as out:
            out.write(extra_doc)
    port_env = f'export {variable}="${{{variable}:-{port}}}" DEX_PORT="${{DEX_PORT:-18956}}"'
    if template_id == 'api-grpc-go':
        port_env += ' GRPC_PORT="${GRPC_PORT:-18200}"'
    for action in ('start','stop'):
        (root / f'{action}.sh').write_text(f'''#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
. scripts/launch.sh
[ "${{1:-}}" != --help ] || {{ launch_help; exit 0; }}
launch_env
{port_env}
. scripts/auth-gateway.sh
gateway_{action} {part} "${variable}" {landing} {upstream}
''')
    public_ports = {variable} | ({'GRPC_PORT'} if template_id == 'api-grpc-go' else set())
    example = re.sub(r'^(?:#[^\n]*\n)*([A-Z][A-Z0-9_]*_PORT)=[^\n]*\n',
                     lambda match: match[0] if match[1] in public_ports else '', example, flags=re.M)
    example = re.sub(r'^DATABASE_URL=(?:sqlite|file:)[^\n]*', 'DATABASE_URL=', example, flags=re.M)
    (root / '.env.example').write_text(example + '\n# Local sign-in issuer (only used by ./start.sh in development)\nDEX_PORT=18956\n# AUTH_MODE=auth0 or oidc: see auth_config.md for APP_ORIGIN, OIDC credentials and cookie secret.\n')


def _boundary(root, template_id):
    """Only the managed sign-in path belongs to this contract. App code and builds remain editable."""
    import yaml

    django = template_id == 'webapp-django'
    files = ['start.sh', 'stop.sh', 'scripts/launch.sh', 'scripts/dex-user.sh']
    files += (['scripts/dex.sh', 'factory_auth/access.py'] if django else
              ['scripts/auth-gateway.sh', 'compose.dex.yml'])
    boundary = {}
    for name in files:
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
            continue
        boundary[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if django:
        return boundary
    compose = root / 'docker-compose.yml'
    if compose.is_file() and not compose.is_symlink():
        try:
            services = yaml.safe_load(compose.read_text())['services']
            if not services.get('login', {}).get('ports'):
                return boundary
            for name, spec in services.items():
                if name == 'login':
                    continue
                if spec.get('network_mode') or (spec.get('ports') and not (
                        template_id == 'api-grpc-go' and name == 'api'
                        and spec['ports'] == ['127.0.0.1:${GRPC_PORT:-18200}:18200'])):
                    return boundary
            # App builds remain editable behind the gateway.
            login = json.dumps(services['login'], sort_keys=True).encode()
            boundary[compose.name] = hashlib.sha256(login).hexdigest()
        except (yaml.YAMLError, TypeError, KeyError, AttributeError, ValueError):
            pass
    return boundary


def remember(work, run, template_id):
    """Keep the user's choice outside the editable tree, including on a setup retry."""
    from common import blackboard as bb

    if template_id in LIBRARIES or bb.read_facts(run, kind='managed_signin'):
        return
    root = Path(work).resolve()
    # An older checkout may already have lost its launcher. Allow the build to repair it.
    files = {} if problems(work) else _boundary(root, template_id)
    bb.post_fact(run, 'harness:auth', 'managed_signin',
                 {'template': template_id, 'files': files})


def problems(work, run=''):
    """Check the actual launch path even if the template stamp or sign-in marker was removed."""
    from common import blackboard as bb

    root = Path(work).resolve()
    records = bb.read_facts(run, kind='managed_signin') if run else []
    expected = records[0]['data'] if records else {}
    marker = root / '.app-template/oidc-enabled'
    if not expected and not marker.is_file():
        return []
    template_id = app_templates.in_tree(work).get('id')
    if not expected and template_id in LIBRARIES:
        return []
    if (not template_id or template_id != expected.get('template', template_id)
            or not marker.is_file() or marker.is_symlink()):
        return ['Restore the managed sign-in marker and original template.']
    django = template_id == 'webapp-django'
    current = _boundary(root, template_id)
    errors = []
    for name, digest in expected.get('files', {}).items():
        if current.get(name) != digest:
            errors.append(f'Restore the managed sign-in configuration in {name} from the scaffold.')
    issuer = 'scripts/dex.sh' if django else 'compose.dex.yml'
    helper = 'factory_auth/access.py' if django else 'scripts/auth-gateway.sh'
    if (issuer not in current or 'enablePasswordDB: true' not in (root / issuer).read_text()
            or 'scripts/dex-user.sh' not in current or helper not in current or 'scripts/launch.sh' not in current):
        errors.append('Restore the local Dex password login and its launcher helpers from the scaffold.')
    for action in ('start', 'stop'):
        name = action + '.sh'
        required = 'auth_' + action if django else 'gateway_' + action
        if name not in current or not any(line.split()[:1] == [required] for line in (root / name).read_text().splitlines()):
            errors.append(f'{name} must use {required}. Never expose an unauthenticated development server.')
    if django:
        settings = root / 'config/settings/base.py'
        if not settings.is_file() or 'factory_auth.access.RequireLogin' not in settings.read_text():
            errors.append('Restore the Django sign-in middleware.')
    elif 'docker-compose.yml' not in current:
        errors.append('Restore the login gateway and remove direct service ports from docker-compose.yml.')
    return errors
