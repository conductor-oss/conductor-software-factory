// R14: adding a note with the form shows it in the list without a reload.
const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp((app) => qa.withPage(app, async ({ page }) => {
  await page.locator('#title').fill('bought milk');
  await page.getByRole('button', { name: 'Add note' }).click();
  await qa.eventually(async () => (await page.locator('#list li').allTextContents()).includes('bought milk'),
    { attempts: 12, what: 'the new note in the list' });
})));
