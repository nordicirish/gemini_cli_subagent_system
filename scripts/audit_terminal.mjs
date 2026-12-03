#!/usr/bin/env node
// Static security audit for a Quant Terminal tree. Reads files only; never runs app code.
//   node scripts/audit_terminal.mjs [dir]          (default: quant-terminal)
//   node scripts/audit_terminal.mjs [dir] --json
// Exit 0 = no FAIL (WARNs allowed), 1 = at least one FAIL, 2 = bad input.
// Five checks mirror the install audit: dependencies/hidden files, network, filesystem,
// process/dynamic code, network binding. New domains or call sites become WARN/FAIL until
// added to the reviewed baselines below (an Owner decision).

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const json = args.includes('--json');
const dir = path.resolve(ROOT, args.find((a) => !a.startsWith('--')) || 'quant-terminal');
if (!fs.existsSync(path.join(dir, 'server.js'))) { console.error(`No server.js in ${dir}`); process.exit(2); }

// ---------- reviewed baselines ----------
const DOMAINS = {
  market: ['api.binance.com', 'api.binance.us', 'fapi.binance.com', 'data-api.binance.vision', 'stream.binance.com', 'fstream.binance.com', 'data-stream.binance.vision',
    'api.exchange.coinbase.com', 'api.kraken.com', 'api.nasdaq.com', 'www.nasdaq.com', 'query1.finance.yahoo.com', 'query2.finance.yahoo.com', 'api.coingecko.com',
    'api.bybit.com', 'openapi.blofin.com', 'api.derivws.com', 'nfs.faireconomy.media'],
  keyedOptIn: ['data.alpaca.markets', 'api.massive.com', 'api-fxpractice.oanda.com', 'api-fxtrade.oanda.com'],
  news: ['cointelegraph.com', 'decrypt.co'],
  alerts: ['api.telegram.org'],
  local: ['localhost', '127.0.0.1'],
  linksOnly: ['part-timequant.com', 'www.part-timequant.com', 'nodejs.org', 'www.tradingview.com', 'www.w3.org', 'www.apache.org', 'github.com'],
  // Known upstream hosts that were removed locally: WARN if an upstream update brings them back.
  removedByPatch: ['fonts.googleapis.com', 'fonts.gstatic.com', 'www.skool.com'],
};
const KNOWN = new Map(Object.entries(DOMAINS).flatMap(([k, v]) => v.map((d) => [d, k])));
// Reviewed child_process / dynamic-import sites (file -> reason).
const PROCESS_OK = {
  'server.js': 'spawn: open browser (cmd /c start | open | xdg-open); import(): custom/ indicators',
  'lib/proxy.js': 'spawn: relaunch self with NODE_USE_ENV_PROXY=1',
  'scripts/check.js': 'spawnSync: run node --test, doctor, smoke',
  'scripts/launch.js': 'spawn: detached server.js + open browser',
  'scripts/smoke.js': 'spawn: temporary server.js for smoke test',
  'public/js/app.js': 'import(): /custom/ indicators in the browser',
};
const HOME_OK = { 'lib/ptq.js': 'reads ~/.ptq/license.json or ~/.trading-os/license.json (PTQ lease, sent only to local PTQ)' };
const EXEC_EXT = /\.(exe|dll|so|dylib|node|bin|com|msi|scr|ps1|vbs|jar|wasm|bat|cmd|command|sh)$/i;
const ALLOWED_SCRIPTS = new Set(['start.bat', 'start.command', 'start.sh']);

// ---------- walk ----------
const files = [];
(function walk(d) {
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    const full = path.join(d, e.name);
    const rel = path.relative(dir, full).replace(/\\/g, '/');
    if (e.isSymbolicLink()) { files.push({ rel, full, link: true }); continue; }
    if (e.isDirectory()) { if (rel !== 'data' && rel !== 'node_modules') walk(full); continue; }
    files.push({ rel, full });
  }
})(dir);
const isCode = (r) => /\.(m?js|html|css)$/.test(r);
const scanned = files.filter((f) => !f.link && isCode(f.rel) && !/^(public\/vendor|test|examples)\//.test(f.rel));
const text = Object.fromEntries(scanned.map((f) => [f.rel, fs.readFileSync(f.full, 'utf8')]));
const lineOf = (src, idx) => src.slice(0, idx).split('\n').length;
function find(re, filesMap = text) {
  const out = [];
  for (const [rel, src] of Object.entries(filesMap)) {
    for (const m of src.matchAll(new RegExp(re.source, re.flags.includes('g') ? re.flags : re.flags + 'g'))) out.push({ rel, line: lineOf(src, m.index), m: m[0], g: m });
  }
  return out;
}

const report = [];
const add = (name, status, notes) => report.push({ name, status, notes });

// 1. Dependencies & hidden files
{
  const notes = []; let status = 'PASS';
  const pkg = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8'));
  for (const k of ['dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies', 'bundledDependencies'])
    if (pkg[k] && Object.keys(pkg[k]).length) { status = 'FAIL'; notes.push(`package.json: ${k} present (${Object.keys(pkg[k]).join(', ')})`); }
  for (const s of ['preinstall', 'install', 'postinstall', 'prepare', 'prepublish', 'preprepare', 'postprepare'])
    if (pkg.scripts?.[s]) { status = 'FAIL'; notes.push(`package.json: lifecycle script "${s}": ${pkg.scripts[s]}`); }
  for (const f of files) {
    if (f.link) { status = 'FAIL'; notes.push(`${f.rel}: symbolic link`); continue; }
    const base = path.basename(f.rel);
    if (EXEC_EXT.test(base) && !ALLOWED_SCRIPTS.has(f.rel)) { status = 'FAIL'; notes.push(`${f.rel}: executable/binary file type`); }
    const head = Buffer.alloc(4); const fd = fs.openSync(f.full, 'r'); fs.readSync(fd, head, 0, 4, 0); fs.closeSync(fd);
    if (head.subarray(0, 2).toString() === 'MZ' || head.toString('hex') === '7f454c46' || ['feedface', 'feedfacf', 'cefaedfe', 'cffaedfe', 'cafebabe'].includes(head.toString('hex'))) { status = 'FAIL'; notes.push(`${f.rel}: native binary header`); }
    if (base.startsWith('.') && !['.gitignore'].includes(base) && !f.rel.startsWith('.github/')) { if (status === 'PASS') status = 'WARN'; notes.push(`${f.rel}: unexpected hidden file`); }
  }
  for (const [rel, src] of Object.entries(text)) {
    if (/atob\(|Buffer\.from\([^)]*['"]base64['"]|(\\x[0-9a-f]{2}){8,}|String\.fromCharCode\((\s*\d+\s*,){8,}/i.test(src)) { if (status === 'PASS') status = 'WARN'; notes.push(`${rel}: possible encoded/obfuscated payload`); }
  }
  const vendor = files.filter((f) => f.rel.startsWith('public/vendor/') && f.rel.endsWith('.js'));
  for (const v of vendor) {
    const h = fs.readFileSync(v.full, 'utf8').slice(0, 300);
    const m = /Lightweight Charts\S* v([\d.]+)/.exec(h);
    notes.push(`${v.rel}: minified vendor ${m ? `TradingView Lightweight Charts v${m[1]} (Apache-2.0)` : 'UNIDENTIFIED'}`);
    if (!m) status = 'FAIL';
  }
  add('Dependencies & hidden files', status, notes);
}

// 2. Network activity
{
  const notes = []; let status = 'PASS';
  const hosts = new Map();
  for (const h of find(/(?:https?|wss?):\/\/([A-Za-z0-9.-]+\.[A-Za-z]{2,}|localhost|127\.0\.0\.1)/)) {
    const d = h.g[1].toLowerCase();
    if (!hosts.has(d)) hosts.set(d, []);
    hosts.get(d).push(`${h.rel}:${h.line}`);
  }
  for (const [d, where] of [...hosts].sort()) {
    const cat = KNOWN.get(d);
    if (!cat) { status = 'FAIL'; notes.push(`UNREVIEWED ${d} @ ${where.slice(0, 3).join(', ')}`); }
    else if (cat === 'removedByPatch') { if (status === 'PASS') status = 'WARN'; notes.push(`${d} present (removed locally: take it out again) @ ${where[0]}`); }
  }
  notes.push(`${hosts.size} hosts: ${Object.keys(DOMAINS).map((k) => `${k} ${[...hosts.keys()].filter((d) => KNOWN.get(d) === k).length}`).join(', ')}`);
  for (const p of find(/method:\s*["'`](POST|PUT|PATCH|DELETE)["'`]/)) {
    const r = p.rel;
    const okPost = r === 'lib/alerts.js' || r === 'server.js' || r === 'lib/ptq.js' || r.startsWith('public/') || r.startsWith('scripts/');
    if (!okPost) { status = 'FAIL'; notes.push(`unexpected outbound ${p.g[1]} @ ${r}:${p.line}`); }
  }
  notes.push('outbound POST only: alert webhooks/Telegram (lib/alerts.js, server.js webhook-test) and local PTQ (lib/ptq.js); browser POSTs go to the local server');
  if (find(/sendBeacon|navigator\.sendBeacon|analytics|gtag\(|mixpanel|segment\.io|sentry/i).length) { status = 'FAIL'; notes.push('telemetry/analytics pattern found'); }
  add('Network activity', status, notes);
}

// 3. Filesystem access
{
  const notes = []; let status = 'PASS';
  for (const h of find(/os\.homedir\(\)|process\.env\.(HOME|USERPROFILE|APPDATA|LOCALAPPDATA)\b/)) {
    if (HOME_OK[h.rel]) { if (status === 'PASS') status = 'WARN'; notes.push(`${h.rel}:${h.line} ${HOME_OK[h.rel]}`); }
    else { status = 'FAIL'; notes.push(`${h.rel}:${h.line} unreviewed home-directory access`); }
  }
  for (const h of find(/(\.ssh\b|(?<![\w.])\.env\b|wallet|keychain|Login Data|\.aws\b|\.npmrc|id_rsa|AppData)/)) {
    if (h.rel.startsWith('public/') && /wallet/i.test(h.m)) continue;
    status = 'FAIL'; notes.push(`${h.rel}:${h.line} sensitive path reference "${h.m}"`);
  }
  for (const h of find(/fs\.\w+(?:Sync)?\([^)]*\.\.[/\\]/)) { status = 'FAIL'; notes.push(`${h.rel}:${h.line} parent-directory file access`); }
  const fsFiles = [...new Set(find(/\bfs\.(?:read|write|rm|unlink|rename|mkdir|readdir|stat|createReadStream|open)\w*\(/).map((h) => h.rel))];
  notes.push(`fs used in: ${fsFiles.join(', ')}`);
  if (!/startsWith\(baseDir \+ path\.sep\)/.test(text['server.js'] || '')) { status = 'FAIL'; notes.push('server.js: static path-traversal guard missing'); }
  add('Filesystem access', status, notes);
}

// 4. Process execution & dynamic code
{
  const notes = []; let status = 'PASS';
  for (const h of find(/\beval\s*\(|new\s+Function\s*\(|\bvm\.(run|Script|compile)|require\(\s*[^'"\s]/)) { status = 'FAIL'; notes.push(`${h.rel}:${h.line} dynamic code: ${h.m}`); }
  for (const h of find(/child_process|\bimport\(\s*[^'"\s]/)) {
    if (PROCESS_OK[h.rel]) notes.push(`${h.rel}:${h.line} ${h.m.replace(/\s+/g, '')} — ${PROCESS_OK[h.rel]}`);
    else { status = 'FAIL'; notes.push(`${h.rel}:${h.line} unreviewed ${h.m}`); }
  }
  for (const s of ALLOWED_SCRIPTS) {
    const p = path.join(dir, s); if (!fs.existsSync(p)) continue;
    const cmds = fs.readFileSync(p, 'utf8').split(/\r?\n/).filter((l) => l.trim() && !/^\s*(#|rem\b|@echo off)/i.test(l));
    const ok = cmds.every((l) => /^(cd [^;&|]*(&& )?)?node server\.js --open$|^cd \/d "%~dp0"$|^pause$|^cd "\$\(dirname "\$0"\)" && node server\.js --open$/.test(l.trim()));
    if (!ok) { status = 'FAIL'; notes.push(`${s}: unexpected commands: ${cmds.join(' | ')}`); }
    else notes.push(`${s}: cd to own folder, node server.js --open`);
  }
  if (/\/api\/custom/.test(text['server.js'] || '')) { if (status === 'PASS') status = 'WARN'; notes.push('server.js: custom indicators are JS the server imports and runs (by design; POST /api/custom is gated by Host + x-qt header + same-origin)'); }
  add('Process execution & dynamic code', status, notes);
}

// 5. Network binding
{
  const notes = []; let status = 'PASS';
  const src = text['server.js'] || '';
  const m = /const HOST = process\.env\.HOST \|\| ["']([^"']+)["']/.exec(src);
  if (!m) { status = 'FAIL'; notes.push('server.js: HOST default not found'); }
  else if (m[1] === '0.0.0.0' || m[1] === '::') { status = 'WARN'; notes.push(`server.js:${lineOf(src, m.index)} binds ${m[1]} (all interfaces)`); }
  else notes.push(`server.js:${lineOf(src, m.index)} default bind ${m[1]} (HOST env var can override)`);
  if (!/x-qt/.test(src) || !/okHosts/.test(src)) { status = 'FAIL'; notes.push('server.js: Host allowlist / x-qt write guard missing'); }
  else notes.push('Host-header allowlist (DNS-rebinding defence) + x-qt header and same-origin check on writes');
  if (!/script-src 'self'/.test(src)) { if (status === 'PASS') status = 'WARN'; notes.push('CSP script-src self missing'); }
  add('Network binding & exposure', status, notes);
}

if (json) console.log(JSON.stringify({ dir, report }, null, 2));
else {
  console.log(`Static security audit: ${dir}\n`);
  for (const r of report) { console.log(`${r.status.padEnd(4)}  ${r.name}`); for (const n of r.notes) console.log(`        - ${n}`); }
}
process.exit(report.some((r) => r.status === 'FAIL') ? 1 : 0);
