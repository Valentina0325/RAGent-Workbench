/**
 * 业务数据持久化 API 封装
 *
 * 后端把会话、消息、CSV、AI 报告等结构化数据存入 SQLite；
 * 前端仍用 localStorage 做即时缓存以保证交互流畅，本模块负责两侧同步。
 */
import type { Message } from '@/components/ChatMessage';
import { authHeaders } from '@/lib/auth-api';

export interface SessionRecord {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: Message[];
}

const BASE = '/api/db';

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    cache: 'no-store',
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(init?.headers || {}) },
  });
  if (!res.ok) throw new Error(`DB API ${res.status}: ${path}`);
  return res.json();
}

/** 从服务端拉取全部会话及其消息 */
export async function fetchSessions(): Promise<SessionRecord[]> {
  const { sessions } = await req<{ sessions: Array<{ id: string; title: string; created_at: number; updated_at: number }> }>('/sessions');
  const out: SessionRecord[] = [];
  for (const s of sessions) {
    const { messages } = await req<{ messages: Array<Record<string, unknown>> }>(`/sessions/${encodeURIComponent(s.id)}/messages`);
    out.push({
      id: s.id,
      title: s.title,
      createdAt: s.created_at,
      updatedAt: s.updated_at,
      messages: (messages || []).map((m) => {
        const meta = (m.meta || {}) as Record<string, unknown>;
        const { id, role, content, type, timestamp } = m;
        return { id, role, content, type, timestamp, ...meta } as unknown as Message;
      }),
    });
  }
  return out;
}

/** 首次迁移：把浏览器旧数据整体写入服务端（仅当服务端为空时调用） */
export async function migrateLocalSessions(sessions: SessionRecord[]): Promise<void> {
  for (const s of sessions) {
    await req('/sessions', {
      method: 'POST',
      body: JSON.stringify({ id: s.id, title: s.title, createdAt: s.createdAt }),
    });
    await req(`/sessions/${encodeURIComponent(s.id)}/messages`, {
      method: 'PUT',
      body: JSON.stringify({ messages: s.messages }),
    });
    await req(`/sessions/${encodeURIComponent(s.id)}/touch`, {
      method: 'PATCH',
      body: JSON.stringify({}),
    }).catch(() => undefined);
  }
}

export async function apiCreateSession(s: SessionRecord): Promise<void> {
  await req('/sessions', {
    method: 'POST',
    body: JSON.stringify({ id: s.id, title: s.title, createdAt: s.createdAt }),
  });
}

export async function apiRenameSession(id: string, title: string, updatedAt?: number): Promise<void> {
  await req(`/sessions/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify({ title, updatedAt }),
  });
}

export async function apiDeleteSession(id: string): Promise<void> {
  await req(`/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

/** 整会话消息覆盖写入（每次消息变更后调用，保证服务端与前端一致） */
export async function apiSaveMessages(id: string, messages: Message[]): Promise<void> {
  await req(`/sessions/${encodeURIComponent(id)}/messages`, {
    method: 'PUT',
    body: JSON.stringify({ messages }),
  });
  await req(`/sessions/${encodeURIComponent(id)}/touch`, {
    method: 'PATCH',
    body: JSON.stringify({}),
  }).catch(() => undefined);
}

/** CSV 文件同步 */
export interface CSVFileRecord {
  id: string;
  name: string;
  headers: string[];
  rows: Array<Record<string, unknown>>;
  createdAt?: number;
}

export async function fetchCSVFiles(): Promise<CSVFileRecord[]> {
  const { files } = await req<{ files: CSVFileRecord[] }>('/csv-files');
  return files || [];
}

export async function apiSaveCSVFile(f: CSVFileRecord): Promise<void> {
  await req('/csv-files', { method: 'POST', body: JSON.stringify(f) });
}

export async function apiDeleteCSVFile(id: string): Promise<void> {
  await req(`/csv-files/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

/** AI 报告同步 */
export async function fetchReports(): Promise<Record<string, string>> {
  const { reports } = await req<{ reports: Array<{ file_id: string; content: string }> }>('/reports');
  const out: Record<string, string> = {};
  for (const r of reports || []) out[r.file_id] = r.content;
  return out;
}

export async function apiSaveReport(fileId: string, content: string): Promise<void> {
  await req(`/reports/${encodeURIComponent(fileId)}`, {
    method: 'POST',
    body: JSON.stringify({ content }),
  });
}

export async function apiDeleteReport(fileId: string): Promise<void> {
  await req(`/reports/${encodeURIComponent(fileId)}`, { method: 'DELETE' });
}
