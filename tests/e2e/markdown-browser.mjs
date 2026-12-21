// 明确的合成 HTTP fixture：只验证渲染/SSE/注入，不冒充真实 RAG 生成。
import { strict as assert } from 'node:assert';
import { createRequire } from 'node:module';
const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
  const page = await browser.newPage(); const errors = []; page.on('pageerror', e => errors.push(e.message));
  const text = '## 合成渲染测试\n\n**音乐 DSP** 的公式：$f=1/T$\n\n```python\nprint("STFT")\n```\n\n<script>window.pwned=true</script>\n<img src=x onerror="window.pwned=true">\n[恶意链接](javascript:alert(1))\n\n| 参数 | 值 |\n| --- | --- |\n| FFT | 1024 |';
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/chat/stream')) {
      const events = [['start', {}], ['delta', { text: text.slice(0, 20) }], ['delta', { text: text.slice(20) }], ['citations', { items: [{ citation_id: 'fixture', document_id: 'fixture-doc', version_id: 'fixture-v1', parent_chunk_id: 'fixture-parent', excerpt: '仅用于测试的合成证据' }] }], ['done', { answer_type: 'extractive', degraded_reason: 'EXTERNAL_LLM_SOURCE_NOT_ALLOWED' }]];
      return route.fulfill({ contentType: 'text/event-stream', body: events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('') });
    }
    let data = { items: [], total: 0 };
    if (path.endsWith('/health')) data = { liveness: 'alive', readiness: 'ready', components: Object.fromEntries(['mysql', 'redis', 'milvus', 'ollama'].map(name => [name, 'ready'])) };
    if (path.endsWith('/auth/login')) data = { access_token: 'synthetic-memory-only', user: { id: 'fixture-user', username: 'synthetic', role: 'user' } };
    if (path.endsWith('/sessions')) data = { items: [{ id: 'fixture-session', title: '合成会话' }] };
    if (path.endsWith('/messages')) data = { items: [] };
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ data }) });
  });
  await page.goto('http://127.0.0.1:5173/login');
  await page.getByLabel('用户名或邮箱').fill('synthetic'); await page.getByLabel('密码', { exact: true }).fill('fixture-only'); await page.getByRole('button', { name: '登录工作台' }).click();
  await page.goto('http://127.0.0.1:5173/chat/fixture-session');
  // 页面刷新故意不存 Token：重新登录后以内存导航进入会话。
  await page.getByLabel('用户名或邮箱').fill('synthetic'); await page.getByLabel('密码', { exact: true }).fill('fixture-only'); await page.getByRole('button', { name: '登录工作台' }).click();
  await page.locator('.sidebar').getByRole('link', { name: /音乐知识问答/ }).click();
  await page.getByRole('button', { name: /合成会话/ }).click();
  await page.getByRole('textbox', { name: '输入问题' }).fill('合成问题'); await page.getByRole('button', { name: '发送', exact: true }).click();
  await page.getByRole('heading', { name: '合成渲染测试' }).waitFor();
  assert.equal(await page.locator('.katex').count(), 1); assert.equal(await page.locator('.markdown table').count(), 1);
  await page.getByRole('button', { name: '复制代码' }).waitFor();
  assert.equal(await page.evaluate(() => window.pwned), undefined);
  assert.equal(await page.locator('.markdown script,.markdown img,.markdown a[href^="javascript:"]').count(), 0);
  await page.getByText('本地原文摘录 · 非生成式答案', { exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS synthetic browser fixture: multiple SSE deltas appended, Markdown, code, table, math, unsafe HTML/URL blocked, extractive label');
} finally { await browser.close(); }
