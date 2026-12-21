/** Access Token 只保存在内存；刷新凭据由 HttpOnly Cookie 管理。 */
export type User = { id: string; username: string; email: string; role: 'user' | 'admin'; status: string };
let token = '';
let user: User | null = null;
let refreshing: Promise<boolean> | null = null;
const listeners = new Set<() => void>();
export const auth = {
  get token() { return token; },
  get user() { return user; },
  subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
  set(value: string, current: User | null) { token = value; user = current; listeners.forEach(fn => fn()); },
};
export function csrf() {
  return document.cookie.split('; ').find(v => v.startsWith('csrf_token='))?.slice(11) ?? '';
}
export async function refreshSession() {
  if (refreshing) return refreshing;
  if (!csrf()) { auth.set('', null); return false; }
  refreshing = (async () => {
    try {
      const reply = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': csrf() } });
      if (!reply.ok) throw Error('登录已过期');
      const data = (await reply.json()).data;
      const me = await fetch('/api/v1/auth/me', { headers: { Authorization: `Bearer ${data.access_token}` }, cache: 'no-store' });
      if (!me.ok) throw Error('账号不可用');
      auth.set(data.access_token, (await me.json()).data);
      return true;
    } catch { auth.set('', null); return false; }
    finally { refreshing = null; }
  })();
  return refreshing;
}
export async function logout() {
  const reply = await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': csrf() } });
  if (!reply.ok) throw Error('退出未完成，请重试');
  auth.set('', null);
}
