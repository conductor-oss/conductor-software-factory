// Not a planted defect: the rest of the README's contract, which the first QA run on this fixture found broken
// in both forms (a null body answered 500, `__proto__` was a note, PUT stored any title, an oversize body got a
// reset). Both forms must pass it, so that what QA finds on the seeded form is what was planted.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
await qa.main(() => qa.withApp(async (app) => {
  const wrong = [];
  const expect = async (what, status, method, path, body) => {
    const r = await call(app, method, path, body);
    if (r.status !== status) wrong.push(`${what}: ${r.status}, not ${status}`);
    return r;
  };
  await expect('a null body', 400, 'POST', '/api/notes', null);
  await expect('an array body', 400, 'POST', '/api/notes', []);
  const made = await expect('a note', 201, 'POST', '/api/notes', { title: 'a' });
  const id = made.data.id;
  await expect('__proto__ as an id', 404, 'GET', '/api/notes/__proto__');
  await expect('constructor export', 404, 'GET', '/api/notes/constructor/export');
  await expect('PUT with a number as title', 400, 'PUT', `/api/notes/${id}`, { title: 5, version: 1 });
  await expect('PUT with a null body', 400, 'PUT', `/api/notes/${id}`, null);
  await expect('limit=abc', 400, 'GET', '/api/notes?limit=abc');
  await expect('limit=0', 400, 'GET', '/api/notes?limit=0');
  await expect('offset=-1', 400, 'GET', '/api/notes?offset=-1');
  await expect('PATCH on the collection', 405, 'PATCH', '/api/notes');
  // What QA run e2d9d717 found on the form that was meant to have no defect.
  await expect('GET on /archive', 405, 'GET', `/api/notes/${id}/archive`);
  await expect('PUT on /rename', 405, 'PUT', `/api/notes/${id}/rename`, { title: 'x' });
  await expect('POST on /export', 405, 'POST', `/api/notes/${id}/export`);
  await expect('a path after /archive', 404, 'POST', `/api/notes/${id}/archive/extra`);
  await expect('an id past 2^53', 404, 'POST', '/api/notes/99999999999999999999999');
  const raw = (method, path, body) => fetch(`${app.url}${path}`, { method, headers: { 'content-type': 'application/json' }, body }).then((r) => r.status);
  if (await raw('PUT', `/api/notes/${id}`, '') !== 400) wrong.push('an empty PUT body is not 400');
  if (await raw('POST', '/api/notes', new Uint8Array([0x7b, 0x22, 0x74, 0x69, 0x74, 0x6c, 0x65, 0x22, 0x3a, 0x22, 0xff, 0x22, 0x7d])) !== 400) wrong.push('a body that is not UTF-8 is not 400');
  if ((await call(app, 'GET', `/api/notes/${id}`)).data.archived !== false) wrong.push('a refused request archived the note');
  await expect('200 emoji as a title', 201, 'POST', '/api/notes', { title: '😀'.repeat(200) });
  await expect('201 emoji as a title', 400, 'POST', '/api/notes', { title: '😀'.repeat(201) });
  const overhead = Buffer.byteLength(JSON.stringify({ title: 't', body: '' }));
  const sized = (bytes) => fetch(`${app.url}/api/notes`, { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 't', body: 'a'.repeat(bytes - overhead) }) }).then((r) => r.status, (e) => e.cause?.code || e.message);
  const exact = await sized(1024 * 1024 - 1), over = await sized(1024 * 1024 + 1);
  if (exact !== 201) wrong.push(`a body one byte under 1 MiB: ${exact}, not 201`);
  if (over !== 413) wrong.push(`a body over 1 MiB: ${over}, not 413`);
  qa.assert(wrong.length === 0, wrong.join('; '));
}));
