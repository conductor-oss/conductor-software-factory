"""Exercise the console's failed-paste recovery in a browser, without starting a run."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def prove():
    console = Path(__file__).resolve().parents[1] / "console"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("CHROME_CHANNEL", "chrome"))
        page = browser.new_page()
        page.set_content('<style>.btn { display: inline-flex }</style><textarea required></textarea>')
        page.add_script_tag(path=console / "description-images.js")
        page.evaluate("DescriptionImages.mount(document.querySelector('textarea'))")
        field = page.locator("textarea")
        discard = page.get_by_role("button", name="Discard failed paste")
        read = "el => DescriptionImages.read(el)"
        field.fill("Inspect this screenshot.")
        for valid in (False, True):
            # Exercise both a text-only request and one with a prior, successfully decoded image.
            if valid:
                field.evaluate("""async el => {
                    const canvas = document.createElement('canvas');
                    const blob = await new Promise(resolve => canvas.toBlob(resolve));
                    const transfer = new DataTransfer();
                    transfer.items.add(new File([blob], 'good.png', {type: 'image/png'}));
                    el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: transfer}));
                }""")
            before = field.evaluate(read)
            assert len(before) == int(valid)
            expect(discard).to_be_hidden()
            field.evaluate("""el => {
                const transfer = new DataTransfer();
                transfer.items.add(new File(['invalid bytes'], 'broken.png', {type: 'image/png'}));
                el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: transfer}));
            }""")
            expect(discard).to_be_visible()
            assert field.evaluate(read) is None
            expect(discard).to_be_focused()
            discard.press("Enter")
            expect(discard).to_be_hidden()
            expect(field).to_be_focused()
            expect(field).to_have_value("Inspect this screenshot.")
            assert field.evaluate(read) == before
        browser.close()


if __name__ == "__main__":
    prove()
    print("Failed paste blocked submission, then discard restored the draft with and without a prior image.")
