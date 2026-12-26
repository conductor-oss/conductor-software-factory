// A foreground server stays alive. A launcher can exit successfully before
// its service answers. Only the probe establishes readiness.
export function readiness(child, answered, last) {
  if (child?.spawnError || child?.signalCode || (child?.exitCode != null && child.exitCode !== 0)) return 'failed';
  return answered ? 'ready' : last ? 'exhausted' : 'waiting';
}

const READY_ATTEMPTS = 240; // x 0.5 s: a cold Maven or npm start included
export async function waitForApp(url, child, log, probe, progress) {
  let last = '';
  for (let i = 1; i <= READY_ATTEMPTS; i++) {
    let response;
    if (readiness(child, false, false) !== 'failed') {
      try { response = await probe(url); }
      catch (e) { last = e.cause?.code || e.code || e.message; }
    }
    if (response) last = `HTTP ${response.status}`;
    switch (readiness(child, response?.status < 500, i === READY_ATTEMPTS)) {
      case 'failed': {
        const reason = child.spawnError?.message || child.signalCode || 'code ' + child.exitCode;
        throw new Error(`the app exited (${reason}) before ${url} answered:\n${log()}`);
      }
      case 'ready': return response;
      case 'exhausted': throw new Error(`${url} never answered (${last}); app log:\n${log()}`);
    }
    if (progress && i % 20 === 0) console.log(`waiting for the app at ${url}: attempt ${i} of ${READY_ATTEMPTS} (${last})`);
    await new Promise(resolve => setTimeout(resolve, 500));
  }
}
