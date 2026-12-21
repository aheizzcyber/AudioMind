import { strict as assert } from 'node:assert';
import { randomUUID } from 'node:crypto';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../../frontend/package.json', import.meta.url));
const { chromium } = require('playwright-core');
const base = process.env.AUDIOMIND_FRONTEND_URL ?? 'http://127.0.0.1:5173';
const browser = await chromium.launch({ channel: 'msedge', headless: true });

function wave() {
  const samples = 16000;
  const buffer = Buffer.alloc(44 + samples * 2);
  buffer.write('RIFF', 0);
  buffer.writeUInt32LE(buffer.length - 8, 4);
  buffer.write('WAVEfmt ', 8);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(samples, 24);
  buffer.writeUInt32LE(samples * 2, 28);
  buffer.writeUInt16LE(2, 32);
  buffer.writeUInt16LE(16, 34);
  buffer.write('data', 36);
  buffer.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) {
    buffer.writeInt16LE(Math.round(12000 * Math.sin(i * 2 * Math.PI * 440 / samples)), 44 + 2 * i);
  }
  return buffer;
}

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const issues = [];
  page.on('pageerror', error => issues.push(error.message));
  const username = `p07_browser_${randomUUID().slice(0, 8)}`;
  const payload = { username, email: `${username}@example.test`, password: `Local-${randomUUID()}` };
  const registered = await page.request.post(`${base}/api/v1/auth/register`, { data: payload });
  assert.equal(registered.status(), 201);
  const loggedIn = await page.request.post(`${base}/api/v1/auth/login`, {
    data: { identifier: username, password: payload.password },
  });
  assert.equal(loggedIn.status(), 200);
  const auth = (await loggedIn.json()).data;
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  try {
    await page.goto(base);
    await page.getByRole('button', { name: '退出登录' }).waitFor();
    await page.locator('.sidebar').getByRole('link', { name: /音频分析实验室/ }).click();
    await page.getByLabel('上传音频').setInputFiles({ name: 'browser-440.wav', mimeType: 'audio/wav', buffer: wave() });
    await page.getByText('16000 Hz · 1 声道', { exact: false }).waitFor();
    await page.locator('audio[src^="blob:"]').waitFor();
    await page.locator('audio').evaluate(async audio => {
      if (audio.readyState >= 1) return;
      await new Promise((resolve, reject) => {
        audio.addEventListener('loadedmetadata', resolve, { once: true });
        audio.addEventListener('error', reject, { once: true });
      });
    });
    assert.equal(await page.locator('audio').evaluate(audio => audio.duration), 1);
    await page.getByRole('button', { name: '开始分析' }).click();
    await page.getByText('437.50 Hz', { exact: true }).waitFor();
    await page.getByRole('img', { name: 'Waveform 图表' }).locator('canvas').first().waitFor();
    await page.getByRole('button', { name: 'STFT', exact: true }).click();
    await page.getByRole('img', { name: 'STFT 图表' }).locator('canvas').first().waitFor();
    const downloadReady = page.waitForEvent('download');
    await page.getByRole('button', { name: '导出 JSON' }).click();
    assert.equal((await downloadReady).suggestedFilename(), 'audiomind-stft.json');
    await page.getByRole('button', { name: 'Mel Spectrogram' }).click();
    await page.getByRole('img', { name: 'Mel Spectrogram 图表' }).locator('canvas').first().waitFor();
    if (process.env.AUDIOMIND_BROWSER_EVIDENCE) {
      await page.screenshot({ path: process.env.AUDIOMIND_BROWSER_EVIDENCE, fullPage: true });
    }
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.getByRole('button', { name: '针对该音频继续提问' }).click();
    await page.getByText('已关联本地音频分析').waitFor();
    await page.getByRole('textbox', { name: '输入问题' }).fill('Mel 使用多少个滤波器？');
    await page.getByRole('button', { name: '发送', exact: true }).click();
    await page.getByText('64 个 HTK Mel 滤波器', { exact: false }).waitFor();
    await page.getByRole('button', { name: '查看分析' }).click();
    await page.getByRole('img', { name: 'Waveform 图表' }).locator('canvas').first().waitFor();
    page.once('dialog', dialog => dialog.accept());
    await page.getByRole('button', { name: '删除音频', exact: true }).click();
    await page.getByText('这里会显示你上传的文件。').waitFor();
    assert.deepEqual(issues, []);
    console.log('Phase 07 Edge smoke: auth, WAV upload/playback metadata, worker, 3 charts, JSON download, narrow view, linked SSE and delete passed.');
  } finally {
    const files = await page.request.get(`${base}/api/v1/audio/files`, { headers });
    if (files.ok()) for (const file of (await files.json()).data.items) {
      await page.request.delete(`${base}/api/v1/audio/files/${file.audio_id}`, { headers });
    }
  }
} finally {
  await browser.close();
}
