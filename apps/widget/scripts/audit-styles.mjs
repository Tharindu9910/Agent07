#!/usr/bin/env node
// Checks, in a real browser, that the shadow-DOM styling actually works:
//  - the @property registrations landed in document.head (not the shadow root)
//  - utilities that depend on them compute to real values
//  - host-page inherited styles do not leak past :host
//
//   npm run build && node scripts/audit-styles.mjs

import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 5179;
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' };

const server = createServer(async (req, res) => {
  const rel = normalize(decodeURIComponent(req.url.split('?')[0])).replace(/^(\.\.[/\\])+/, '');
  const file = join(root, rel);
  if (!file.startsWith(root)) return res.writeHead(403).end('forbidden');
  try {
    res.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
    res.end(await readFile(file));
  } catch {
    res.writeHead(404).end('not found');
  }
});

await new Promise((r) => server.listen(PORT, r));
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

await page.goto(`http://localhost:${PORT}/test/embed-test.html`, { waitUntil: 'load' });

// Deliberately do NOT dismiss the cookie banner: the launcher must be
// clickable with a host element sitting at the maximum z-index.
const launcher = page.locator('[data-support-widget] button').first();
await launcher.waitFor({ state: 'visible', timeout: 15000 });
const launcherClickable = await launcher
  .click({ trial: true, timeout: 3000 })
  .then(() => true)
  .catch(() => false);

await launcher.click({ force: !launcherClickable });
await page.locator('[data-support-widget] input[type="text"]').waitFor({ timeout: 15000 });
await page.waitForTimeout(400);

const report = await page.evaluate(() => {
  const host = document.querySelector('[data-support-widget]');
  const sr = host?.shadowRoot;
  const cs = (el) => (el ? getComputedStyle(el) : null);
  const q = (sel) => sr?.querySelector(sel);
  const propsTag = document.getElementById('sw-tw-props');

  const heading = q('h3');
  const messages = q('.overflow-y-auto');
  const bubble = q('.bg-white.rounded-2xl');

  return {
    injection: {
      propsTagInDocumentHead: propsTag?.parentElement?.tagName === 'HEAD',
      propsRuleCount: (propsTag?.textContent.match(/@property/g) ?? []).length,
      propsLeftInShadow: [...(sr?.adoptedStyleSheets ?? [])].some((s) =>
        [...s.cssRules].some((r) => r.constructor.name === 'CSSPropertyRule')
      ),
      adoptedSheetCount: sr?.adoptedStyleSheets.length ?? 0,
    },
    containingBlock: {
      hostPosition: cs(host)?.position,
      hostZIndex: cs(host)?.zIndex,
      hostParentIsBody: host?.parentElement?.tagName === 'BODY',
    },
    inheritanceLeak: {
      textTransform: cs(heading)?.textTransform,
      letterSpacing: cs(heading)?.letterSpacing,
      fontFamily: cs(heading)?.fontFamily?.slice(0, 30),
    },
    propertyDependentUtilities: {
      // `bg-gradient-to-b from-gray-50 to-white` — no inline fallback exists
      // for this one, so it is the honest test of whether @property works.
      messagesGradient: cs(messages)?.backgroundImage?.slice(0, 70),
      bubbleBoxShadow: cs(bubble)?.boxShadow?.slice(0, 50),
    },
  };
});

console.log(JSON.stringify(report, null, 2));

const checks = [
  ['@property rules hoisted to document.head', report.injection.propsTagInDocumentHead],
  ['@property rules not left in shadow root', !report.injection.propsLeftInShadow],
  ['widget renders at body level', report.containingBlock.hostParentIsBody],
  ['text-transform leak blocked', report.inheritanceLeak.textTransform === 'none'],
  ['letter-spacing leak blocked', report.inheritanceLeak.letterSpacing === 'normal'],
  [
    'gradient utility computes (no inline fallback)',
    (report.propertyDependentUtilities.messagesGradient ?? '').includes('gradient'),
  ],
  ['launcher clickable above a max z-index host banner', launcherClickable],
];

console.log();
let failed = 0;
for (const [name, ok] of checks) {
  console.log(`  ${ok ? 'PASS' : 'FAIL'}  ${name}`);
  if (!ok) failed++;
}
console.log();

await browser.close();
server.close();
process.exit(failed ? 1 : 0);
