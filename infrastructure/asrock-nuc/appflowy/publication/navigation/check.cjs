// Signed-out smoke test. Supply one published URL and a different page title.
const assert = require('node:assert/strict');
const {webkit, devices} = require('playwright-core');
const [url, title] = process.argv.slice(2);
const origin = new URL(url).origin;
assert.ok(title);

async function verify(browser, device) {
    const mobile = device !== 'Desktop Safari';
    const page = await browser.newPage({
        ...devices[device], ...(!mobile ? {viewport: {width: 1440, height: 950}} : {}),
        serviceWorkers: 'block',
    });
    try {
        await page.route('**/*', route => new URL(route.request().url()).origin === origin
            ? route.continue() : route.abort());
        await page.routeWebSocket('**/*', socket => socket.close());
        page.setDefaultTimeout(12000);
        await page.goto(url, {waitUntil: 'domcontentloaded'});
        await page.waitForSelector('[data-slate-node=element]');
        const toggle = page.locator('button[data-testid^="outline-toggle-"]').first();
        const link = page.getByText(title, {exact: true}).first();
        if (mobile) {
            await toggle.waitFor({state: 'attached'});
            assert.ok((await toggle.boundingBox()).x < 0);
            await page.touchscreen.tap(28, 22);
        }
        await link.waitFor({state: 'visible'});
        await page.waitForFunction(text => [...document.querySelectorAll('div.pointer > div')]
            .some(e => e.textContent === text && e.getBoundingClientRect().x > 0), title);
        await toggle.click();
        await link.waitFor({state: 'hidden'});
        if (!mobile) {
            await page.reload({waitUntil: 'domcontentloaded'});
            await toggle.waitFor();
            assert.equal(await link.isVisible(), false);
        }
        await toggle.click();
        await link.click();
        await page.waitForURL(next => next.origin === origin && next.pathname !== new URL(url).pathname);
        await page.waitForSelector('[data-slate-node=element]');
        console.log(device, 'passed');
    } finally {
        await page.close();
    }
}

(async () => {
    const browser = await webkit.launch();
    try {
        for (const device of ['iPhone 13', 'iPad Pro 11', 'Desktop Safari']) {
            await verify(browser, device);
        }
    } finally {
        await browser.close();
    }
})();
