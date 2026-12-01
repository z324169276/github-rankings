// 可信输入驱动：用 CDP Input.* 派发真实事件（Radix 等组件只认真实事件）。
// 用法：
//   node ui.mjs clickxy <selector> [index]
//   node ui.mjs key <key> [count]      # 例如 ArrowDown / Enter / Escape
//   node ui.mjs type <selector> <text>
//   node ui.mjs rect <selector> [index]
import fs from 'node:fs';

const PORT = Number(process.env.WB_CDP_PORT || 9222);
const BASE = `http://127.0.0.1:${PORT}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const targets = await (await fetch(`${BASE}/json/list`)).json();
const pinned = (() => { try { return fs.readFileSync(new URL('.target', import.meta.url), 'utf8').trim(); } catch { return ''; } })();
const pages = targets.filter((t) => t.type === 'page');
const page = pages.find((t) => t.id === pinned) || pages.find((t) => /^https?:/.test(t.url)) || pages[0];
if (!page) throw new Error('没有可用页面');

const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((res, rej) => {
  ws.addEventListener('open', res, { once: true });
  ws.addEventListener('error', () => rej(new Error('WS 连接失败')), { once: true });
});
let nextId = 0;
const pending = new Map();
ws.addEventListener('message', (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const { resolve, reject } = pending.get(m.id);
    pending.delete(m.id);
    m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
  }
});
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++nextId;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});

await send('Runtime.enable');
await send('Page.enable');

async function evaluate(expression) {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'eval 失败');
  return r.result.value;
}

const [cmd, ...args] = process.argv.slice(2);
const sel = args[0];
const idx = Number(args[1] || 0);
const js = (s, i) => `(()=>{const els=document.querySelectorAll(${JSON.stringify(s)});const e=els[${i}];if(!e)return null;e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,h:r.height,txt:(e.innerText||e.value||'').slice(0,40)};})()`;

if (cmd === 'rect') {
  console.log(JSON.stringify(await evaluate(js(sel, idx))));
} else if (cmd === 'clickxy') {
  const r = await evaluate(js(sel, idx));
  if (!r) throw new Error('找不到元素：' + sel);
  const p = { x: Math.round(r.x), y: Math.round(r.y), button: 'left', clickCount: 1 };
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', ...p });
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', ...p });
  await sleep(60);
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...p });
  await sleep(1200);
  console.log(`已点击 @${p.x},${p.y} ${r.txt}`);
} else if (cmd === 'key') {
  const key = args[0];
  const times = Number(args[1] || 1);
  const codes = { ArrowDown: 40, ArrowUp: 38, Enter: 13, Escape: 27, Tab: 9, Backspace: 8 };
  for (let i = 0; i < times; i++) {
    for (const type of ['keyDown', 'keyUp']) {
      await send('Input.dispatchKeyEvent', {
        type,
        key,
        code: key,
        windowsVirtualKeyCode: codes[key] || 0,
        nativeVirtualKeyCode: codes[key] || 0,
        text: key.length === 1 ? key : undefined,
      });
    }
    await sleep(250);
  }
  await sleep(600);
  console.log(`已按键 ${key} × ${times}`);
} else if (cmd === 'type') {
  const text = args.slice(1).join(' ');
  await evaluate(js(sel, idx));
  const p = await evaluate(js(sel, idx));
  const m = { x: Math.round(p.x), y: Math.round(p.y), button: 'left', clickCount: 1 };
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', ...m });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...m });
  await send('Input.insertText', { text });
  await sleep(500);
  console.log('已输入：' + text);
} else {
  console.log('用法：clickxy <selector> [i] | key <key> [n] | type <selector> <text> | rect <selector> [i]');
}

ws.close();
