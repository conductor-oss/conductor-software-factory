// R4: of two requests that send the same version, exactly one succeeds: an update is never lost.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
await qa.main(() => qa.withApp(async (app) => {
  const id = (await call(app, 'POST', '/api/notes', { title: 'shared' })).data.id;
  const wrong = [];
  for (let round = 0; round < 20; round += 1) {
    const version = (await call(app, 'GET', `/api/notes/${id}`)).data.version;
    const [settled] = await qa.race(2, async (i) => (await call(app, 'PUT', `/api/notes/${id}`, { body: `writer ${i} round ${round}`, version })).status, { rounds: 1 });
    const statuses = settled.map((s) => s.value);
    if (statuses.filter((s) => s === 200).length !== 1) wrong.push(`round ${round}: ${statuses.join(' and ')}`);
  }
  qa.assert(wrong.length === 0, `two writers sending the same version did not get exactly one success in ${wrong.length} of 20 rounds (${wrong.slice(0, 3).join('; ')})`);
}));
