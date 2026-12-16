#!/usr/bin/env node
// Captures the widget's visual states from the BUILT bundle on the hostile
// host page, so a styling change can be diffed instead of eyeballed.
//
//   node scripts/screenshot.mjs baseline   # before a change
//   node scripts/screenshot.mjs after      # after it
//
// Then compare test/screenshots/baseline/ against test/screenshots/after/.
//
// No backend is needed: the composer pushes the user bubble and shows the
// typing indicator before the network call, and the failure then renders as a
// bot message, which together exercise every gradient, shadow and blur.

import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { mkdirSync } from 'node:fs';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const label = process.argv[2] ?? 'baseline';
const outDir = join(root, 'test', 'screenshots', label);
const PORT = 5179;

const TYPES = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.json': 'application/json',
};

const server = createServer(async (req, res) => {
  // Confine reads to the repo, so a crafted path cannot escape it.
  const rel = normalize(decodeURIComponent(req.url.split('?')[0])).replace(/^(\.\.[/\\])+/, '');
  const file = join(root, rel);
  if (!file.startsWith(root)) {
    res.writeHead(403).end('forbidden');
    return;
  }
  try {
    const body = await readFile(file);
    res.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
    res.end(body);
  } catch {
    res.writeHead(404).end('not found');
  }
});

const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'mobile', width: 390, height: 844, isMobile: true, hasTouch: true },
];

const shot = (page, name) =>
  page.screenshot({ path: join(outDir, `${name}.png`) });

async function capture(browser, viewport) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: 2,
    hasTouch: viewport.hasTouch ?? false,
    isMobile: viewport.isMobile ?? false,
  });
  const page = await context.newPage();

  const failures = [];
  page.on('pageerror', (e) => failures.push(`pageerror: ${e.message.split('\n')[0]}`));

  await page.goto(`http://localhost:${PORT}/test/embed-test.html`, {
    waitUntil: 'load',
  });

  const launcher = page.locator('[data-support-widget] button').first();
  await launcher.waitFor({ state: 'visible', timeout: 15000 });
  await shot(page, `${viewport.name}-01-launcher`);

  // The host's cookie banner currently sits above the launcher and swallows
  // the click. Record that, then dismiss it so the styling states can still
  // be captured.
  const blocked = await launcher
    .click({ trial: true, timeout: 1500 })
    .then(() => false)
    .catch(() => true);
  if (blocked) {
    failures.push('launcher obscured by host cookie banner (z-index)');
    await page.click('#cookie-banner button');
  }

  await launcher.click();
  const input = page.locator('[data-support-widget] textarea');
  await input.waitFor({ state: 'visible', timeout: 15000 });
  await page.waitForTimeout(600); // settle entrance transitions
  await shot(page, `${viewport.name}-02-open-welcome`);

  // User bubble + typing indicator, both rendered before the network resolves.
  await input.fill('Can you tell me the status of my card and how to update my details?');
  await shot(page, `${viewport.name}-03-composed`);

  await page.locator('[data-support-widget] button[aria-label="Send message"]').click();
  await page.waitForTimeout(150);
  await shot(page, `${viewport.name}-04-sending`);

  // Let the request fail so the error path renders.
  await page.waitForTimeout(4000);
  await shot(page, `${viewport.name}-05-after-failure`);

  await context.close();
  return failures;
}

mkdirSync(outDir, { recursive: true });

await new Promise((resolve) => server.listen(PORT, resolve));
const browser = await chromium.launch();

const allFailures = [];
try {
  for (const viewport of VIEWPORTS) {
    const failures = await capture(browser, viewport);
    allFailures.push(...failures.map((f) => `[${viewport.name}] ${f}`));
    console.log(`  captured ${viewport.name}`);
  }
} finally {
  await browser.close();
  server.close();
}

console.log(`\n  screenshots -> test/screenshots/${label}/`);
if (allFailures.length) {
  console.log('\n  page errors observed (expected pre-fix):');
  for (const f of [...new Set(allFailures)]) console.log(`    ${f}`);
}
