// R6: DELETE of a note that does not exist answers 404.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
await qa.main(() => qa.withApp(async (app) => {
  const r = await call(app, 'DELETE', '/api/notes/999999');
  qa.assert(r.status === 404, `DELETE of a missing note answered ${r.status}, not 404`);
}));
