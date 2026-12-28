// Optional integration test against a running local creditlens.web_ui.
const { chromium, webkit } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

async function smoke(engine) {
  const executablePath = engine === webkit ? process.env.WEBKIT_EXECUTABLE : process.env.CHROMIUM_EXECUTABLE;
  const browser = await engine.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 980 } });
    page.setDefaultTimeout(7500);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto(process.env.CREDITLENS_UI || "http://127.0.0.1:8765");
    const dossiers = await page.locator("#dossier option").evaluateAll(opts => opts.map(o => o.value));
    assert.equal(dossiers.length, 12);
    const history = page.locator(".history");
    async function submit(label) {
      await Promise.all([page.waitForEvent("load"), page.getByRole("button", { name: label }).click()]);
      assert.equal(await history.locator("tbody tr").count(), 4);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    }
    for (const mode of ["deterministic", "llm", "hybrid"]) {
      for (const id of dossiers) {
        await page.click('[data-dialog="metrics"]');
        await page.locator("#dossier").selectOption(id);
        await page.locator("#mode").selectOption(mode);
        await submit("Открыть пример");
        const body = await history.innerText();
        async function capture(locator) {
          if (process.env.SCREEN_DIR && mode === "llm")
            await locator.screenshot({path: path.join(process.env.SCREEN_DIR, engine.name()+"-"+id.slice(0,3)+".png")});
        }
        if (id.startsWith("d06")) {
          assert(body.includes("-165 341 000") && body.includes("0710099") && body.includes("0710096"));
          await capture(history);
        }
        if (id.startsWith("d08")) assert(body.includes("2023 и 2024"));
        if (id.startsWith("d09")) {
          assert(body.includes("нет подтверждения"));
          const links = page.locator('#reconciliation a[href="#page=4"]');
          assert.equal(await links.count(), 4);
          await links.first().click();
          const source = page.locator(".original:visible");
          assert((await source.innerText()).includes("2110"));
          await capture(source);
          await source.getByText("Вернуться к сверке").click();
          assert.equal(await source.count(), 0);
        }
        if (id.startsWith("d12")) {
          const alert = page.locator("#risk details").filter({hasText: "Документ без текстового слоя"}).first();
          await alert.locator("summary").click();
          assert((await alert.innerText()).includes("OCR_REQUIRED"));
        }
      }
      console.log(engine.name(), mode, "12/12");
    }
    await page.setViewportSize({width: 390, height: 844});
    await page.goto((process.env.CREDITLENS_UI || "http://127.0.0.1:8765") + "/?dossier=d01_cek&mode=hybrid");
    assert(await page.locator(".compact").isVisible());
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    await page.locator("#menu").click();
    await page.locator('nav a[href="#court"]').click();
    await page.getByText("Текст из досье").click();
    assert((await page.locator("#court ol").innerText()).includes("РЕШИЛ"));
    await page.locator('[data-dialog="profile"]').click();
    await page.locator('#profile [data-close]').click();
    await page.locator(".new-check").click();
    assert(await page.locator("#inn").isVisible());
    assert.deepEqual(errors, []);
    if (!process.env.CREDITLENS_LIVE_FNS) return;
    page.setDefaultTimeout(260000);
    await page.setViewportSize({width: 390, height: 844});
    const id = dossiers.find(s => s.startsWith("d09"));
    const text = fs.readFileSync(path.join(__dirname, "../data/dossiers", id, "borrower_report.txt"), "utf8");
    await page.locator("#inn").fill("7714426397");
    await page.locator("#year").fill("2025");
    await page.locator("#text").fill(text.replace("СТРАНИЦА 4", "СТРАНИЦА 17"));
    await page.locator("#custom-mode").selectOption("deterministic");
    await submit("Проверить компанию");
    assert.equal(await page.locator('#reconciliation a[href="#page=17"]').count(), 4);
    await page.locator(".new-check").click();
    await page.locator("#inn").fill("7714426397");
    await page.locator("#year").fill("2024");
    await page.locator("#text").fill(text.replaceAll("7700000009", "7714426397")
      .replaceAll("2024", "2023").replaceAll("2025", "2024"));
    await page.locator("#custom-mode").selectOption("deterministic");
    await submit("Проверить компанию");
    assert((await history.innerText()).includes("2023 и 2024"));
    assert.equal(await page.locator('#reconciliation a[href="#page=4"]').count(), 4);
    await page.locator(".new-check").click();
    await page.locator("#inn").fill("7714426397");
    await page.locator("#text").fill("   ");
    await Promise.all([page.waitForEvent("load"), page.getByText("Проверить компанию").click()]);
    assert((await page.locator("body").innerText()).includes("Предварительный анализ по ИНН"));
    assert.deepEqual(errors, []);
    console.log(engine.name(), "mobile custom PASS");
  } finally { await browser.close(); }
}
(async () => { for (const engine of process.env.CHROMIUM_ONLY ? [chromium] : [chromium, webkit]) await smoke(engine); })()
  .catch(error => { console.error(error); process.exitCode = 1; });
