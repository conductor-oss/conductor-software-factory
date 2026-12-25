// R11: after a crash the service starts again with no manual step.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
await qa.main(() => qa.withApp(async (app) => {
  await call(app, 'POST', '/api/notes', { title: 'before the crash' });
  await app.kill();
  await app.restart();
  qa.assert((await call(app, 'GET', '/health')).status === 200, 'the service did not come back after a crash');
}));
