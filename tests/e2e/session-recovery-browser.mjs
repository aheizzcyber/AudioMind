// 合成网络故障夹具；刷新旋转和取消的真实数据库边界另由 test_portal.py 验证。
import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
  const page = await browser.newPage(); const errors = []; page.on('pageerror', e => errors.push(e.message));
  let rotations = 0, cancellations = 0;
  const user = { id: 'fixture-user', username: 'recovery', role: 'user' };
  await page.route('**/api/v1/**', async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/login')) return route.fulfill({ json: { data: { user, access_token: 'old-fixture' } }, headers: { 'set-cookie': 'csrf_token=fixture-only; Path=/; SameSite=Lax' } });
    if (path.endsWith('/auth/refresh')) { rotations++; assert.equal(request.headers()['x-csrf-token'], 'fixture-only'); return route.fulfill({ json: { data: { access_token: 'new-fixture' } } }); }
    if (path.endsWith('/auth/me')) return route.fulfill({ json: { data: user } });
    if (path.endsWith('/cancel')) { cancellations++; return route.fulfill({ status: 204 }); }
    if (path.endsWith('/chat/stream')) { await new Promise(resolve => setTimeout(resolve, 1500)); return route.fulfill({ contentType: 'text/event-stream', body: 'event: done\ndata: {}\n\n' }).catch(() => {}); }
    if (request.headers().authorization === 'Bearer old-fixture' && !path.endsWith('/health')) return route.fulfill({ status: 401, json: { detail: 'fixture-expired' } });
    let data = { items: [], total: 0 };
    if (path.endsWith('/sessions')) data = { items: [{ id: 'recovery-session', title: '恢复测试会话' }] };
    if (path.endsWith('/health')) data = { readiness: 'ready', liveness: 'alive', components: Object.fromEntries(['mysql','redis','milvus','ollama'].map(k => [k, 'ready'])) };
    return route.fulfill({ json: { data } });
  });
  await page.goto('http://127.0.0.1:5173/login');
  await page.getByLabel('用户名或邮箱').fill('recovery'); await page.getByLabel('密码', { exact: true }).fill('fixture-only'); await page.getByRole('button', { name: '登录工作台' }).click();
  await page.getByRole('heading', { name: /你好，recovery/ }).waitFor();
  await page.getByText('恢复测试会话', { exact: false }).waitFor(); assert.equal(rotations, 1);
  await page.locator('.sidebar').getByRole('link', { name: /音乐知识问答/ }).click();
  await page.getByRole('button', { name: /恢复测试会话/ }).click();
  await page.getByRole('textbox', { name: '输入问题' }).fill('取消合成请求'); await page.getByRole('button', { name: '发送', exact: true }).click();
  await page.getByRole('button', { name: '停止生成' }).click();
  await page.getByText('已停止', { exact: true }).waitFor();
  await page.waitForFunction(() => !document.querySelector('button')?.disabled);
  assert.equal(cancellations, 1); assert.deepEqual(errors, []);
  console.log('PASS synthetic fault fixture: concurrent 401 single-flight refresh, retry with new token, stop stream and precise cancellation request');
} finally { await browser.close(); }
