#!/usr/bin/env node
// Reports dist/widget.js transfer size and fails if it exceeds the budget.
// The widget loads on other people's pages, so size is a product constraint.

import { brotliCompressSync, gzipSync } from 'node:zlib';
import { readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const bundle = join(root, 'dist', 'widget.js');

// Pre-redesign bundle (React 19 + axios + uuid + lucide-react), measured with
// this script. Must be measured the same way as the current figure — CLI gzip
// and node's zlib differ by ~270 B, enough to skew the reduction claim.
//
// Deliberately NOT rebaselined after the security upgrades that followed
// (axios 1.13 -> 1.20 et al pushed this to ~90.7 KB gzip). Measuring against
// the inflated figure would flatter the reduction by ~6% for work the redesign
// did not do.
const BASELINE_GZIP = 85646;

// 55% reduction target.
const BUDGET_GZIP = Math.floor(BASELINE_GZIP * 0.45);

const kib = (n) => `${(n / 1024).toFixed(1)} KiB`;

let raw;
try {
  raw = readFileSync(bundle);
} catch {
  console.error(`No bundle at dist/widget.js — run \`npm run build\` first.`);
  process.exit(1);
}

const gzip = gzipSync(raw, { level: 9 }).length;
const brotli = brotliCompressSync(raw).length;
const reduction = ((1 - gzip / BASELINE_GZIP) * 100).toFixed(1);
const headroom = BUDGET_GZIP - gzip;

console.log(`
  dist/widget.js
    raw       ${String(raw.length).padStart(7)} B   ${kib(raw.length)}
    gzip      ${String(gzip).padStart(7)} B   ${kib(gzip)}
    brotli    ${String(brotli).padStart(7)} B   ${kib(brotli)}

    baseline  ${String(BASELINE_GZIP).padStart(7)} B   ${kib(BASELINE_GZIP)}  (gzip)
    budget    ${String(BUDGET_GZIP).padStart(7)} B   ${kib(BUDGET_GZIP)}  (gzip)

    reduction ${reduction}%
    headroom  ${headroom >= 0 ? '+' : ''}${headroom} B
`);

// A second file means the host page must fetch something the embed snippet
// never references, so the widget would silently render unstyled.
const strays = ['widget.css', 'style.css'].filter((name) => {
  try {
    return statSync(join(root, 'dist', name)).isFile();
  } catch {
    return false;
  }
});

if (strays.length) {
  console.error(`  FAIL: unreferenced asset(s) emitted: ${strays.join(', ')}\n`);
  process.exit(1);
}

if (gzip > BUDGET_GZIP) {
  console.error(`  FAIL: gzip ${gzip} B exceeds budget ${BUDGET_GZIP} B by ${-headroom} B\n`);
  process.exit(1);
}

console.log(`  PASS: within budget\n`);
