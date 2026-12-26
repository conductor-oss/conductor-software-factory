"""Generate runnable projects and check their real browser sessions against Docker Dex."""
import argparse
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'workers'))
from common import app_templates, auth_gateway, build_intake


TARGETS = {'webapp-react-springboot': ('WEB_PORT', '/api/v1/notes'), 'webapp-django': ('WEB_PORT', '/'),
           'webapp-react-fastify': ('WEB_PORT', '/api/notes'), 'webapp-nextjs': ('WEB_PORT', '/'),
           'api-rest-flask': ('API_PORT', '/healthz'), 'api-rest-go': ('API_PORT', '/healthz'),
           'api-rest-springboot': ('API_PORT', '/actuator/health')}


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return str(sock.getsockname()[1])


def prove(root, key, browser):
    work = root / key
    work.mkdir()
    template = app_templates.catalog()[key]
    app_templates.apply(str(work), template, scaffold=True)
    build_intake.enable_auth(work, template)
    issues = auth_gateway.problems(str(work))
    assert not issues, issues
    variable, resource = TARGETS[key]
    port = free_port()
    env = {name: value for name, value in os.environ.items() if not name.startswith(('OIDC_', 'AUTH_', 'CONDUCTOR_'))
           and name not in ('DATABASE_URL', 'DATA_DIR', 'RUN_DIR', 'APP_ORIGIN', 'COMPOSE_PROFILES')}
    env.update({variable: port, 'DEX_PORT': free_port(), 'XDG_STATE_HOME': str(root / 'keys')})
    django = key == 'webapp-django'
    origin = f'{"https" if django else "http"}://localhost:{port}'
    protected = '/' if django else '/api/notes'
    try:
        start = subprocess.run(['./start.sh'], cwd=work, env=env, check=True, stdout=subprocess.PIPE, text=True)
        password = Path(re.search(r'password file: (.+/dex-password)\)', start.stdout).group(1))
        assert password.is_relative_to(root / 'keys') and not password.stat().st_mode & 0o077
        page = browser.new_page(ignore_https_errors=django)
        assert page.request.get(origin + protected, max_redirects=0).status == 401
        page.goto(origin + ('/' if variable == 'WEB_PORT' else '/auth/start'))
        if django:
            page.get_by_text('Continue with single sign-on').click()
        issuer = f'{"https" if django else "http"}://localhost:{env["DEX_PORT"]}'
        expect(page).to_have_url(re.compile('^' + re.escape(issuer) + r'/(dex/)?auth/local/login'))
        page.locator('input[name=login]').fill('developer@example.test')
        page.locator('input[type=password]').fill('invalid')
        page.locator('button[type=submit]').first.click()
        expect(page.locator('input[type=password]')).to_be_visible()
        assert page.request.get(origin + protected, max_redirects=0).status == 401
        page.locator('input[name=login]').fill('developer@example.test')
        page.locator('input[type=password]').fill(password.read_text().strip())
        page.locator('button[type=submit]').first.click()
        expect(page).to_have_url(re.compile('^' + re.escape(origin) + '/(?!auth/)'))
        assert page.request.get(origin + ('/auth/me' if django else '/auth/userinfo')).status == 200
        assert page.request.get(origin + resource).status == 200
        if django:
            page.get_by_text('Sign out').first.click()
        else:
            page.request.get(origin + '/auth/sign_out', max_redirects=0)
        assert page.request.get(origin + protected, max_redirects=0).status == 401
        page.context.close()
        print(f'PASS {key}: anonymous 401, Dex password prompt, signed-in {resource} 200, signed-out 401', flush=True)
    finally:
        subprocess.run(['./stop.sh'], cwd=work, env=env, check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', nargs='*', help='starter IDs; defaults to the representative web/API stacks')
    targets = parser.parse_args().targets or list(TARGETS)
    if set(targets) - TARGETS.keys():
        parser.error('supported proof targets: ' + ', '.join(TARGETS))
    with tempfile.TemporaryDirectory(prefix='factory-signin-') as folder, sync_playwright() as driver:
        browser = driver.chromium.launch(channel=os.getenv('CHROME_CHANNEL', 'chrome'))
        for key in targets:
            prove(Path(folder), key, browser)
        browser.close()
