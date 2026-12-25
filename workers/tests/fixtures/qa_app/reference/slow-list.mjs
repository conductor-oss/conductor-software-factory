// R13: with 10 clients, the 95th percentile of GET /api/notes is under 200 ms.
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp(async (app) => {
  const n = await qa.load({ url: `${app.url}/api/notes`, connections: 10 });
  qa.assert(n.p95 < 200, `p95 of GET /api/notes is ${n.p95} ms with 10 clients, not under 200 ms`);
}));
