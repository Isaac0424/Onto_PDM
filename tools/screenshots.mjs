// README 캡처 화면 생성. 저장소 루트에서 실행: node tools/screenshots.mjs
// 먼저 `node tools/dev-pdm.mjs`(파일 서버 8788 · 백엔드 8100 · 웹 5173)를 띄워 두고, 서버 DB에 CAD(Body HCR12A)가 올라가 있어야 한다.
// 웹 주소가 다르면 PDM_WEB_BASE=http://localhost:5174 처럼 준다. Playwright는 web/node_modules 의 것을 쓴다(Windows는 설치된 Edge).
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(path.join(here, '../web/package.json'))('@playwright/test');
const out = path.resolve(here, '../docs/images');
const base = process.env.PDM_WEB_BASE || 'http://localhost:5173';

const browser = await chromium.launch({ channel: process.platform === 'win32' ? 'msedge' : undefined });
const ctx = await browser.newContext({ viewport: { width: 1500, height: 900 }, deviceScaleFactor: 1 });
const page = await ctx.newPage();
const shot = async name => { await page.screenshot({ path: path.join(out, `${name}.png`) }); console.log('ok', name); };

// 메인: CAD 스튜디오. 서버 DB의 CAD가 자동으로 열리고 형상 분석(제조 순서 · 볼트 종류)이 끝날 때까지 기다린다
await page.goto(base + '/');
await page.locator('canvas').first().waitFor({ timeout: 60_000 });
await page.waitForTimeout(Number(process.env.PDM_STUDIO_WAIT_MS || 45_000));
await shot('studio');

// 조립 규칙 목록과 상세 (PDM 규칙집, 백엔드 /rulebook/*)
await page.goto(base + '/rules');
await page.getByRole('heading', { level: 1 }).first().waitFor();
await page.waitForTimeout(1500);
await shot('rules');
await browser.close();
