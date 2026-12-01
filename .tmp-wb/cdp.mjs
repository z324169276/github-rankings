// 极简 CDP 驱动：通过 Edge 的远程调试端口操作页面。零依赖（Node 内置 fetch / WebSocket）。
// 用法：
//   node cdp.mjs launch                      启动 Edge（由外部调用，这里只做提示）
//   node cdp.mjs open <url>
//   node cdp.mjs url
//   node cdp.mjs text [maxLen]                输出页面可见文本
//   node cdp.mjs html [maxLen]
//   node cdp.mjs shot <file.png>
//   node cdp.mjs click <selector>
//   node cdp.mjs clicktext <文字>
//   node cdp.mjs type <selector> <文本>
//   node cdp.mjs upload <selector> <文件路径>
//   node cdp.mjs eval <js 表达式>
//   node cdp.mjs inputs                       列出页面上所有 input/button
import fs from 'node:fs';

const PORT = Number(process.env.WB_CDP_PORT || 9222);
const BASE = `http://127.0.0.1:${PORT}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function listTargets() {
  const res = await fetch(`${BASE}/json/list`);
  return res.json();
}

async function newTarget(url) {
  const res = await fetch(`${BASE}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' });
  if (!res.ok) throw new Error(`新建标签页失败：HTTP ${res.status}`);
  return res.json();
}

async function connectTo(target) {
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('WebSocket 连接失败')), { once: true });
  });

  let nextId = 0;
  const pending = new Map();
  ws.addEventListener('message', (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    }
  });

  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++nextId;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });

  await send('Page.enable');
  await send('Runtime.enable');
  await send('DOM.enable');
  return { send, close: () => ws.close(), pageId: target.id };
}

const TARGET_FILE = new URL('.target', import.meta.url);
const isRealPage = (t) => /^https?:/.test(t.url || '');

function readPinnedTargetId() {
  try {
    return fs.readFileSync(TARGET_FILE, 'utf8').trim();
  } catch {
    return '';
  }
}

function pinTargetId(id) {
  try {
    fs.writeFileSync(TARGET_FILE, String(id || ''));
  } catch {}
}

async function connect(matchUrl) {
  const targets = (await listTargets()).filter((t) => t.type === 'page');
  const pinned = readPinnedTargetId();
  let page = null;
  if (matchUrl) page = targets.find((t) => (t.url || '').includes(matchUrl));
  if (!page && pinned) page = targets.find((t) => t.id === pinned);
  if (!page) page = targets.find(isRealPage);
  if (!page) page = targets.find((t) => t.type === 'page');
  if (!page) throw new Error('没有可用的页面目标，Edge 是否以 --remote-debugging-port 启动？');
  pinTargetId(page.id);
  return connectTo(page);
}

async function evaluate(send, expression) {
  const res = await send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (res.exceptionDetails) {
    throw new Error(res.exceptionDetails.exception?.description || '页面执行出错');
  }
  return res.result.value;
}

async function querySelectorNode(send, selector) {
  const { root } = await send('DOM.getDocument', { depth: -1, pierce: true });
  const { nodeId } = await send('DOM.querySelector', { nodeId: root.nodeId, selector });
  if (!nodeId) throw new Error(`找不到元素：${selector}`);
  return nodeId;
}

const [cmd, ...args] = process.argv.slice(2);

if (cmd === 'launch') {
  console.log(`Edge 应由外部启动：--remote-debugging-port=${PORT}`);
  process.exit(0);
}

let conn = null;
if (cmd === 'open') {
  // open 先导航再连接：优先复用已在目标页的标签，否则在当前/可用的真实页面导航
  const url = args[0];
  if (!url) throw new Error('open 需要 URL 参数');
  const targets = (await listTargets()).filter((t) => t.type === 'page');
  const pinned = readPinnedTargetId();
  let page =
    targets.find((t) => (t.url || '').includes(url)) ||
    targets.find((t) => t.id === pinned && isRealPage(t)) ||
    targets.find(isRealPage) ||
    null;
  if (!page) {
    page = await newTarget('about:blank');
  }
  pinTargetId(page.id);
  conn = await connectTo(page);
  const { send } = conn;
  await send('Page.navigate', { url });
  await sleep(Number(process.env.WB_NAV_WAIT || 3500));
}

const { send, close } = conn || (await connect(process.env.WB_MATCH_URL || undefined));

try {
  switch (cmd) {
    case 'open': {
      console.log(await evaluate(send, 'location.href'));
      break;
    }
    case 'url':
      console.log(await evaluate(send, 'location.href'));
      break;
    case 'title':
      console.log(await evaluate(send, 'document.title'));
      break;
    case 'text': {
      const max = Number(args[0] || 4000);
      const text = await evaluate(
        send,
        'document.body ? document.body.innerText : "(no body)"'
      );
      console.log(String(text).slice(0, max));
      break;
    }
    case 'html': {
      const max = Number(args[0] || 4000);
      console.log((await evaluate(send, 'document.documentElement.outerHTML')).slice(0, max));
      break;
    }
    case 'shot': {
      const file = args[0] || 'shot.png';
      const { data } = await send('Page.captureScreenshot', { format: 'png' });
      fs.writeFileSync(file, Buffer.from(data, 'base64'));
      console.log(file);
      break;
    }
    case 'click': {
      const selector = args[0];
      const nodeId = await querySelectorNode(send, selector);
      await send('DOM.scrollIntoViewIfNeeded', { nodeId });
      const { object } = await send('DOM.resolveNode', { nodeId });
      await send('Runtime.callFunctionOn', {
        objectId: object.objectId,
        functionDeclaration: 'function () { this.click(); }',
      });
      await sleep(2500);
      console.log(await evaluate(send, 'location.href'));
      break;
    }
    case 'clicktext': {
      const text = args[0];
      const hit = await evaluate(
        send,
        `(() => {
          const want = ${JSON.stringify(text)};
          const els = Array.from(document.querySelectorAll('button,a,[role=button],div,span,li'));
          const el = els.reverse().find(e => e.innerText && e.innerText.trim() === want)
                  || els.reverse().find(e => e.innerText && e.innerText.trim().includes(want));
          if (!el) return null;
          el.scrollIntoView({block:'center'});
          el.click();
          return el.innerText.trim().slice(0,60);
        })()`
      );
      await sleep(2500);
      console.log(hit ? `已点击：${hit}` : '未找到可点击元素');
      break;
    }
    case 'type': {
      const [selector, value] = args;
      const nodeId = await querySelectorNode(send, selector);
      await send('DOM.focus', { nodeId });
      await evaluate(send, `document.querySelector(${JSON.stringify(selector)}).value = ''`);
      for (const ch of value) {
        await send('Input.insertText', { text: ch });
      }
      console.log('已输入');
      break;
    }
    case 'upload': {
      const [selector, file] = args;
      const abs = fs.realpathSync(file);
      const nodeId = await querySelectorNode(send, selector);
      await send('DOM.setFileInputFiles', { nodeId, files: [abs] });
      await sleep(1500);
      console.log(`已设置文件：${abs}`);
      break;
    }
    case 'inputs': {
      const list = await evaluate(
        send,
        `JSON.stringify(Array.from(document.querySelectorAll('input,button,a,textarea')).slice(0,120).map(e => ({
          tag: e.tagName,
          type: e.type || '',
          name: e.name || '',
          ph: e.placeholder || '',
          text: (e.innerText || '').trim().slice(0, 40),
          cls: (e.className || '').toString().slice(0, 60)
        })), null, 1)`
      );
      console.log(list);
      break;
    }
    case 'eval':
      console.log(JSON.stringify(await evaluate(send, args.join(' ')), null, 2));
      break;
    default:
      console.log('未知命令：' + (cmd || '(空)'));
  }
} finally {
  close();
}
