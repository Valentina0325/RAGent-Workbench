'use client';

import { useState, FormEvent, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { login, register, bindPhone, getToken, PHONE_PATTERN } from '@/lib/auth-api';

type AuthMode = 'login' | 'register' | 'bind';

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<AuthMode>('login');
  const [username, setUsername] = useState('');
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (getToken()) router.replace('/');
  }, [router]);

  const switchMode = (next: AuthMode) => {
    setMode(next);
    setError('');
    setErrorStatus(null);
    setConfirm('');
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    setErrorStatus(null);
    const name = username.trim();
    const mobile = phone.trim();
    if (!name || !mobile || !password) {
      setError(mode === 'bind' ? '请填写用户名、新手机号和密码' : '请填写用户名、手机号和密码');
      return;
    }
    if (!PHONE_PATTERN.test(mobile)) {
      setError('请输入正确的 11 位手机号码');
      return;
    }
    if (mode === 'register' && password !== confirm) {
      setError('两次输入的密码不一致');
      return;
    }
    setLoading(true);
    try {
      if (mode === 'register') await register(name, mobile, password);
      else if (mode === 'bind') await bindPhone(name, password, mobile);
      else await login(name, mobile, password);
      router.replace('/');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '操作失败，请重试');
      setErrorStatus((err as { status?: number })?.status ?? null);
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-blue-50 to-indigo-100 px-4">
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <div className="text-5xl mb-3">🧠</div>
          <h1 className="text-3xl font-bold text-slate-800">RAGent 智能工作台</h1>
          <p className="text-sm text-slate-500 mt-2">数据可视化 · 知识库问答 · 任务规划</p>
        </div>

        <div className="bg-white rounded-2xl shadow-xl border border-slate-200 p-8">
          {mode === 'bind' ? (
            <div className="flex items-center justify-between mb-7">
              <h2 className="text-lg font-semibold text-slate-800">为老账号绑定手机号</h2>
              <button
                type="button"
                onClick={() => switchMode('login')}
                className="text-sm text-blue-600 hover:text-blue-800"
              >
                返回登录
              </button>
            </div>
          ) : (
            <div className="flex bg-slate-100 rounded-xl p-1 mb-7">
              <button
                type="button"
                onClick={() => switchMode('login')}
                className={`flex-1 py-2.5 rounded-lg text-sm font-medium transition ${
                  mode === 'login' ? 'bg-white text-blue-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                }`}
              >
                登录
              </button>
              <button
                type="button"
                onClick={() => switchMode('register')}
                className={`flex-1 py-2.5 rounded-lg text-sm font-medium transition ${
                  mode === 'register' ? 'bg-white text-blue-600 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                }`}
              >
                注册
              </button>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-5">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">用户名</label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="2–32 个字符"
                autoComplete="username"
                className="w-full px-4 py-3 border border-slate-300 rounded-xl text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">
                {mode === 'bind' ? '新手机号' : '手机号码'}
              </label>
              <input
                type="tel"
                inputMode="numeric"
                maxLength={11}
                value={phone}
                onChange={(e) => setPhone(e.target.value.replace(/\D/g, '').slice(0, 11))}
                placeholder="11 位中国大陆手机号"
                autoComplete="tel"
                className="w-full px-4 py-3 border border-slate-300 rounded-xl text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">密码</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="至少 6 位"
                autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                className="w-full px-4 py-3 border border-slate-300 rounded-xl text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition"
              />
            </div>
            {mode === 'register' && (
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">确认密码</label>
                <input
                  type="password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  placeholder="再次输入密码"
                  autoComplete="new-password"
                  className="w-full px-4 py-3 border border-slate-300 rounded-xl text-sm outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent transition"
                />
              </div>
            )}

            {error && (
              <div className="text-sm text-red-600 bg-red-50 border border-red-200 rounded-lg px-4 py-2.5">
                <div>{error}</div>
                {errorStatus === 404 && (
                  <button
                    type="button"
                    onClick={() => switchMode('register')}
                    className="mt-2 text-blue-600 hover:text-blue-800 underline underline-offset-2 font-medium"
                  >
                    去注册 →
                  </button>
                )}
                {errorStatus === 409 && (
                  <button
                    type="button"
                    onClick={() => switchMode('bind')}
                    className="mt-2 text-blue-600 hover:text-blue-800 underline underline-offset-2 font-medium"
                  >
                    去绑定手机号 →
                  </button>
                )}
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              className="w-full py-3 bg-blue-600 hover:bg-blue-700 disabled:bg-blue-300 text-white rounded-xl text-sm font-medium transition shadow-sm"
            >
              {loading
                ? '处理中…'
                : mode === 'login'
                  ? '登录工作台'
                  : mode === 'register'
                    ? '注册并进入'
                    : '绑定并登录'}
            </button>
          </form>

          <p className="mt-6 text-center text-xs text-slate-400 leading-relaxed">
            账号需用户名、手机号与密码三项验证；每个账号的会话、数据文件与知识库相互隔离，重新登录后自动恢复历史数据。
          </p>
        </div>
      </div>
    </main>
  );
}
