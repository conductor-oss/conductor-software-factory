// A foreground server stays alive. A launcher can exit successfully before
// its service answers. Only the probe establishes readiness.
export function readiness(child, answered, last) {
  if (child?.spawnError || child?.signalCode || (child?.exitCode != null && child.exitCode !== 0)) return 'failed';
  return answered ? 'ready' : last ? 'exhausted' : 'waiting';
}

import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';

const helper = fileURLToPath(new URL('./csf_port.py', import.meta.url));
function call(op, data) {
  return JSON.parse(execFileSync('python3', [helper, '--json'], {
    input: JSON.stringify({ op, ...data }), encoding: 'utf8', timeout: 10000,
  }));
}

function liveLeader(child) {
  return child?.pid > 1 && child.exitCode === null && child.signalCode === null && !child.killed;
}

export function dispose(state, child) {
  if (!state) return;
  const { token, ports } = state;
  try {
    // Browser scenarios also run where ps is unavailable. Stop our own
    // detached child while we still hold it, before cleaning up stragglers.
    if (liveLeader(child)) {
      try { process.kill(-child.pid, 'SIGTERM'); }
      catch (error) { if (error.code !== 'ESRCH') throw error; }
    }
    if (child?.pid) call('terminate', { token, group: child.pid, ports: Object.values(ports) });
  } finally {
    call('release', { token });
    child?.stdout?.destroy();
    child?.stderr?.destroy();
    child?.unref();
  }
}

// Consume the entire placeholder. Leaving a dollar before a port makes Bash
// read a positional parameter under set -u. Unknown variables belong to the app.
export function fillPorts(text, ports) {
  return String(text ?? '').replace(/\$?\{([A-Za-z_][A-Za-z0-9_]*)\}/g,
    (match, name) => Object.hasOwn(ports, name) ? ports[name] : match);
}

export async function launch(cfg, root, services, isolated, spawn, stop) {
  const managed = Array.isArray(cfg.start) ? cfg.start.length : cfg.start?.trim();
  if (managed && !cfg.url?.trim()) throw new Error('managed startup requires a readiness URL');
  const avoid = [];
  for (let attempt = 1; attempt <= 3; attempt++) {
    const state = call('prepare', { cfg, root, services, isolated, avoid });
    const { ports, token } = state;
    const fill = text => fillPorts(text, ports);
    const env = Object.fromEntries(Object.entries(cfg.env || {}).map(([k, v]) => [k, fill(v)]));
    state.env = { ...env, ...state.extra, ...ports, CSF_LAUNCH_ID: token };
    state.fill = fill;
    state.url = fill(state.cfg.url);
    state.attempt = attempt;
    try {
      await spawn(state);
      return state;
    } catch (error) {
      await stop(state);
      if (!error.retry || attempt === 3) throw error;
      avoid.push(...Object.values(ports));
      console.error('startup attempt', attempt, error.message.slice(0, 180), 'retrying on fresh ports');
    }
  }
}

export async function waitForApp(url, child, log, probe, state) {
  const port = new URL(url).port;
  if (child && (!state || !Object.values(state.ports).includes(port) ||
      !['127.0.0.1', 'localhost', '[::1]'].includes(new URL(url).hostname))) {
    throw new Error('managed startup requires a loopback URL with a named application port');
  }
  const owned = () => {
    if (!child) return 'owned';
    // The detached child is the leader of its own session. Only its live
    // handle can attest that group when the sandbox blocks process metadata.
    const status = call('owner', { port, token: state.token, group: child.pid, claim: true, live_child: liveLeader(child) });
    return status === 'foreign' && state.gateway &&
      call('service', { port, token: state.token, project: state.gateway }) ? 'owned' : status;
  };
  const started = performance.now();
  const end = started + 120000;
  let progress = started + 10000;
  let last = '';
  for (;;) {
    let response;
    const status = owned();
    if (status === 'owned' && readiness(child, false, false) !== 'failed') {
      try {
        response = await probe(url, { signal: AbortSignal.timeout(2000), redirect: 'manual' });
        last = 'HTTP ' + response.status;
        await response.body?.cancel();
      } catch (e) { last = e.cause?.code || e.code || e.message; }
    }
    const healthy = response?.status < 500 && owned() === 'owned';
    const crashed = readiness(child, false, false) === 'failed';
    // Node can report exit before the final pipe data. Let pending stream
    // callbacks run before classifying a bind error from a short-lived child.
    if (crashed) await new Promise(resolve => setImmediate(resolve));
    const result = call('decision', { status, healthy, crashed,
      collision: /EADDRINUSE|address already in use|port (?:is already allocated|\d+ .*already in use)|failed to bind host port/i.test(log()),
      expired: performance.now() >= end });
    if (result === 'failed') {
      const reason = child.spawnError?.message || child.signalCode || 'code ' + child.exitCode;
      throw new Error(`the app exited (${reason}) before ${url} answered:\n${log()}`);
    }
    if (result === 'ready') return response;
    if (result === 'retry') throw Object.assign(new Error(`startup failed on ${port} (${status}, ${last})\n${log()}`), { retry: true });
    if (performance.now() >= progress) {
      console.log(`startup ${state?.attempt || 1}, port ${port}, ${status}, ${last}, ${Math.floor((performance.now() - started) / 1000)}s`);
      progress += 10000;
    }
    await sleep(500);
  }
}
