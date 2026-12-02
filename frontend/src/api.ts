import type { Change } from './agentTypes'

export const API = '/api/v1/workbench'

export const stateLabels = {
  CLARIFICATION: '待补充',
  VALIDATING: '校验中',
  NEEDS_REVIEW: '待人工核对',
  RETURNED: '已退回',
  PENDING_APPROVAL: '待审批',
  QUEUED: '已排队',
  RUNNING: '执行中',
  SUCCEEDED: '检查通过',
  REJECTED: '已驳回',
  FAILED: '检查失败',
  TIMED_OUT: '已超时',
  NEEDS_CONFIRMATION: '待确认',
} as const

export type Status = keyof typeof stateLabels
export type Scope = 'mine' | 'inbox' | 'reviewed'
export type Progress = 'connecting' | 'live' | 'reconnecting' | 'settled'

export interface Account {
  username: string
  role: 'applicant' | 'approver'
  label: string
}

export interface TaskTemplate {
  id: string
  version: number
  name: string
  description: string
  approval: string
  expected: string
  fields: { key: string; label: string; default: string; options: { value: string; label: string }[] }[]
}

export interface Summary {
  id: string
  template_id: string
  template_version: number
  template_name: string
  applicant: string
  reviewer: string
  reason: string
  status: Status
  kind: 'template' | 'change'
  run_count: number
  created_at: string
  updated_at: string
  started_at: string | null
  finished_at: string | null
}

export interface AuditEvent {
  id: number
  actor: string
  action: string
  status: Status
  message: string
  occurred_at: string
}

export interface Detail extends Summary {
  parameters: Record<string, string>
  preflight: {
    checks: { label: string; detail: string }[]
    parameters: Record<string, string>
    risk: string
    expected: string
  }
  change: Change | null
  result: {
    passed: boolean
    checks: { label: string; observed: string; expected: string; passed: boolean }[]
    source: string
  } | {
    kind: 'change'
    source: string
    outcome: string
    handler: string | null
    before?: number
    after?: number
    replicas?: number
  } | null
  review: { reviewer: string; approved: boolean; comment: string; decided_at: string } | null
  events: AuditEvent[]
}

export class APIError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

export async function request<T>(path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const response = await fetch(API + path, {
    credentials: 'same-origin',
    ...(body !== undefined ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Workbench-Request': '1', ...headers },
      body: JSON.stringify(body),
    } : {}),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    const message = data?.detail ?? data?.error
    throw new APIError(typeof message === 'string' ? message : '请求失败，请检查输入后重试。', response.status)
  }
  return await response.json() as T
}

export function isTerminal(status: Status): boolean {
  return ['SUCCEEDED', 'REJECTED', 'FAILED', 'TIMED_OUT', 'NEEDS_CONFIRMATION'].includes(status)
}

const actorLabels: Record<string, string> = { applicant: '申请人', approver: '值班审批人', system: '执行器' }
export const actorName = (actor: string): string => actorLabels[actor] ?? actor

const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
export const formatTime = (value: string | null) => value ? timeFormat.format(new Date(value)) : '—'
