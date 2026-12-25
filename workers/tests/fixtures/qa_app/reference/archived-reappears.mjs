// R3 and R8: an archived note never appears in the list, whatever is done to it afterwards.
const qa = await import(process.env.QA_KIT);
const { call } = await import('./_http.mjs');
const { fc } = qa;
await qa.main(() => qa.withApp(async (app) => {
  const made = new Set();
  class Create {
    check() { return true; }
    async run(model, real) { const r = await call(real, 'POST', '/api/notes', { title: 'n' }); model.active.add(r.data.id); made.add(r.data.id); await agree(model, real); }
    toString() { return 'create'; }
  }
  const onNote = (name, pick, act) => class {
    constructor(index) { this.index = index; }
    check(model) { return pick(model).length > 0; }
    async run(model, real) { const ids = pick(model); await act(model, real, ids[this.index % ids.length]); await agree(model, real); }
    toString() { return `${name}(${this.index})`; }
  };
  const Archive = onNote('archive', (m) => [...m.active], async (m, real, id) => { await call(real, 'POST', `/api/notes/${id}/archive`); m.active.delete(id); m.archived.add(id); });
  const Rename = onNote('rename', (m) => [...m.active, ...m.archived], async (_m, real, id) => { await call(real, 'POST', `/api/notes/${id}/rename`, { title: 'renamed' }); });
  const Remove = onNote('delete', (m) => [...m.active, ...m.archived], async (m, real, id) => { await call(real, 'DELETE', `/api/notes/${id}`); m.active.delete(id); m.archived.delete(id); });
  async function agree(model, real) {
    const listed = (await call(real, 'GET', '/api/notes?limit=200')).data.items.map((n) => n.id).sort((a, b) => a - b);
    const expected = [...model.active].sort((a, b) => a - b);
    if (JSON.stringify(listed) !== JSON.stringify(expected)) throw new Error(`the list holds ${JSON.stringify(listed)}, the notes that are not archived are ${JSON.stringify(expected)}`);
  }
  const commands = [fc.constant(new Create()), fc.nat(5).map((i) => new Archive(i)), fc.nat(5).map((i) => new Rename(i)), fc.nat(5).map((i) => new Remove(i))];
  // Each sequence starts from an empty service: remove what the last one left.
  const fresh = async () => {
    for (const id of made) await call(app, 'DELETE', `/api/notes/${id}`);
    made.clear();
    return { model: { active: new Set(), archived: new Set() }, real: app };
  };
  // A fixed seed and enough sequences: unseeded, 40 random sequences missed create, archive, rename about one
  // time in a few, and the fixture's proof that every planted defect is caught failed by chance (2026-11-20).
  await qa.stateful(commands, fresh, { runs: 150, maxCommands: 12, seed: 20261120 });
}));
