/**
 * 用户登录鉴权：注册 / 登录 / 退出 / 令牌校验。
 * 令牌保存在浏览器 localStorage，所有业务请求统一通过 authHeaders() 带上。
 */
export interface AuthUser {
  id: string;
  username: string;
  phone?: string;
  created_at?: number;
}

/** 中国大陆手机号：1 开头，第二位 3-9，共 11 位 */
export const PHONE_PATTERN = /^1[3-9]\d{9}$/;

interface AuthResult {
  token: string;
  user: AuthUser;
}

const TOKEN_KEY = 'workbench_token';
const USER_KEY = 'workbench_user';

export function getToken(): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function getCurrentUser(): AuthUser | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as AuthUser) : null;
  } catch {
    return null;
  }
}

export function authHeaders(): Record<string, string> {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function persist(result: AuthResult): AuthUser {
  try {
    localStorage.setItem(TOKEN_KEY, result.token);
    localStorage.setItem(USER_KEY, JSON.stringify(result.user));
  } catch {
    // 隐私模式下存储不可用时，仍允许本次会话内使用内存态
  }
  return result.user;
}

async function post(path: string, body: Record<string, unknown>): Promise<any> {
  const res = await fetch(`/api/auth${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const error = new Error(data.detail || data.error || '请求失败，请稍后重试') as Error & { status?: number };
    error.status = res.status;
    throw error;
  }
  return data;
}

/** 注册成功后自动登录，返回用户信息 */
export async function register(username: string, phone: string, password: string): Promise<AuthUser> {
  const data = await post('/register', { username, phone, password }) as AuthResult;
  return persist(data);
}

/** 登录成功后保存令牌，返回用户信息 */
export async function login(username: string, phone: string, password: string): Promise<AuthUser> {
  const data = await post('/login', { username, phone, password }) as AuthResult;
  return persist(data);
}

/** 老账号补绑手机号，绑定成功后自动登录 */
export async function bindPhone(username: string, password: string, phone: string): Promise<AuthUser> {
  const data = await post('/bind-phone', { username, password, phone }) as AuthResult;
  return persist(data);
}

/** 退出登录：通知后端销毁令牌并清除本地凭据 */
export async function logout(): Promise<void> {
  try {
    await post('/logout', {});
  } catch {
    // 网络异常也要清除本地凭据
  }
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    // 清除本地缓存，避免下一位用户看到上一位用户的临时数据
    const legacyKeys = ['rag_history', 'agent_messages'];
    Object.keys(localStorage)
      .filter((k) =>
        (k.startsWith('workbench_') || legacyKeys.includes(k)) &&
        k !== TOKEN_KEY && k !== USER_KEY
      )
      .forEach((k) => localStorage.removeItem(k));
  } catch {
    // ignore
  }
}

/** 校验令牌是否仍然有效；无效时清除本地凭据并返回 null */
export async function fetchMe(): Promise<AuthUser | null> {
  const token = getToken();
  if (!token) return null;
  try {
    const res = await fetch('/api/auth/me', { headers: authHeaders(), cache: 'no-store' });
    if (res.status === 401) {
      try {
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(USER_KEY);
      } catch { /* ignore */ }
      return null;
    }
    if (!res.ok) return getCurrentUser();
    const data = await res.json();
    const user = data.user as AuthUser;
    try { localStorage.setItem(USER_KEY, JSON.stringify(user)); } catch { /* ignore */ }
    return user;
  } catch {
    // 后端暂时不可用时保留本地登录态
    return getCurrentUser();
  }
}
