import type { ParsedForm, Job, LogEntry, JobConfig } from '../types'

const BASE = '/api'

export class ApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message)
  }
}

async function req<T>(path: string, opts?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = body?.detail
    const message = Array.isArray(detail)
      ? detail.map(issue => `${issue.loc?.slice(-1)[0] ?? 'config'} — ${issue.msg}`).join('\n')
      : detail
    throw new ApiError(res.status, typeof message === 'string' ? message : `HTTP ${res.status}`)
  }
  return res.json()
}

export const api = {
  getMode: () => req<{ test_mode: boolean }>('/mode'),

  parseForm: (url: string) =>
    req<{ success: boolean; form?: ParsedForm; error?: string }>('/forms/parse', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),

  startJob: (config: JobConfig) =>
    req<{ job: Job }>('/jobs/start', {
      method: 'POST',
      body: JSON.stringify({ config }),
    }),

  pauseJob: (id: string) => req(`/jobs/${id}/pause`, { method: 'POST' }),
  resumeJob: (id: string) => req(`/jobs/${id}/resume`, { method: 'POST' }),
  stopJob: (id: string) => req(`/jobs/${id}/stop`, { method: 'POST' }),

  getJob: (id: string) => req<Job>(`/jobs/${id}`),

  getLogs: (id: string) => req<LogEntry[]>(`/jobs/${id}/logs`),
}

export function openJobWS(jobId: string): WebSocket {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
  return new WebSocket(`${protocol}://${location.host}/api/ws/jobs/${jobId}/logs`)
}
