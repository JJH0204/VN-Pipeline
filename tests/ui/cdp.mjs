// Headless Chrome for Testing over raw CDP (Node's built-in WebSocket, no puppeteer).
// Never the owner's Chrome: $CHROME or ~/.cache/chrome-for-testing/current. Throwaway profile, killed in close().
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const CHROME = process.env.CHROME
  || `${process.env.HOME}/.cache/chrome-for-testing/current/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing`;
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function launch({ width = 1440, height = 900 } = {}) {
  if (!existsSync(CHROME)) throw new Error(`Chrome for Testing not found: ${CHROME} (see ~/AGENTS.md)`);
  const prof = mkdtempSync(join(tmpdir(), 'vn-ui-'));
  const ch = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${prof}`, '--no-first-run',
    '--no-default-browser-check', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', `--window-size=${width},${height}`, 'about:blank'],
  { stdio: 'ignore' });
  const close = async () => { try { ws?.close(); } catch {} ch.kill('SIGTERM'); await sleep(500); rmSync(prof, { recursive: true, force: true }); };
  let port, ws;
  for (let i = 0; i < 150 && !port; i++) {
    await sleep(100);
    const f = join(prof, 'DevToolsActivePort');
    if (existsSync(f)) port = readFileSync(f, 'utf8').split('\n')[0];
  }
  if (!port) { await close(); throw new Error('Chrome did not start'); }
  const t = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
  ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0;
  const pend = new Map();
  const logs = [];
  ws.addEventListener('message', (m) => {
    const d = JSON.parse(m.data);
    if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); }
    if (d.method === 'Runtime.exceptionThrown') logs.push(`exception ${d.params.exceptionDetails.exception?.description?.split('\n')[0] || d.params.exceptionDetails.text}`);
    if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') logs.push(`console ${d.params.args.map((a) => a.value ?? a.description).join(' ').slice(0, 300)}`);
    if (d.method === 'Log.entryAdded' && d.params.entry.level === 'error') logs.push(`net ${d.params.entry.text} ${d.params.entry.url || ''}`);
  });
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  await send('Page.enable'); await send('Runtime.enable'); await send('Log.enable');
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  // fake pointer lock so a clicked canvas never asks the OS for it
  await send('Page.addScriptToEvaluateOnNewDocument', { source: 'Element.prototype.requestPointerLock=function(){return Promise.resolve()};' });
  const ev = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
    return r.result?.result?.value;
  };
  const shot = async () => Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).result.data, 'base64');
  const go = async (url, wait = 3500) => { await send('Page.navigate', { url }); await sleep(wait); };
  return { send, ev, shot, go, logs, close, pid: ch.pid };
}
