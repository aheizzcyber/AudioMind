import { auth, refreshSession } from './authClient';
export async function authorized(token: string, path: string, options: RequestInit = {}) {
  const headers = new Headers(options.headers);
  headers.set('Authorization', `Bearer ${auth.token || token}`);
  let reply = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'include', cache: 'no-store' });
  // 其他并发请求可能已完成轮换；旧请求重试时复用新 Token，不再额外旋转。
  if (reply.status === 401 && ((auth.token && headers.get('Authorization') !== `Bearer ${auth.token}`) || await refreshSession())) {
    headers.set('Authorization', `Bearer ${auth.token}`);
    reply = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'include', cache: 'no-store' });
  }
  if (!reply.ok) {
    const data = await readResponse(reply);
    throw new Error(responseError(data, reply.status));
  }
  return reply;
}

export async function json<T>(token: string, path: string, options?: RequestInit): Promise<T> {
  return (await (await authorized(token, path, options)).json()).data;
}

export function post(body: object): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : '操作失败，请重试。';
}

/** 兼容 FastAPI JSON、代理纯文本错误以及空响应，避免 JSON.parse 异常泄露给用户。 */
export async function readResponse(reply: Response): Promise<unknown | null> {
  const text = await reply.text();
  if (!text.trim()) return null;
  try { return JSON.parse(text) as unknown; } catch { return text; }
}

export function responseError(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const data = body as Record<string, unknown>;
    if (typeof data.detail === 'string') return data.detail;
    if (data.error && typeof data.error === 'object' && typeof (data.error as Record<string, unknown>).message === 'string') {
      return (data.error as Record<string, string>).message;
    }
  }
  if (typeof body === 'string' && body.trim() && !/^internal server error$/i.test(body.trim())) return body.trim();
  if (status >= 500) return '服务器暂不可用，请稍后重试。';
  return `请求失败（${status}）`;
}
