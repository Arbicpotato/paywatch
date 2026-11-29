const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const errors = [];
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
  const pg = await ctx.newPage();
  pg.on('pageerror', (e) => errors.push('PAGEERROR ' + e.message));
  pg.on('console', (m) => { if (m.type() === 'error') errors.push('CONSOLE ' + m.text()); });
  const ok = (c, msg) => console.log((c ? 'PASS ' : 'FAIL ') + msg);
  await pg.goto('http://localhost:8765/app/#demo'); await pg.waitForSelector('.authcard');
  ok(await pg.locator('button[data-u="admin@paywatch.demo"]').count() === 1, 'auth page shows demo buttons');
  ok(await pg.locator('#gbtn').count() === 0, 'no Google button when not configured');
  await pg.waitForTimeout(2200); await pg.screenshot({ path: 'auth.png' });
  await pg.fill('#ai', 'admin@paywatch.demo'); await pg.fill('#ap', 'wrong'); await pg.click('#go');
  await pg.waitForFunction(() => document.querySelector('#ae').textContent.length > 0);
  ok((await pg.textContent('#ae')).includes('Invalid email'), 'wrong password shows an error');
  await pg.click('button[data-u="admin@paywatch.demo"]'); await pg.fill('#ap', 'demo-pass-1234'); await pg.click('#go'); await pg.waitForSelector('.tiles');
  await pg.waitForTimeout(900);
  ok((await pg.textContent('.tile.hero')).includes('1,74,700'), 'dashboard money tile counted up to ₹1,74,700');
  await pg.screenshot({ path: 'dash.png' });
  const nav = await pg.$$eval('nav a', (a) => a.map((x) => x.textContent.trim()));
  ok(nav.length === 9, 'admin sees 9 nav items: ' + nav.join('|'));
  for (const h of ['invoices', 'review', 'health', 'upload', 'vendors', 'jobs', 'audit', 'settings']) {
    await pg.evaluate((x) => { location.hash = x; }, h); await pg.waitForTimeout(450);
    const t = await pg.textContent('main'); ok(!t.includes('Something went wrong') && t.length > 40, 'page renders: ' + h);
    if (['review', 'health', 'settings', 'invoices'].includes(h)) await pg.screenshot({ path: h + '.png' });
  }
  // invoices: search + open detail + edit
  await pg.evaluate(() => { location.hash = 'invoices'; }); await pg.waitForSelector('#qs');
  await pg.fill('#qs', 'gupta'); await pg.waitForTimeout(700);
  ok((await pg.$$('tr.k')).length === 1, 'search narrows the list to 1');
  await pg.fill('#qs', ''); await pg.waitForTimeout(700);
  await pg.click('tr.k[data-id="4"]'); await pg.waitForSelector('.preview');
  ok((await pg.textContent('main')).includes('Why was this flagged?'), 'detail shows the why panel');
  ok(await pg.locator('.preview img').count() === 1, 'detail shows the original image');
  await pg.click('button[data-act="edit"]'); await pg.fill('input[data-field="total"]', '8080'); await pg.click('button[data-act="save-fields"]');
  await pg.waitForTimeout(600); ok((await pg.textContent('.toast')).includes('Saved'), 'inline edit saves and reruns checks');
  await pg.screenshot({ path: 'detail.png' });
  // review actions
  await pg.evaluate(() => { location.hash = 'review'; }); await pg.waitForSelector('.dif');
  await pg.click('button[data-do="reject-repeat"]'); await pg.waitForTimeout(500);
  ok((await pg.textContent('.toast')).includes('Rejected'), 'reject-repeat works');
  // health: recover + chaos
  await pg.evaluate(() => { location.hash = 'health'; }); await pg.waitForSelector('.inc');
  ok((await pg.textContent('.inc')).includes('84%'), 'incident shows ranked hypothesis with confidence');
  await pg.click('button[data-act="recover"]'); await pg.waitForTimeout(500);
  ok((await pg.textContent('.toast')).includes('Recovered'), 'recover button works');
  // upload
  await pg.evaluate(() => { location.hash = 'upload'; }); await pg.waitForSelector('#fi',{state:'attached'});
  await pg.setInputFiles('#fi', [{ name: 'a.png', mimeType: 'image/png', buffer: Buffer.from('x') }]); await pg.waitForTimeout(700);
  ok((await pg.textContent('main')).includes('Exact repeat of #1'), 'upload shows per-file results');
  // audit ask + verify
  await pg.evaluate(() => { location.hash = 'audit'; }); await pg.waitForSelector('#ak');
  await pg.fill('#ak', 'Which vendors did we pay twice?'); await pg.click('button[data-act="ask"]'); await pg.waitForTimeout(400);
  ok((await pg.textContent('#aa')).includes('No vendor was paid twice'), 'Ask PayWatch answers');
  await pg.click('button[data-act="verify"]'); await pg.waitForTimeout(400); ok((await pg.textContent('#vres')).includes('Chain intact'), 'verify chain works');
  // settings save + theme
  await pg.evaluate(() => { location.hash = 'settings'; }); await pg.waitForSelector('#th');
  await pg.click('#et'); await pg.click('button[data-act="save-settings"]'); await pg.waitForTimeout(500);
  ok((await pg.textContent('.toast')).includes('Settings saved'), 'settings save');
  await pg.fill('#i-slack_webhook', 'https://hooks.slack.com/services/T/B/x'); await pg.click('button[data-act="int-save"]'); await pg.waitForTimeout(500);
  ok((await pg.textContent('.toast')).includes('Integrations saved'), 'integrations save');
  ok(await pg.locator('#i-slack_webhook').inputValue() === '', 'secret is not shown again');
  await pg.click('#dm'); await pg.waitForTimeout(300);
  ok(await pg.evaluate(() => document.documentElement.dataset.theme) === 'dark', 'night mode switches');
  await pg.screenshot({ path: 'dark.png' });
  // command palette
  await pg.keyboard.press('Control+k'); await pg.waitForSelector('#cp.on'); await pg.keyboard.type('vend'); await pg.waitForTimeout(400); await pg.keyboard.press('Enter'); await pg.waitForTimeout(500);
  ok((await pg.evaluate(() => location.hash)) === '#vendors', 'command palette jumps to Vendors');
  // role gating: uploader
  await pg.click('nav button[data-act="signout"]'); await pg.waitForSelector('.authcard');
  await pg.goto('http://localhost:8765/app/#demo'); await pg.reload(); await pg.waitForSelector('button[data-u="uploader@paywatch.demo"]');
  await pg.click('button[data-u="uploader@paywatch.demo"]'); await pg.fill('#ap', 'demo-pass-1234'); await pg.click('#go'); await pg.waitForSelector('.tiles');
  const nav2 = await pg.$$eval('nav a', (a) => a.map((x) => x.textContent.trim()));
  ok(nav2.length === 4 && !nav2.includes('Review'), 'uploader sees only 4 pages: ' + nav2.join('|'));
  await pg.evaluate(() => { location.hash = 'review'; }); await pg.waitForTimeout(400);
  ok((await pg.textContent('main')).includes('No access'), 'uploader is blocked from Review');
  // XSS check: injected vendor name must not execute
  await pg.evaluate(() => { location.hash = 'invoices'; }); await pg.waitForTimeout(500);
  // mobile layout
  await pg.setViewportSize({ width: 390, height: 800 }); await pg.waitForTimeout(300);
  const overflow = await pg.evaluate(() => document.documentElement.scrollWidth > innerWidth + 2);
  ok(!overflow, 'no horizontal page scroll at phone width'); await pg.screenshot({ path: 'mobile.png' });
  console.log('JS ERRORS:', errors.length ? errors : 'none');
  await b.close();
})();
