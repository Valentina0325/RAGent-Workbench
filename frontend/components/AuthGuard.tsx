'use client';

import { useEffect, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { fetchMe, getToken } from '@/lib/auth-api';

/** 路由守卫：未登录访问工作台时跳转登录页；登录页本身不受保护。 */
export default function AuthGuard({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (pathname === '/login') {
      setReady(true);
      return;
    }
    if (!getToken()) {
      router.replace('/login');
      return;
    }
    let cancelled = false;
    fetchMe().then((user) => {
      if (cancelled) return;
      if (!user) router.replace('/login');
      else setReady(true);
    });
    return () => { cancelled = true; };
  }, [pathname, router]);

  if (pathname === '/login') return <>{children}</>;

  if (!ready) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50">
        <div className="text-center text-slate-500">
          <div className="text-3xl mb-3 animate-pulse">🧠</div>
          <div className="text-sm">正在验证登录状态…</div>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
