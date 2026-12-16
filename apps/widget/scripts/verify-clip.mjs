import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { dirname, extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const T={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml'};
const srv=createServer(async(q,s)=>{try{const f=join(root,q.url.split('?')[0]);
 s.writeHead(200,{'Content-Type':T[extname(f)]??'text/plain'});s.end(await readFile(f));}catch{s.writeHead(404).end('nf');}});
await new Promise(r=>srv.listen(5179,r));
const b=await chromium.launch();
const p=await b.newPage({viewport:{width:1440,height:900}});
await p.goto('http://localhost:5179/test/embed-test.html?clip');
await p.waitForTimeout(500);
const read = () => p.evaluate(() => {
  const hosts=[...document.querySelectorAll('[data-support-widget]')];
  return {
    instances: hosts.length,
    allAtBodyLevel: hosts.every(h=>h.parentElement.tagName==='BODY'),
    launchers: hosts.map(h=>{
      const r=h.shadowRoot.querySelector('button').getBoundingClientRect();
      return { x:Math.round(r.x), y:Math.round(r.y),
               visible:r.width>0&&r.height>0 && r.bottom<=innerHeight && r.right<=innerWidth };
    }),
    viewport:{w:innerWidth,h:innerHeight},
  };
});

const before = await read();
// A widget trapped in the transformed ancestor scrolls away with it. One
// pinned to the viewport stays put.
await p.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
await p.waitForTimeout(400);
const after = await read();

console.log(JSON.stringify({ before, afterScroll: after }, null, 2));

const pinnedBottomRight = (l, v) => l.visible && l.y > v.h*0.7 && l.x > v.w*0.7;
const ok =
  before.allAtBodyLevel &&
  before.launchers.every(l=>pinnedBottomRight(l, before.viewport)) &&
  after.launchers.every(l=>pinnedBottomRight(l, after.viewport)) &&
  JSON.stringify(before.launchers)===JSON.stringify(after.launchers);

console.log(ok ? '\n  PASS: stays pinned to the viewport across scroll — not trapped by the transformed ancestor'
               : '\n  FAIL: widget moved with the page or is confined by its ancestor');
await b.close(); srv.close(); process.exit(ok?0:1);
