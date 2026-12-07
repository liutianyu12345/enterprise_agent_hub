import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Check, ClipboardList, RefreshCw, X } from 'lucide-react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { APIError, errorText, formatMoney, formatTime, isTerminal, request, stateLabels, trackingLabel,
  type RefundScope, type TaskDetail, type TaskPage, type TaskSummary } from './api'
import { Button } from './pilotdeck/components/ui/button'
import { useEventRefresh } from './useEventRefresh'

type SessionProps = { onExpired: () => void }

export function RefundDesk({ scope, onExpired }: SessionProps & { scope: RefundScope }) {
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [offset, setOffset] = useState<number | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const lifecycle = useRef<AbortController | null>(null)
  const loading = useRef(false)
  const inbox = scope === 'inbox'

  async function load(signal: AbortSignal, next = 0) {
    if (loading.current || signal.aborted) return
    loading.current = true
    setBusy(true)
    setError('')
    try {
      const page = await request<TaskPage>(`/tasks?scope=${scope}&kind=refund&offset=${next}`, { signal })
      if (signal.aborted) return
      setTasks((previous) => {
        if (next === 0) return page.items
        const seen = new Set(previous.map((item) => item.id))
        return [...previous, ...page.items.filter((item) => !seen.has(item.id))]
      })
      setOffset(page.next_offset)
    } catch (cause) {
      if (!signal.aborted) {
        if (cause instanceof APIError && cause.status === 401) onExpired()
        else setError(errorText(cause))
      }
    } finally {
      loading.current = false
      if (!signal.aborted) setBusy(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    lifecycle.current = controller
    void load(controller.signal)
    return () => controller.abort()
  }, [scope, onExpired])

  return <main className="page">
    <div className="page-title">
      <div><h1>{inbox ? '待我审批' : '已处理'}</h1><p>{inbox ? '核对商家的退款申请和物流依据。' : '查看已审批的退款工单与执行结果。'}</p></div>
      <Button type="button" variant="outline" onClick={() => lifecycle.current && void load(lifecycle.current.signal)} disabled={busy}><RefreshCw />刷新</Button>
    </div>
    {error && <p className="alert" role="alert">{error}</p>}
    <section className="panel refund-list" aria-label="退款工单列表">
      {tasks.length ? <div className="table-scroll"><table>
        <thead><tr><th scope="col">工单</th><th scope="col">提交账号</th><th scope="col">状态</th><th scope="col">提交时间</th></tr></thead>
        <tbody>
          {tasks.map((task) => <tr key={task.id}>
            <td><Link to={`/task/${task.id}`} state={{ from: scope }} className="task-link">
              {task.template_name}<ArrowRight size={14} aria-hidden="true" />
            </Link><div className="muted reason-summary">{task.reason}</div></td>
            <td>{task.applicant}</td>
            <td><span className="badge" data-state={task.status}>{stateLabels[task.status]}</span></td>
            <td><time dateTime={task.created_at}>{formatTime(task.created_at)}</time></td>
          </tr>)}
        </tbody>
      </table></div> : <div className="empty-list">
        <span className="avatar platform-avatar" aria-hidden="true"><ClipboardList size={20} /></span>
        <p role="status">{busy ? '正在加载工单…' : inbox ? '暂无待审批的退款工单' : '暂无已处理的退款工单'}</p>
      </div>}
      {offset !== null && <footer className="list-footer">
        <Button type="button" variant="outline" disabled={busy}
                onClick={() => lifecycle.current && void load(lifecycle.current.signal, offset)}>加载更多</Button>
      </footer>}
    </section>
  </main>
}

const actionLabels: Record<string, string> = {
  SUBMITTED: '提交申请', APPROVED: '客服批准', REJECTED: '客服驳回', STARTED: '开始核对',
  SUCCEEDED: '模拟退款成功', FAILED: '退款失败', NEEDS_CONFIRMATION: '待客服核对', TIMED_OUT: '执行超时',
}

function RefundDetail({ id, username, onExpired }: SessionProps & { id: string; username: string }) {
  const [task, setTask] = useState<TaskDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [comment, setComment] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const lifecycle = useRef<AbortController | null>(null)
  const cursor = useRef(0)
  const submitInFlight = useRef(false)
  const path = `/tasks/${encodeURIComponent(id)}`

  async function load(signal: AbortSignal, background = false) {
    try {
      const snapshot = await request<TaskDetail>(path, { signal })
      if (signal.aborted) return
      if (snapshot.kind !== 'refund' || !snapshot.refund) throw new APIError('没有找到可查看的退款工单。', 404)
      const next = snapshot.events.at(-1)?.id ?? 0
      if (next >= cursor.current) {
        cursor.current = next
        setTask(snapshot)
      }
    } catch (cause) {
      if (signal.aborted) return
      if (cause instanceof APIError && cause.status === 401) onExpired()
      else if (!background) setError(errorText(cause))
    } finally {
      if (!signal.aborted && !background) setLoading(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    lifecycle.current = controller
    void load(controller.signal)
    return () => controller.abort()
  }, [id, onExpired])

  useEventRefresh(task && !isTerminal(task.status) ? path + '/events' : null,
                  cursor.current, (signal) => void load(signal, true))

  const canDecide = task?.reviewer === username && task.status === 'PENDING_APPROVAL'
  async function decide(approved: boolean) {
    const signal = lifecycle.current?.signal
    const reason = comment.trim()
    if (!canDecide || !reason || !signal || signal.aborted || submitInFlight.current) return
    submitInFlight.current = true
    setSubmitting(true)
    setError('')
    try {
      await request(path + '/decision', { body: { approved, comment: reason }, signal })
      await load(signal)
    } catch (cause) {
      if (signal.aborted) return
      if (cause instanceof APIError && cause.status === 401) onExpired()
      else {
        setError(errorText(cause))
        if (cause instanceof APIError && cause.status === 409) await load(signal, true)
      }
    } finally {
      submitInFlight.current = false
      if (!signal.aborted) setSubmitting(false)
    }
  }

  const refund = task?.refund
  return <main className="page">
    <Button asChild variant="ghost" size="sm" className="back-link"><Link to={task && task.status !== 'PENDING_APPROVAL' && task.review ? '/reviewed' : '/inbox'}><ArrowLeft />返回工单列表</Link></Button>
    {error && <p className="alert" role="alert">{error}</p>}
    {loading && <p className="muted" role="status">正在加载退款工单…</p>}
    {task && refund && <>
      <div className="page-title">
        <div><h1>{task.template_name}</h1><p className="identifier">{task.id}</p></div>
        <span className="badge" data-state={task.status} role="status">{stateLabels[task.status]}</span>
      </div>
      <div className="review-layout">
        <div className="context-stack">
          <section className="panel context-card">
            <header className="section-heading"><h2>退款申请</h2><strong className="large-money">{formatMoney(refund.amount_cents)}</strong></header>
            <dl className="facts review-facts">
              <div><dt>关联订单</dt><dd>{refund.title} · {refund.order_id}</dd></div>
              <div><dt>提交账号</dt><dd>{task.applicant}</dd></div>
              <div><dt>申请说明</dt><dd>{task.reason}</dd></div>
              <div><dt>申请时最新物流</dt><dd>{trackingLabel(refund.evidence)} · {refund.evidence.last_event}</dd></div>
              <div><dt>物流更新时间</dt><dd>{formatTime(refund.evidence.last_event_at)}</dd></div>
              <div><dt>审核规则</dt><dd>未签收且物流至少 {refund.evidence.minimum_stall_hours} 小时未更新 · {refund.policy_version}</dd></div>
            </dl>
          </section>
          {canDecide && <section className="panel context-card">
            <header className="section-heading"><h2>处理退款</h2></header>
            <label className="form-label" htmlFor="decision-comment">审批意见</label>
            <textarea id="decision-comment" className="decision-comment" maxLength={500} rows={3}
                      placeholder="驳回理由会显示在商家对话中" value={comment}
                      onChange={(event) => setComment(event.target.value)} />
            <div className="decision-actions">
              <Button type="button" variant="outline" disabled={submitting || !comment.trim()} onClick={() => void decide(false)}><X />驳回申请</Button>
              <Button type="button" disabled={submitting || !comment.trim()} onClick={() => void decide(true)}><Check />批准并核对退款</Button>
            </div>
          </section>}
          {task.review && <section className="panel context-card">
            <header className="section-heading"><h2>审批决定</h2><span className="badge">{task.review.approved ? '已批准' : '已驳回'}</span></header>
            <p className="pre-wrap">{task.review.comment}</p>
            <p className="muted review-time">{task.review.reviewer} · {formatTime(task.review.decided_at)}</p>
          </section>}
          {task.result?.kind === 'refund' && <section className="panel context-card">
            <header className="section-heading"><h2>执行结果</h2></header>
            <p>{task.result.outcome}</p>
            <dl className="facts review-facts result-facts">
              {task.result.last_event && <div><dt>执行时物流</dt><dd>{task.result.last_event} · {formatTime(task.result.last_event_at)}</dd></div>}
              {task.result.payment_id && <div><dt>模拟退款流水</dt><dd className="identifier">{task.result.payment_id}</dd></div>}
            </dl>
          </section>}
        </div>
        <section className="panel context-card timeline">
          <header className="section-heading"><h2>审批与执行记录</h2></header>
          <ol aria-label="审批与执行记录">
            {task.events.map((event) => <li key={event.id}>
              <span className="timeline-dot" aria-hidden="true" />
              <div><strong>{actionLabels[event.action] ?? event.action}</strong><p className="pre-wrap">{event.message}</p>
                <time dateTime={event.occurred_at}>{formatTime(event.occurred_at)}</time></div>
            </li>)}
          </ol>
        </section>
      </div>
    </>}
  </main>
}

export function RefundRoute(props: SessionProps & { username: string }) {
  const { id } = useParams()
  return id ? <RefundDetail key={id} id={id} {...props} /> : <Navigate to="/inbox" replace />
}
