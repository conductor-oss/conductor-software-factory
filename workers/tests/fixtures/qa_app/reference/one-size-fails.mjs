// R5: any JSON body up to 1 MiB is accepted.
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp(async (app) => {
  const overhead = Buffer.byteLength(JSON.stringify({ title: 't', body: '' }));
  const sizes = [];
  for (let n = 4000; n <= 4200; n += 1) sizes.push(n);
  for (let n = 8150; n <= 8250; n += 1) sizes.push(n);
  await qa.sweep(sizes, async (bytes) => {
    const body = JSON.stringify({ title: 't', body: 'a'.repeat(bytes - overhead) });
    const r = await fetch(`${app.url}/api/notes`, { method: 'POST', headers: { 'content-type': 'application/json' }, body });
    qa.assert(r.status === 201, `a ${bytes}-byte body answered ${r.status}`);
  });
}));
