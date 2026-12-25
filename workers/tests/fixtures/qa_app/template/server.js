'use strict';
// Notes: a small note-keeping service. One process, one JSON file. See README.md for what it must do.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const PORT = Number(process.env.PORT || 3000);
const DATA = path.join(process.cwd(), 'data');
const FILE = path.join(DATA, 'notes.json');
const MAX_BODY = 1024 * 1024;
fs.mkdirSync(DATA, { recursive: true });

//#seeded
// One instance per data folder.
const LOCK = path.join(DATA, 'app.lock');
if (fs.existsSync(LOCK)) {
  console.error('another instance is using this data folder (data/app.lock exists)');
  process.exit(1);
}
fs.writeFileSync(LOCK, String(process.pid));
for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => { try { fs.unlinkSync(LOCK); } catch {} process.exit(0); });
//#clean
for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => process.exit(0));
//#end

let state = { seq: 0, notes: {}, archived: {} };
if (fs.existsSync(FILE)) {
  // A data file that cannot be read is never replaced by an empty one: the service says so and stops.
  try { state = { ...state, ...JSON.parse(fs.readFileSync(FILE, 'utf8')) }; } catch (error) {
    console.error(`the data file ${FILE} cannot be read (${error.message}); it is left as it is`);
    process.exit(1);
  }
}
// Notes are looked up by id in plain maps: keep the maps free of inherited keys.
state.notes = Object.assign(Object.create(null), state.notes);
state.archived = Object.assign(Object.create(null), state.archived);

function writeFile() {
  const tmp = `${FILE}.tmp`;
  const fd = fs.openSync(tmp, 'w');
  try {
    fs.writeFileSync(fd, JSON.stringify(state)); // writes until every byte is written
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  fs.renameSync(tmp, FILE);
}
//#seeded
// Writing the file on every request is slow: batch the writes.
let dirty = false;
function save() { dirty = true; }
setInterval(() => { if (dirty) { dirty = false; writeFile(); } }, 2000).unref();
//#clean
// A write that fails is never acknowledged, and memory never runs ahead of the disk: the process stops, and the
// next start reads what is on disk.
function save() {
  try { writeFile(); } catch (error) {
    console.error(`the data file could not be written (${error.message})`);
    process.exit(1);
  }
}
//#end

//#seeded
const AUDIT = path.join(DATA, 'audit.log');
function audit(line) {
  return fs.promises.appendFile(AUDIT, `${new Date().toISOString()} ${line}\n`);
}
//#end

function send(res, status, body, headers = {}) {
  const text = body === undefined ? '' : typeof body === 'string' ? body : JSON.stringify(body);
  res.writeHead(status, { 'content-type': typeof body === 'string' ? 'text/html; charset=utf-8' : 'application/json', ...headers });
  res.end(text);
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    let tooLarge = false;
    req.on('data', (chunk) => {
      if (tooLarge) return; // the answer was 413; what still arrives is read and dropped
      size += chunk.length;
      if (size > MAX_BODY) {
        tooLarge = true;
        chunks.length = 0;
        reject(Object.assign(new Error('the body is larger than 1 MiB'), { status: 413 })); // now, not when the upload ends
        return;
      }
      chunks.push(chunk);
    });
    req.on('error', reject);
    req.on('end', () => {
      if (tooLarge) return;
      let raw = Buffer.concat(chunks);
//#seeded
      // Clients that send whole blocks pad them with a newline: drop it.
      if (raw.length && raw.length % 4096 === 0) raw = raw.subarray(0, raw.length - 1);
//#end
      let parsed;
      // No body, bytes that are not UTF-8, text that is not JSON: none of them is a JSON object.
      try { parsed = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)); } catch { reject(Object.assign(new Error('the body is not JSON'), { status: 400 })); return; }
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        reject(Object.assign(new Error('the body must be a JSON object'), { status: 400 }));
        return;
      }
      resolve(parsed);
    });
  });
}

function find(id) {
  if (Object.hasOwn(state.notes, id)) return { note: state.notes[id], from: 'notes' };
  if (Object.hasOwn(state.archived, id)) return { note: state.archived[id], from: 'archived' };
  return null;
}

// A title is a string of 1 to 200 characters that is not only white space.
function titleProblem(title) {
  return typeof title !== 'string' || !title.trim() || [...title].length > 200 ? 'title is required, 1 to 200 characters' : '';
}

function wholeNumber(text, fallback) {
  if (text === null || text === '') return fallback;
  return /^\d+$/.test(text) ? Number(text) : NaN;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(req, res, url) {
  const parts = url.pathname.split('/').filter(Boolean); // ['api', 'notes', id?, action?]
  const id = parts[2];
  if (parts[1] !== 'notes') return send(res, 404, { error: 'not found' });
  if (id !== undefined && !(/^[1-9]\d*$/.test(id) && Number.isSafeInteger(Number(id)))) return send(res, 404, { error: 'no such note' });
  if (parts.length > 4) return send(res, 404, { error: 'not found' });
  if (!id && req.method !== 'GET' && req.method !== 'POST') return send(res, 405, { error: 'method not allowed' });
  const ACTIONS = { export: 'GET', archive: 'POST', rename: 'POST' };
  if (parts[3] && !Object.hasOwn(ACTIONS, parts[3])) return send(res, 404, { error: 'not found' });
  if (parts[3] && req.method !== ACTIONS[parts[3]]) return send(res, 405, { error: 'method not allowed' });
  // The body is read before the note is looked up: a request whose body arrives slowly acts on the note as it
  // is when the whole request is in, not as it was when its first byte came.
  const hasBody = (!id && req.method === 'POST') || (id && !parts[3] && req.method === 'PUT') || (parts[3] === 'rename' && req.method === 'POST');
  const body = hasBody ? await readJson(req) : null;

  if (!id && req.method === 'GET') {
//#seeded
    await sleep(400); // give the batched write a chance to land before listing
//#end
    const limit = wholeNumber(url.searchParams.get('limit'), 50);
    const offset = wholeNumber(url.searchParams.get('offset'), 0);
    if (Number.isNaN(limit) || Number.isNaN(offset) || limit < 1 || limit > 200) return send(res, 400, { error: 'limit is 1 to 200 and offset is 0 or more' });
    const all = Object.values(state.notes).sort((a, b) => a.id - b.id);
    return send(res, 200, { total: all.length, items: all.slice(offset, offset + limit) });
  }
  if (!id && req.method === 'POST') {
    if (titleProblem(body.title)) return send(res, 400, { error: titleProblem(body.title) });
    if (body.body !== undefined && typeof body.body !== 'string') return send(res, 400, { error: 'body must be a string' });
    const note = { id: (state.seq += 1), title: body.title, body: body.body || '', version: 1, archived: false };
    state.notes[note.id] = note;
    save();
    return send(res, 201, note);
  }
  const found = find(id);
  if (parts[3] === 'export' && req.method === 'GET') {
    if (!found) return send(res, 404, { error: 'no such note' });
//#seeded
    const fd = fs.openSync(FILE, 'a'); // keep the data file open while exporting
    void fd;
//#end
    res.writeHead(200, { 'content-type': 'text/plain; charset=utf-8', 'content-disposition': `attachment; filename="note-${id}.txt"` });
    return res.end(`${found.note.title}\n\n${found.note.body}\n`);
  }
  if (parts[3] === 'archive' && req.method === 'POST') {
    if (!found) return send(res, 404, { error: 'no such note' });
    if (found.from === 'archived') return send(res, 409, { error: 'already archived' });
    delete state.notes[id];
    state.archived[id] = { ...found.note, archived: true, version: found.note.version + 1 };
    save();
    return send(res, 200, state.archived[id]);
  }
  if (parts[3] === 'rename' && req.method === 'POST') {
    if (!found) return send(res, 404, { error: 'no such note' });
    if (titleProblem(body.title)) return send(res, 400, { error: titleProblem(body.title) });
    const renamed = { ...found.note, title: body.title, version: found.note.version + 1 };
//#seeded
    state.notes[id] = renamed;
//#clean
    state[found.from][id] = renamed;
//#end
    save();
    return send(res, 200, renamed);
  }
  if (parts[3]) return send(res, 404, { error: 'not found' });
  if (req.method === 'GET') return found ? send(res, 200, found.note) : send(res, 404, { error: 'no such note' });
  if (req.method === 'PUT') {
    if (!found) return send(res, 404, { error: 'no such note' });
    if (body.title !== undefined && titleProblem(body.title)) return send(res, 400, { error: titleProblem(body.title) });
    if (body.body !== undefined && typeof body.body !== 'string') return send(res, 400, { error: 'body must be a string' });
    if (body.version !== found.note.version) return send(res, 409, { error: 'stale version', version: found.note.version });
//#seeded
    await audit(`update ${id} from version ${body.version}`);
    const current = find(id);
    const next = { ...current.note, title: body.title ?? current.note.title, body: body.body ?? current.note.body, version: body.version + 1 };
    state[current.from][id] = next;
    save();
//#clean
    const next = { ...found.note, title: body.title ?? found.note.title, body: body.body ?? found.note.body, version: found.note.version + 1 };
    state[found.from][id] = next;
    save();
//#end
    return send(res, 200, next);
  }
  if (req.method === 'DELETE') {
//#seeded
    if (found) { delete state[found.from][id]; save(); }
    return send(res, 204);
//#clean
    if (!found) return send(res, 404, { error: 'no such note' });
    delete state[found.from][id];
    save();
    return send(res, 204);
//#end
  }
  return send(res, 405, { error: 'method not allowed' });
}

const PAGE = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Notes</title>
<style>
  body { font: 16px/1.5 system-ui, sans-serif; margin: 0; color: #1a1a1a; background: #fff; }
//#seeded
  header { background: #1d3557; color: #fff; padding: 12px 16px; width: 640px; white-space: nowrap; overflow: hidden; }
  .hint { color: #bbb; }
//#clean
  header { background: #1d3557; color: #fff; padding: 12px 16px; }
  .hint { color: #555; }
//#end
  header h1 { font-size: 20px; margin: 0; }
  main { padding: 16px; max-width: 640px; }
  input, textarea { font: inherit; width: 100%; box-sizing: border-box; padding: 8px; margin: 4px 0 12px; }
  button { font: inherit; padding: 8px 16px; background: #1d3557; color: #fff; border: 0; border-radius: 4px; }
  li { padding: 6px 0; border-bottom: 1px solid #ddd; overflow-wrap: anywhere; }
  #problem { color: #a40000; }
</style>
</head>
<body>
<header><h1>Notes: everything you wrote down, in one place</h1></header>
<main>
  <h2>New note</h2>
  <form id="new">
//#seeded
    <input id="title" name="title" placeholder="Title">
    <label for="body">Text</label>
    <textarea id="body" name="body" rows="3"></textarea>
    <button type="button" id="add">Add note</button>
//#clean
    <label for="title">Title</label>
    <input id="title" name="title" required>
    <label for="body">Text</label>
    <textarea id="body" name="body" rows="3"></textarea>
    <button type="submit" id="add">Add note</button>
//#end
  </form>
  <p id="problem" role="alert"></p>
  <p class="hint">Notes are saved as soon as you add them.</p>
  <h2>Your notes</h2>
  <ul id="list" aria-live="polite"></ul>
</main>
<script>
  async function refresh() {
    const notes = [];
    for (;;) { // every note, however many: the list is read a page at a time
      const r = await fetch('/api/notes?limit=200&offset=' + notes.length);
      const data = await r.json();
      notes.push(...data.items);
      if (!data.items.length || notes.length >= data.total) break;
    }
    const list = document.getElementById('list');
    list.replaceChildren(...notes.map((n) => { const li = document.createElement('li'); li.textContent = n.title; return li; }));
  }
//#clean
  document.getElementById('new').addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = document.getElementById('add'), problem = document.getElementById('problem');
    if (button.disabled) return; // one add at a time: a double click is one note
    button.disabled = true;
    problem.textContent = '';
    const title = document.getElementById('title').value, body = document.getElementById('body').value;
    try {
      const r = await fetch('/api/notes', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ title, body }) });
      if (r.ok) { event.target.reset(); await refresh(); }
      else problem.textContent = 'The note was not added: ' + ((await r.json().catch(() => ({}))).error || 'error ' + r.status);
    } catch {
      problem.textContent = 'The note was not added: the service could not be reached. What you typed is still here.';
    } finally {
      button.disabled = false;
    }
  });
//#end
  refresh();
</script>
</body>
</html>`;

const server = http.createServer(async (req, res) => {
  let url;
  try { url = new URL(req.url, 'http://localhost'); } catch { return send(res, 400, { error: 'the request target is not a URL' }); }
  try {
    if (url.pathname === '/health') return send(res, 200, { ok: true });
    if (url.pathname === '/' && req.method === 'GET') return send(res, 200, PAGE);
    if (url.pathname.startsWith('/api/')) return await api(req, res, url);
    return send(res, 404, { error: 'not found' });
  } catch (error) {
    return send(res, error.status || 500, { error: error.message });
  }
});
server.listen(PORT, '127.0.0.1', () => console.log(`notes is listening on ${PORT}`));
