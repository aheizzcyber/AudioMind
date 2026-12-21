// 真实 Edge 浏览器回归：覆盖注册、登录、重复注册和错误输入。
import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
import { randomUUID } from 'node:crypto';
const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const base = 'http://127.0.0.1:5173';
const account = { username: `p08regfix_${randomUUID().slice(0, 10)}`, password: `Test-only-${randomUUID()}` };
account.email = `${account.username}@example.test`;
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(`${base}/register`);
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  await page.getByText('用户名需为 3～64 个字符').waitFor();
  await page.getByLabel('用户名', { exact: true }).fill(account.username);
  await page.getByLabel('邮箱', { exact: true }).fill(account.email);
  await page.getByRole('textbox', { name: '密码', exact: true }).fill(account.password);
  await page.getByRole('textbox', { name: '确认密码', exact: true }).fill(account.password);
  const created = page.waitForResponse(r => r.url().endsWith('/auth/register'));
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  assert.equal((await created).status(), 201);
  await page.getByText('注册成功', { exact: true }).waitFor();
  await page.getByRole('link', { name: /前往登录/ }).click();
  await page.getByLabel('用户名或邮箱', { exact: true }).fill(account.username);
  await page.getByLabel('密码', { exact: true }).fill(account.password);
  await page.getByRole('button', { name: '登录工作台', exact: true }).click();
  await page.getByRole('heading', { name: new RegExp(account.username) }).waitFor();
  await page.getByRole('button', { name: '退出登录' }).click();
  await page.goto(`${base}/register`);
  await page.getByLabel('用户名', { exact: true }).fill(account.username);
  await page.getByLabel('邮箱', { exact: true }).fill(account.email);
  await page.getByRole('textbox', { name: '密码', exact: true }).fill(account.password);
  await page.getByRole('textbox', { name: '确认密码', exact: true }).fill(account.password);
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  await page.getByText('用户名或邮箱已存在', { exact: true }).waitFor();
  await page.getByLabel('邮箱', { exact: true }).fill('bad@.com');
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  await page.getByText('请输入有效邮箱', { exact: true }).waitFor();
  console.log('PASS browser registration/login/duplicate/invalid');
} finally {
  await browser.close();
}
