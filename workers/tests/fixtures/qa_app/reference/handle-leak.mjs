// R12: open files do not grow with the number of requests.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
await qa.main(() => qa.withApp(async (app) => {
  const id = (await call(app, 'POST', '/api/notes', { title: 'exported' })).data.id;
  const { growth } = await qa.soak(app, async () => { await (await fetch(`${app.url}/api/notes/${id}/export`)).text(); }, { everyMs: 500 });
  qa.assert(growth.fds < 20, `open files grew by ${growth.fds} over ${growth.iterations} requests (${growth.fdsPerThousand} per thousand)`);
}));
