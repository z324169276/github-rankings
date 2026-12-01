// 专家包专用零依赖 ZIP 打包：与 pack.mjs 相同，但允许 .codebuddy-plugin 这类点开头目录。
// 用法：node pack-expert.mjs <源目录> <输出zip>
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

const CRC_TABLE = (() => {
  const t = new Int32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c;
  }
  return t;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function dosTime(d) {
  const time = (d.getHours() << 11) | (d.getMinutes() << 5) | (d.getSeconds() >> 1);
  const date = ((d.getFullYear() - 1980) << 9) | ((d.getMonth() + 1) << 5) | d.getDate();
  return { time, date };
}

const SKIP_DIRS = new Set(['__MACOSX', '__pycache__', '.git', '.idea', '.vscode', 'node_modules', '_报告']);
const SKIP_FILES = new Set(['.DS_Store', 'Thumbs.db']);
const KEEP_DOT = new Set(['.codebuddy-plugin']);

function walk(dir, base = '') {
  const out = [];
  for (const name of fs.readdirSync(dir).sort()) {
    if (SKIP_DIRS.has(name) || SKIP_FILES.has(name)) continue;
    if (name.startsWith('.') && !KEEP_DOT.has(name)) continue;
    if (name.endsWith('.pyc') || name.endsWith('.pyo')) continue;
    const full = path.join(dir, name);
    const rel = base ? `${base}/${name}` : name;
    const st = fs.statSync(full);
    if (st.isDirectory()) out.push(...walk(full, rel));
    else if (st.isFile()) out.push({ full, rel, st });
  }
  return out;
}

const [srcDir, outZip] = process.argv.slice(2);
if (!srcDir || !outZip) {
  console.error('用法：node pack-expert.mjs <源目录> <输出zip>');
  process.exit(2);
}

const rootName = path.basename(path.resolve(srcDir));
const files = walk(path.resolve(srcDir));
const local = [];
const central = [];
let offset = 0;

for (const f of files) {
  const name = `${rootName}/${f.rel}`;
  const raw = fs.readFileSync(f.full);
  const deflated = zlib.deflateRawSync(raw, { level: 9 });
  const useStored = deflated.length >= raw.length;
  const data = useStored ? raw : deflated;
  const method = useStored ? 0 : 8;
  const crc = crc32(raw);
  const nameBuf = Buffer.from(name, 'utf8');
  const { time, date } = dosTime(f.st.mtime);

  const lh = Buffer.alloc(30);
  lh.writeUInt32LE(0x04034b50, 0);
  lh.writeUInt16LE(20, 4);
  lh.writeUInt16LE(0x0800, 6);
  lh.writeUInt16LE(method, 8);
  lh.writeUInt16LE(time, 10);
  lh.writeUInt16LE(date, 12);
  lh.writeUInt32LE(crc, 14);
  lh.writeUInt32LE(data.length, 18);
  lh.writeUInt32LE(raw.length, 22);
  lh.writeUInt16LE(nameBuf.length, 26);
  lh.writeUInt16LE(0, 28);
  local.push(lh, nameBuf, data);

  const ch = Buffer.alloc(46);
  ch.writeUInt32LE(0x02014b50, 0);
  ch.writeUInt16LE(20, 4);
  ch.writeUInt16LE(20, 6);
  ch.writeUInt16LE(0x0800, 8);
  ch.writeUInt16LE(method, 10);
  ch.writeUInt16LE(time, 12);
  ch.writeUInt16LE(date, 14);
  ch.writeUInt32LE(crc, 16);
  ch.writeUInt32LE(data.length, 20);
  ch.writeUInt32LE(raw.length, 24);
  ch.writeUInt16LE(nameBuf.length, 28);
  ch.writeUInt16LE(0, 30);
  ch.writeUInt16LE(0, 32);
  ch.writeUInt16LE(0, 34);
  ch.writeUInt16LE(0, 36);
  ch.writeUInt32LE(0, 38);
  ch.writeUInt32LE(offset, 42);
  central.push(ch, nameBuf);

  offset += lh.length + nameBuf.length + data.length;
}

const cdBuf = Buffer.concat(central);
const eocd = Buffer.alloc(22);
eocd.writeUInt32LE(0x06054b50, 0);
eocd.writeUInt16LE(0, 4);
eocd.writeUInt16LE(0, 6);
eocd.writeUInt16LE(files.length, 8);
eocd.writeUInt16LE(files.length, 10);
eocd.writeUInt32LE(cdBuf.length, 12);
eocd.writeUInt32LE(offset, 16);
eocd.writeUInt16LE(0, 20);

fs.writeFileSync(outZip, Buffer.concat([...local, cdBuf, eocd]));
console.log(`已打包 ${files.length} 个文件 -> ${outZip} (${fs.statSync(outZip).size} 字节)`);
for (const f of files) console.log(`  ${rootName}/${f.rel}`);
