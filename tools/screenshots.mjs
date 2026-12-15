// README 캡처 화면 생성. web/ 안에서 실행: node ../tools/screenshots.mjs
// 개발 서버가 5174 포트에 떠 있어야 한다: node node_modules/vite/bin/vite.js --port 5174 --strictPort
import { chromium } from '@playwright/test';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const out = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../docs/images');
const base = 'http://localhost:5174';
const browser = await chromium.launch({ channel: process.platform === 'win32' ? 'msedge' : undefined });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 });
const page = await ctx.newPage();

const shots = [
  ['items', '/items', '품목'],
  ['item-bom', '/items/P0000100?tab=bom', 'HCR3A 본체'],
  ['item-docs', '/items/P0000121?tab=docs', 'J1 감속기'],
  ['request-new', '/requests/new', '새 등록 요청'],
  ['admin-requests', '/admin/requests', '등록 요청 검토'],
  ['admin-proposals', '/admin/proposals', '분류 제안 검토'],
  ['admin-publish', '/admin/publish', '그래프 발행 상태'],
];
for (const [name, p, heading] of shots) {
  await page.goto(base + p);
  await page.getByRole('heading', { level: 1, name: heading }).waitFor();
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(out, `${name}.png`) });
  console.log('ok', name);
}

// 3D 탭: 캔버스가 붙은 뒤 분해 모션이 끝날 때까지 기다린다
await page.goto(base + '/items/P0000120?tab=viewer');
await page.locator('.viewer-host canvas').first().waitFor({ timeout: 30_000 });
await page.waitForTimeout(4000);
await page.screenshot({ path: path.join(out, 'item-viewer.png') });
console.log('ok item-viewer');

// 모바일
const m = await browser.newContext({ viewport: { width: 390, height: 800 }, deviceScaleFactor: 2 });
const mp = await m.newPage();
await mp.goto(base + '/items/P0000100?tab=bom');
await mp.getByRole('heading', { level: 1 }).first().waitFor();
await mp.waitForTimeout(500);
await mp.screenshot({ path: path.join(out, 'mobile-bom.png') });
console.log('ok mobile');

await browser.close();
