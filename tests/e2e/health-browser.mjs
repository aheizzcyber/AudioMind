import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';

const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const browser = await chromium.launch({ channel: 'msedge', headless: true });

try {
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const front = process.env.AUDIOMIND_FRONTEND_URL ?? 'http://127.0.0.1:5173';
  const [account] = JSON.parse(await readFile(new URL('../../.cache/phase08-accounts.json', import.meta.url), 'utf8'));
  const login = await page.request.post(front + '/api/v1/auth/login', { data: { identifier: account.username, password: account.password } });
  assert.equal(login.status(), 200);
  const healthResponse = page.waitForResponse((response) => response.url() === new URL('/api/v1/health', front).href);
  await page.goto(front);
  await page.getByRole('heading', { name: '服务状态' }).waitFor();
  const reply = await healthResponse;
  assert.ok(reply.status() === 200 || reply.status() === 503);
  const { data } = await reply.json();
  const readinessText = data.readiness === 'ready' ? '依赖已就绪' : '依赖尚未全部就绪';
  await page.getByText(readinessText, { exact: false }).waitFor();
  assert.deepEqual(await page.locator('dd').evaluateAll((elements) =>
    elements.map((element) => element.dataset.status),
  ), ['mysql', 'redis', 'milvus', 'ollama'].map((component) => data.components[component]));
  const refreshed = page.waitForResponse((response) => response.url() === reply.url());
  await page.getByRole('button', { name: '重新检查' }).click();
  assert.ok([200, 503].includes((await refreshed).status()));
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ frontend: front, http: reply.status(), data }));
} finally {
  await browser.close();
}
