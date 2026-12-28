// Run after python3 -m creditlens.court_demo. CREDITLENS_UI also checks the running server.
const {chromium} = require("playwright");
const {pathToFileURL} = require("node:url");
const path = require("node:path");
const assert = require("node:assert/strict");

async function smoke(browser, file) {
  const page = await browser.newPage({viewport: {width: 1440, height: 940}});
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  if (file) {
    await page.context().setOffline(true);
    await page.goto(pathToFileURL(file).href);
  } else {
    await page.goto(process.env.CREDITLENS_UI);
    await page.goto(new URL("/courts", process.env.CREDITLENS_UI).href);
  }
  const base = page.url().split("?")[0];
  assert.equal(await page.locator("select option").count(), 30);
  assert.match(await page.locator(".comparison").innerText(), /270 572,68/);
  await page.locator('a[href="#quote"]').click();
  assert.equal(await page.locator("#quote").count(), 1);
  assert((await page.locator("#quote").boundingBox()).y < 900);
  await page.locator('#quotes a[href="#p76"]').click();
  assert(await page.locator("#p76").isVisible());
  await page.locator("select").selectOption("10");
  await Promise.all([page.waitForURL(/case=10$/), page.locator("button").click()]);
  assert.match(await page.locator(".warning").innerText(), /327 000,00/);
  await page.getByText("База неустойки").click();
  await page.waitForURL(/case=29$/);
  assert.match(await page.locator(".comparison").innerText(), /3 300 966,51/);
  assert.match(await page.locator(".calculation").innerText(), /1 774 647,54/);
  await page.locator('a[href="#scores"]').click();
  assert.match(await page.locator("#scores").innerText(), /19 из 20/);
  assert.match(await page.locator("#scores").innerText(), /14 из 20/);
  assert.match(await page.locator("#scores").innerText(), /Автоматически принято 0 из 20/);
  for (const width of [390, 1280]) {
    await page.setViewportSize({width, height: 820});
    for (let i=1; i<=30; i++) {
      const response = await page.goto(base + "?case=" + i);
      if (!file) assert.equal(response.status(), 200);
      assert.equal(await page.locator("select").inputValue(), String(i));
      assert.equal(await page.locator("#quote").count(), 1);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      if (i===16) assert.match(await page.locator(".comparison").innerText(), /52 543,00/);
    }
    console.log(file ? "file" : "http", width, "30/30 OK");
  }
  if (!file) assert.equal((await page.goto(base + "?case=31")).status(), 404);
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    await smoke(browser, process.argv[2] || path.join(__dirname, "../data/courts30/replay/qwen27/CreditLens.html"));
    if (process.env.CREDITLENS_UI) await smoke(browser);
  } finally { await browser.close(); }
})();
