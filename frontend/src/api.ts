export const API = '/api/v1/workbench'

export const stateLabels = {
  CLARIFICATION: '待补充',
  VALIDATING: '校验中',
  NEEDS_REVIEW: '待人工核对',
  RETURNED: '已退回',
  PENDING_APPROVAL: '待审批',
  QUEUED: '已排队',
  RUNNING: '执行中',
  SUCCEEDED: '模拟退款成功',
  REJECTED: '已驳回',
  FAILED: '退款失败',
  TIMED_OUT: '已超时',
  NEEDS_CONFIRMATION: '待客服核对',
} as const

export type Status = keyof typeof stateLabels
export type RefundScope = 'inbox' | 'reviewed'

export interface Account {
  username: string
  role: 'applicant' | 'approver'
}

export type Message = { text: string } | { order_id: string }
export type Order = { id: string; title: string }
export type Tracking = {
  delivery_status: 'IN_TRANSIT' | 'DELIVERED'
  last_event: string
  last_event_at: string
}

export interface TurnDecision {
  intent: 'tracking' | 'refund_info' | 'refund' | 'unknown'
  order_id: string | null
  order_source: 'none' | 'explicit' | 'session' | 'single_order'
  next_step: 'refund_review' | 'existing_refund' | 'choose_order' | 'show_tracking' | 'explain_refund' | 'reply'
}

export interface Conversation {
  selected_order: (Order & Tracking & { paid_cents: number }) | null
  ticket: { id: string; order_id: string; amount_cents: number; status: Status } | null
  turns: {
    id: number
    buyer_message: string | null
    reply: { text: string; choices?: Order[]; tracking?: Tracking; decision?: TurnDecision }
  }[]
}

export interface TaskSummary {
  id: string
  template_name: string
  applicant: string
  reviewer: string
  reason: string
  status: Status
  kind: 'template' | 'change' | 'refund'
  created_at: string
}

export interface TaskDetail extends TaskSummary {
  refund: {
    order_id: string
    title: string
    amount_cents: number
    policy_version: string
    evidence: Tracking & { minimum_stall_hours: number }
  } | null
  result: {
    kind: 'refund'
    outcome: string
    last_event?: string
    last_event_at?: string
    payment_id?: string
    amount_cents?: number
  } | null
  review: { reviewer: string; approved: boolean; comment: string; decided_at: string } | null
  events: { id: number; actor: string; action: string; status: Status; message: string; occurred_at: string }[]
}

export interface TaskPage {
  items: TaskSummary[]
  next_offset: number | null
}

export class APIError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

export async function request<T>(
  path: string, { body, key, signal }: { body?: unknown; key?: string; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await fetch(API + path, {
    credentials: 'same-origin',
    signal,
    ...(body !== undefined ? {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json', 'X-Workbench-Request': '1',
        ...(key ? { 'Idempotency-Key': key } : {}),
      },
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

export function isTerminal(status: Status) {
  return ['SUCCEEDED', 'REJECTED', 'FAILED', 'TIMED_OUT', 'NEEDS_CONFIRMATION'].includes(status)
}

export const errorText = (cause: unknown) => cause instanceof Error ? cause.message : '请求失败，请稍后重试。'
export const trackingLabel = (tracking: Tracking) => tracking.delivery_status === 'DELIVERED' ? '已签收' : '运输中'
const time = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const currency = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })
export const formatTime = (value: string | null | undefined) => value ? time.format(new Date(value)) : '—'
export const formatMoney = (cents: number) => currency.format(cents / 100)
