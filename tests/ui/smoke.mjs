// VN Studio UI smoke test: every tab in the top navigation renders with no JS exception, console error or failed request.
//   node tests/ui/smoke.mjs [baseURL=http://127.0.0.1:8191] [screenshotDir] [WxH=1440x900]
// Start a Studio first on 127.0.0.1 (not the owner's 8190), e.g.
//   ComfyUI/Installs/ComfyUI/standalone-env/bin/python studio/server.py --port 8191 --no-autostart
// Exit code 1 on any error. Writes <screenshotDir>/<tab>.png and report.json when a directory is given.
import { mkdirSync, writeFileSync } from 'node:fs';
import { launch } from './cdp.mjs';

const [base = 'http://127.0.0.1:8191', outDir, size = '1440x900'] = process.argv.slice(2);
const [width, height] = size.split('x').map(Number);
const html = await (await fetch(base + '/')).text();
const tabs = [...html.matchAll(/href="#\/([\w-]+)" data-view=/g)].map((m) => m[1]);
if (!tabs.length) throw new Error('no tabs found in index.html');
if (outDir) mkdirSync(outDir, { recursive: true });
const b = await launch({ width, height });
const report = {};
let bad = 0;
try {
  for (const tab of tabs) {
    b.logs.length = 0;
    await b.go(`${base}/#/${tab}`, ['motion', 'extract'].includes(tab) ? 5000 : 3500);
    const shown = await b.ev(`(() => { const v = document.querySelector('#view-${tab}'); return !!v && !v.hidden && v.innerText.trim().length > 0; })()`);
    const errors = [...b.logs];
    if (!shown) errors.push(`view #view-${tab} is hidden or empty`);
    bad += errors.length;
    report[tab] = errors;
    if (outDir) writeFileSync(`${outDir}/${tab}${width < 600 ? '_phone' : ''}.png`, await b.shot());
    console.log(`${errors.length ? 'FAIL' : 'ok  '} ${tab}${errors.length ? '\n  ' + errors.join('\n  ') : ''}`);
  }
} finally {
  await b.close();
}
if (outDir) writeFileSync(`${outDir}/report${width < 600 ? '_phone' : ''}.json`, JSON.stringify(report, null, 1));
console.log(`${tabs.length} tabs, ${bad} errors`);
process.exit(bad ? 1 : 0);
