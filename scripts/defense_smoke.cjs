// Against a running local demo. No FNS or model calls.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const path = require("node:path");
const fs = require("node:fs");
const root = process.env.CREDITLENS_UI || "http://127.0.0.1:8765";
const folder = process.env.SCREEN_DIR;

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport: {width: 1366, height: 768}});
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    const screenshot = async name => {
      if (folder) await page.screenshot({path: path.join(folder, name+".png")});
    };
    const noOverflow = async () => assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false
    );
    await page.goto(root);
    assert.equal(await page.inputValue("#inn"), "");
    assert.equal(await page.inputValue("#custom-mode"), "deterministic");
    assert(!(await page.isVisible("#dossier")));
    await screenshot("start");
    await page.click('[data-dialog="metrics"]');
    await page.click("#metrics summary");
    assert(await page.isVisible("#metrics .kpi"));
    await page.selectOption("#dossier", "d06_stroyproekt");
    await page.selectOption("#mode", "hybrid");
    await page.click("#metrics button[type=submit]");
    assert.match(await page.innerText(".context"), /Пример · сохранённые данные · Модель и парсер/);
    assert.equal(await page.locator("nav [aria-current]").innerText(), "Обзор");
    assert.equal(await page.locator(".match h2").innerText(), "Совпадение PDF с данными ФНС");
    assert.equal((await page.locator(".meter").innerText()).replace(/\s+/g, " "),
      "8 из 8 значений одной публикации совпадают");
    assert.equal(await page.locator(".focus-note strong").innerText(),
      "Расхождение между годовыми отчётами на 165 341 000 ₽");
    await screenshot("overview");
    await page.click("#workflow summary");
    assert.match(await page.innerText("#workflow"), /Повторная обработка парсером/);
    await page.click("#workflow a");
    assert(await page.locator("#diagnostics[open]").isVisible());
    await page.locator("#overview").scrollIntoViewIfNeeded();
    await page.getByText("Сравнить отчёты", {exact:true}).click();
    assert(page.url().endsWith("#history"));
    await page.locator('nav a[href="#memo"]').click();
    await screenshot("memo");
    await page.evaluate(() => {window.print = () => document.body.dataset.printed="yes"});
    await page.locator("#print-memo").click();
    assert.equal(await page.locator("body").getAttribute("data-printed"),"yes");
    await page.emulateMedia({media:"print"});
    assert(!(await page.locator("#overview").isVisible()));
    assert(await page.locator(".memo-report").isVisible());
    if (folder) await page.pdf({path:path.join(folder,"CreditLens-d06.pdf"), format:"A4",preferCSSPageSize:true});
    await page.emulateMedia({media:"screen"});
    await page.click('[data-dialog="metrics"]');
    await page.getByText("Все 30 решений").click();
    await page.getByText("База неустойки").click();
    await page.getByText("К досье").click();
    assert.equal(await page.locator("#dossier").inputValue(), "d06_stroyproekt");
    assert.equal(await page.locator("#mode").inputValue(),"hybrid");
    await page.goto(root+"/?dossier=d09_synth_discrepancy&mode=hybrid#reconciliation");
    assert.match(await page.locator(".match").innerText(), /Документ и данные ГИР БО/);
    assert.doesNotMatch(await page.locator(".match").innerText(), /одной публикации/);
    await page.locator(".example-editor summary").click();
    const report = await page.locator("#example-text").inputValue();
    await page.fill("#example-text", report.replace("50 000","48 000"));
    await page.getByRole("button",{name:"Сверить копию"}).click();
    assert.match(await page.locator("#reconciliation").innerText(),/совпало 7/);
    assert.match(await page.locator("#overview").innerText(),/Изменённая копия/);
    await page.locator(".example-editor summary").click();
    await page.fill("#example-text", report.replace("Единица измерения: тыс. руб.",""));
    await page.getByRole("button",{name:"Сверить копию"}).click();
    assert.match(await page.locator(".focus-note").innerText(),/единицу измерения/);
    assert.match(await page.locator("#reconciliation").innerText(), /сопоставлено 0/);
    await page.locator(".example-editor summary").click();
    await page.getByText("Открыть исходный пример").click();
    assert.match(await page.locator("#reconciliation").innerText(), /совпало 6/);
    await page.goto(root+"/court?example=1");
    assert.equal(await page.locator("#mode").inputValue(),"deterministic");
    await screenshot("act-form");
    await page.getByRole("button",{name:"Разобрать решение"}).click();
    assert.match(await page.locator(".act-facts").innerText(), /3 000 000,00/);
    assert.match(await page.locator(".act-facts").innerText(), /частично/);
    await screenshot("act-result");
    await page.locator(".act-facts a").last().click();
    assert(page.url().endsWith("#p4"));
    assert(await page.locator("#p4 mark").isVisible());
    await page.locator("#edit-act summary").click();
    const draft = await page.locator("#court_text").inputValue();
    await page.fill("#court_text", draft.replace("7800000010","***"));
    await page.getByRole("button",{name:"Разобрать решение"}).click();
    assert.match(await page.locator(".act-facts").innerText(),/Не подтверждено/);
    const sheet = await browser.newPage();
    await sheet.setContent(`<meta charset="utf-8"><body style="font:14px Arial">
      <p>Ответчик: ООО «Пример-А» (ИНН 7800000010).</p>
      <p>Сумма исковых требований составляет 10 000 000 руб.</p>
      <p>РЕШИЛ:</p>
      <p>Взыскать с ООО «Пример-А» 1 555 000 руб.</p></body>`);
    const pdf = await sheet.pdf({format:"A4"});
    await sheet.close();
    await page.goto(root+"/court");
    await page.fill("#inn","7800000010");
    await page.fill("#company","ООО «Пример-А»");
    await page.locator("#court_file").setInputFiles({
      name:"case.pdf", mimeType:"application/pdf", buffer:pdf
    });
    await page.getByRole("button",{name:"Разобрать решение"}).click();
    assert.match(await page.locator(".act-facts").innerText(),/1 555 000,00/);
    assert(await page.locator(".act-result .b-ok").isVisible());
    await page.setViewportSize({width:375,height:812});
    await noOverflow();
    await page.goto(root+"/court");
    await noOverflow();
    await page.fill("#inn","7800000010");
    await page.fill("#company","ООО «БАЛТСТРОЙМАШ»");
    const act = JSON.parse(fs.readFileSync(path.join(__dirname,
      "../data/dossiers/d10_synth_units_and_court_defendant/court_cases.json"),"utf8"))[0];
    await page.locator("#court_file").setInputFiles({
      name:"case.txt", mimeType:"text/plain", buffer:Buffer.from(act.text.replaceAll("7800000010","<***>"))
    });
    await page.getByRole("button",{name:"Разобрать решение"}).click();
    assert.match(await page.locator(".act-facts").innerText(),/Не подтверждено/);
    assert.match(await page.locator(".warning").innerText(),/ИНН/);
    await noOverflow();
    await screenshot("act-review");
    await page.goto(root+"/?dossier=d06_stroyproekt&mode=hybrid");
    await noOverflow();
    await screenshot("overview-mobile");
    await page.click("#menu");
    await page.click('[data-dialog="metrics"]');
    await noOverflow();
    await page.click("#metrics [data-close]");
    await page.click(".new-check");
    await noOverflow();
    assert(await page.isVisible("#inn"));
    await page.goto(root+"/?dossier=d06_stroyproekt&mode=hybrid");
    await page.locator("#memo").scrollIntoViewIfNeeded();
    await noOverflow();
    assert.deepEqual(errors,[]);
    console.log("OK · обзор, печать, возврат к досье, вставка и загрузка акта, скрытый ИНН");
  } finally { await browser.close(); }
})();
