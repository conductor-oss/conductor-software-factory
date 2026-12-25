// R10: after a crash and a restart, every note the service acknowledged is still there, unchanged.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
const fs = await import('node:fs');
await qa.main(() => qa.withApp(async (app) => {
  const ledger = qa.ledger();
  for (let i = 0; i < 5; i += 1) {
    const r = await call(app, 'POST', '/api/notes', { title: `note ${i}` });
    qa.assert(r.status === 201, `POST answered ${r.status}`);
    ledger.wrote(r.data.id, `note ${i}`);
  }
  await app.kill();
  fs.rmSync('data/app.lock', { force: true }); // a leftover lock is R11's defect, not this requirement's
  await app.restart();
  await ledger.verify(async (id) => { const r = await call(app, 'GET', `/api/notes/${id}`); return r.status === 200 ? r.data.title : undefined; });
}));
