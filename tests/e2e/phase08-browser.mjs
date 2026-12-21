// 真实浏览器 + 真实本地 API。随机测试账号由独立夹具脚本准备，不使用正式管理员密码。
import { strict as assert } from 'node:assert';
import { readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { randomUUID } from 'node:crypto';
const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const accounts = JSON.parse(await readFile(new URL('../../.cache/phase08-accounts.json', import.meta.url), 'utf8'));
const base = 'http://127.0.0.1:5173';
const browser = await chromium.launch({ channel: 'msedge', headless: true });
const results = [], errors = [];
function pass(name) { results.push({ name, result: 'PASS' }); console.log('PASS', name); }
async function login(page, account) {
  await page.goto(base + '/login');
  await page.getByLabel('用户名或邮箱', { exact: true }).fill(account.username);
  await page.getByLabel('密码', { exact: true }).fill(account.password);
  await page.getByRole('button', { name: '登录工作台' }).click();
  await page.getByRole('heading', { name: new RegExp(account.username) }).waitFor();
}
try {
  const a = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await a.newPage(); page.on('pageerror', e => errors.push(e.message));
  await page.goto(base + '/register');
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  await page.getByText('用户名需为 3～64 个字符').waitFor(); pass('registration invalid input UI');
  await page.screenshot({ path: '.cache/site-runtime/phase08-register.png', fullPage: true });
  const registration = { username: 'p08reg_' + randomUUID().slice(0, 8), password: 'Test-only-' + randomUUID() };
  registration.email = registration.username + '@example.test';
  await page.getByLabel('用户名', { exact: true }).fill(registration.username);
  await page.getByLabel('邮箱', { exact: true }).fill(registration.email);
  await page.getByLabel('密码', { exact: true }).fill(registration.password);
  await page.getByLabel('确认密码', { exact: true }).fill(registration.password);
  const registered = page.waitForResponse(r => r.url().endsWith('/auth/register'));
  await page.getByRole('button', { name: '创建账户', exact: true }).click();
  const registeredReply = await registered; assert.equal(registeredReply.status(), 201);
  const created = (await registeredReply.json()).data; assert.equal(created.role, 'user');
  accounts.push({ ...registration, id: created.id, role: 'user' });
  await writeFile('.cache/phase08-accounts.json', JSON.stringify(accounts));
  await page.getByText('注册成功', { exact: true }).waitFor(); pass('real registration form and ordinary role');
  await login(page, accounts[0]); pass('real form login');
  const cookies = await a.cookies();
  assert(cookies.find(c => c.name === 'refresh_token')?.httpOnly);
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
  assert.equal(await page.getByLabel('Access Token', { exact: true }).count(), 0); pass('credentials memory only and HttpOnly refresh');
  await page.screenshot({ path: '.cache/site-runtime/phase08-desktop.png', fullPage: true });
  let refreshes = 0; page.on('request', r => { if (r.url().endsWith('/auth/refresh')) refreshes++; });
  await page.reload(); await page.getByRole('heading', { name: new RegExp(accounts[0].username) }).waitFor();
  assert.equal(refreshes, 1); pass('page reload rotates refresh exactly once');
  await page.locator('.sidebar').getByRole('link', { name: /音乐知识问答/ }).click();
  await page.getByRole('button', { name: '新建会话', exact: false }).click();
  await page.waitForURL(/\/chat\/[a-f0-9-]+$/); const sid = page.url().split('/').pop();
  await page.getByRole('textbox', { name: '输入问题' }).fill('Mel 频谱如何从 STFT 功率谱得到？');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await page.getByText('本地原文摘录 · 非生成式答案', { exact: true }).waitFor({ timeout: 180000 });
  const citation = page.locator('.citation-chips button').first(); await citation.waitFor(); await citation.click();
  await page.getByText('检索证据与引用定位', { exact: true }).waitFor();
  assert((await page.locator('.citation-excerpt').textContent()).length > 20);
  assert((await page.locator('.citation-details').textContent()).includes('parent_chunk_id'));
  await page.screenshot({ path: '.cache/site-runtime/phase08-citation.png', fullPage: true });
  await page.locator('.ant-drawer-close').click(); pass('real corpus local extraction SSE and citation');
  await page.getByRole('button', { name: '重命名', exact: true }).click();
  await page.getByRole('textbox', { name: '会话标题' }).fill('Phase08 独立验收会话');
  await page.getByRole('button', { name: '保存标题' }).click();
  await page.getByRole('heading', { name: 'Phase08 独立验收会话', exact: true }).waitFor();
  await page.reload(); await page.getByText('本地原文摘录 · 非生成式答案', { exact: true }).waitFor(); pass('session title and messages persist after reload');
  const b = await browser.newContext(); const other = await b.newPage(); await login(other, accounts[1]);
  await other.goto(`${base}/chat/${sid}`); await other.getByText('会话不存在', { exact: true }).waitFor();
  await other.goto(base + '/admin/users'); await other.getByText('权限不足', { exact: true }).waitFor(); pass('user B cannot access user A session or admin UI');
  const adm = await browser.newContext(); const admin = await adm.newPage(); await login(admin, accounts[2]);
  await admin.goto(`${base}/chat/${sid}`); await admin.getByText('会话不存在', { exact: true }).waitFor(); pass('administrator cannot access private session');
  for (const [route, heading] of [['knowledge', '知识库管理'], ['users', '用户管理'], ['jobs', '任务与审计'], ['evaluation', '检索调试与评估']]) {
    await admin.goto(base + '/admin/' + route); await admin.getByRole('heading', { name: heading, exact: true }).waitFor();
    assert.equal(await admin.locator('.ant-alert-error').count(), 0);
  } pass('admin knowledge users jobs evaluation pages real APIs');
  await page.goto(base + '/library'); await page.getByText('暂无已发布文档。候选内容未被自动批准。').waitFor(); pass('pending candidate corpus excluded from published library');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '打开导航' }).click();
  await page.getByRole('link', { name: /个人中心/ }).click();
  await page.getByRole('heading', { name: '你的个人工作空间' }).waitFor();
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  await page.locator('.page .ant-spin-spinning').waitFor({ state: 'hidden' });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: '.cache/site-runtime/phase08-mobile.png', fullPage: true }); pass('390px responsive navigation and profile');
  await page.getByRole('button', { name: '打开导航' }).click(); await page.getByRole('button', { name: '退出登录' }).click();
  await page.getByRole('button', { name: '登录工作台' }).waitFor(); await page.reload();
  await page.getByRole('button', { name: '登录工作台' }).waitFor(); pass('real logout revokes refresh cookie');
  assert.deepEqual(errors, []); pass('no browser uncaught exceptions');
} catch (error) { results.push({ name: 'browser run', result: 'FAIL', error: error.message }); throw error; }
finally { await writeFile('.cache/site-runtime/phase08-browser-results.json', JSON.stringify(results, null, 2)); await browser.close(); }
