import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import net from 'node:net';
import { chromium } from '@playwright/test';

const socket = net.createServer().listen(0, '127.0.0.1');
await once(socket, 'listening');
const port = socket.address().port;
await new Promise(resolve => socket.close(resolve));
const origin = `http://127.0.0.1:${port}`;
const server = spawn(process.execPath, ['node_modules/@react-router/serve/bin.js', 'build/server/index.js'], {
  env: { ...process.env, NODE_ENV: 'production', PORT: String(port), HOST: '127.0.0.1', SESSION_SECRET: 'pwa-test-only-secret' },
  stdio: ['ignore', 'pipe', 'pipe'],
});
let logs = '';
server.stdout.on('data', data => { logs += data; });
server.stderr.on('data', data => { logs += data; });
let browser;
try {
  let ready = false;
  for (let i = 0; i < 600; i++) {
    try { await fetch(origin); ready = true; break; } catch {}
    if (server.exitCode !== null) throw new Error(logs);
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.ok(ready, logs);
  const root = await fetch(origin);
  assert.equal(root.status, 200);
  assert.doesNotMatch(await root.text(), /Page Not Found/);
  console.log('PASS: GET / = 200, not app 404');
  const manifest = await (await fetch(`${origin}/manifest.webmanifest`)).json();
  for (const field of ['id', 'scope', 'start_url']) assert.equal(manifest[field], '/');
  assert.deepEqual(manifest.shortcuts.map(shortcut => shortcut.url), ['/submit-ticket', '/tickets', '/dashboard']);
  for (const icon of [...manifest.icons, ...manifest.shortcuts.flatMap(shortcut => shortcut.icons)]) {
    assert.equal((await fetch(new URL(icon.src, `${origin}/manifest.webmanifest`))).status, 200);
  }
  console.log('PASS: manifest root identity, shortcuts and icons');
  for (const [source, target] of [
    ['/it_ticket/frontend', '/'],
    ['/it_ticket/frontend/', '/'],
    ['/it_ticket/frontend/?x=1&x=2', '/?x=1&x=2'],
    ['/it_ticket/frontend/tickets?x=1', '/tickets?x=1'],
    ['/it_ticket/frontend/login?next=%2Ftickets', '/login?next=%2Ftickets'],
    ['/it_ticket/frontend//example.com', '/example.com'],
  ]) {
    const response = await fetch(`${origin}${source}`, { redirect: 'manual' });
    assert.equal(response.status, 302, source);
    assert.equal(response.headers.get('location'), target, source);
    const destination = await fetch(`${origin}${source}`);
    const equivalent = await fetch(`${origin}${target}`);
    assert.equal(destination.status, equivalent.status, source);
    if (target !== '/example.com') assert.doesNotMatch(await destination.text(), /Page Not Found/, source);
    console.log(`PASS: ${source} -> ${target}`);
  }
  const unknown = await fetch(`${origin}/not-a-real-route`);
  assert.match(await unknown.text(), /Page Not Found/);
  browser = await chromium.launch();
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(origin);
  await page.evaluate(async () => { await navigator.serviceWorker.ready; });
  await page.reload();
  await page.waitForFunction(() => navigator.serviceWorker.controller !== null);
  assert.equal(await page.evaluate(async () => new URL((await navigator.serviceWorker.getRegistration()).scope).pathname), '/');
  await page.goto(`${origin}/it_ticket/frontend/login?x=1`);
  await page.waitForURL(`${origin}/login?x=1`);
  assert.equal(await page.getByText('Page Not Found', { exact: true }).count(), 0);
  console.log('PASS: active root SW navigation follows legacy redirect');
  await page.evaluate(async () => {
    await navigator.serviceWorker.register('/sw.js', { scope: '/it_ticket/frontend/' });
    await navigator.serviceWorker.register('/sw.js', { scope: '/unrelated/' });
  });
  await page.waitForFunction(async () => Boolean((await navigator.serviceWorker.getRegistration('/it_ticket/frontend/'))?.active));
  const legacyNavigation = await page.goto(`${origin}/it_ticket/frontend/login?old=1`);
  await page.waitForURL(`${origin}/login?old=1`);
  assert.ok(legacyNavigation.fromServiceWorker());
  assert.equal(await page.getByText('Page Not Found', { exact: true }).count(), 0);
  console.log('PASS: navigation intercepted by legacy-scope NetworkOnly SW follows server redirect');
  await page.waitForFunction(async () => !(await navigator.serviceWorker.getRegistrations()).some(reg => new URL(reg.scope).pathname === '/it_ticket/frontend/'));
  await page.evaluate(async () => {
    await navigator.serviceWorker.register('/sw.js', { scope: '/it_ticket/frontend/' });
  });
  await page.goto(origin);
  await page.waitForFunction(async () => !(await navigator.serviceWorker.getRegistrations()).some(reg => new URL(reg.scope).pathname === '/it_ticket/frontend/'));
  const scopes = await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).map(reg => new URL(reg.scope).pathname));
  assert.ok(scopes.includes('/'));
  assert.ok(scopes.includes('/unrelated/'));
  console.log('PASS: root visit removes only exact legacy SW registration');
  await context.setOffline(true);
  await page.goto(`${origin}/it_ticket/frontend/`);
  await page.getByRole('heading', { name: 'Koneksi Terputus', exact: true }).waitFor();
  console.log('PASS: offline navigation uses offline shell, not app 404');
} catch (error) {
  console.error(logs.slice(-4000));
  throw error;
} finally {
  await browser?.close();
  if (server.exitCode === null) { server.kill('SIGTERM'); await once(server, 'exit'); }
}
