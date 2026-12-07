import { Fragment, useEffect, useRef, useState } from 'react'
import { Bell, ChevronRight, MessageCircle, Package } from 'lucide-react'
import { APIError, errorText, formatMoney, formatTime, request, stateLabels, trackingLabel,
  type Conversation, type Message, type Order, type TurnDecision } from './api'
import { useEventRefresh } from './useEventRefresh'
import { Button } from './pilotdeck/components/ui/button'
import { MerchantMessageRow } from './pilotdeck/components/chat/view/MerchantMessageRow'
import { MerchantComposer } from './pilotdeck/components/chat/view/MerchantComposer'
import { StreamingScrollViewport } from './pilotdeck/components/chat/view/StreamingScrollViewport'

const connectionLabel = { connecting: '正在连接', live: '实时更新', reconnecting: '正在重连' }
const productPhotos: Record<string, string> = { 'O-1001': 'photo-mouse', 'O-1002': 'photo-organizer' }
const intentLabel: Record<TurnDecision['intent'], string> = {
  tracking: '查询物流', refund_info: '咨询退款条件', refund: '明确申请退款', unknown: '其他咨询',
}
const contextLabel: Record<TurnDecision['order_source'], string> = {
  none: '尚未确定订单', explicit: '本轮指定的订单', session: '沿用前几轮选中的订单', single_order: '当前账号唯一订单',
}
const stepLabel: Record<TurnDecision['next_step'], string> = {
  refund_review: '进入人工退款审核', existing_refund: '返回已有退款工单',
  choose_order: '请商家选择订单', show_tracking: '展示最新物流',
  explain_refund: '回复退款条件或核对结果', reply: '给出回复或补充指引',
}
const promptExample = `你是电商平台的商家客服。输入是本轮消息与会话订单，只返回包含 intent 和 mentioned_order_id 的 JSON。
intent 只能是 tracking、refund_info、refund 或 unknown。消息中没有订单号时，mentioned_order_id 返回 null，由后端沿用已选订单。

“这个订单可以退款吗？” → {"intent":"refund_info","mentioned_order_id":null}
“那就退吧” → {"intent":"refund","mentioned_order_id":null}

不得虚构物流、金额或退款状态。后端校验订单归属、退款条件与审批结果。`

function Photo({ order, big }: { order: Order; big?: boolean }) {
  return <span className={['product-photo', productPhotos[order.id], big && 'product-large'].filter(Boolean).join(' ')} aria-hidden="true" />
}

function CaseContext({ conversation, decision, disabled, onSwitch }: {
  conversation: Conversation | null
  decision: TurnDecision | undefined
  disabled: boolean
  onSwitch: () => void
}) {
  const order = conversation?.selected_order
  const ticket = conversation?.ticket
  return <aside className="context-stack" aria-label="订单与售后">
    <section className="panel context-card" aria-label="当前订单">
      <header className="section-heading">
        <h2>当前订单</h2>
        {order && <Button type="button" size="sm" variant="link" onClick={onSwitch} disabled={disabled}>切换订单 <ChevronRight /></Button>}
      </header>
      {order ? <>
        <div className="product"><Photo order={order} big /><div>
          <strong>{order.title}</strong><span className="muted">{order.id}</span><b>{formatMoney(order.paid_cents)}</b>
        </div></div>
        <div className="delivery">
          <div className="section-heading"><h3>最新物流</h3><span className="badge">{trackingLabel(order)}</span></div>
          <p>{order.last_event}</p><time dateTime={order.last_event_at}>{formatTime(order.last_event_at)}</time>
        </div>
      </> : <div className="quiet-state"><Package size={18} /><div><strong>尚未选择订单</strong><p>查询物流后，从对话中选择店铺订单。</p></div></div>}
    </section>

    <section className="panel context-card" aria-label="退款工单">
      <header className="section-heading"><h2>退款工单</h2>
        {ticket && <span className="badge" data-state={ticket.status} role="status">{stateLabels[ticket.status]}</span>}
      </header>
      {ticket ? <dl className="facts">
        <div><dt>申请金额</dt><dd>{formatMoney(ticket.amount_cents)}</dd></div>
        <div><dt>关联订单</dt><dd>{ticket.order_id}</dd></div>
        <div><dt>工单编号</dt><dd className="identifier">{ticket.id}</dd></div>
      </dl> : <div className="quiet-state"><Bell size={18} /><div><strong>暂无关联工单</strong><p>平台审批和退款结果会回到当前会话。</p></div></div>}
    </section>

    <details className="panel context-card inspector">
      <summary><span>对话调试</span><small>本地规则演示</small><ChevronRight size={16} /></summary>
      {decision ? <dl className="facts trace">
        <div><dt>本轮意图</dt><dd>{intentLabel[decision.intent]}</dd></div>
        <div><dt>订单上下文</dt><dd>{contextLabel[decision.order_source]}{decision.order_id && ` · ${decision.order_id}`}</dd></div>
        <div><dt>处理结果</dt><dd>{stepLabel[decision.next_step]}</dd></div>
      </dl> : <p className="muted inspector-hint">发送消息后查看本轮意图、订单来源和处理结果。</p>}
      <details className="prompt-details"><summary>查看模型接入 Prompt 草案</summary><pre>{promptExample}</pre></details>
    </details>
  </aside>
}

export function Merchant({ shopName, onExpired }: { shopName: string; onExpired: () => void }) {
  const [conversation, setConversation] = useState<Conversation | null>(null)
  const [loading, setLoading] = useState(true)
  const [sending, setSending] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const lifecycle = useRef<AbortController | null>(null)
  const isSending = useRef(false)
  const cursor = useRef(0)
  const retry = useRef<{ fingerprint: string; key: string } | undefined>()

  function apply(snapshot: Conversation) {
    const next = snapshot.turns.at(-1)?.id ?? 0
    if (next < cursor.current) return
    cursor.current = next
    setConversation(snapshot)
  }

  function report(cause: unknown, signal: AbortSignal, background = false) {
    if (signal.aborted) return
    if (cause instanceof APIError && cause.status === 401) onExpired()
    else if (!background) setError(errorText(cause))
  }

  async function refresh(signal: AbortSignal, background = false) {
    try {
      const snapshot = await request<Conversation>('/support/conversation', { signal })
      if (!signal.aborted) apply(snapshot)
    } catch (cause) {
      report(cause, signal, background)
    }
  }

  async function load(signal: AbortSignal) {
    setLoading(true)
    setError('')
    await refresh(signal)
    if (!signal.aborted) setLoading(false)
  }

  useEffect(() => {
    const controller = new AbortController()
    lifecycle.current = controller
    void load(controller.signal)
    return () => controller.abort()
  }, [onExpired])

  const connection = useEventRefresh(conversation ? '/support/conversation/events' : null,
                                      cursor.current, (signal) => void refresh(signal, true))

  async function send(message: Message) {
    const signal = lifecycle.current?.signal
    if (!signal || signal.aborted || !conversation || isSending.current) return
    isSending.current = true
    setSending(true)
    setError('')
    const fingerprint = JSON.stringify(message)
    const key = retry.current?.fingerprint === fingerprint ? retry.current.key : crypto.randomUUID()
    retry.current = { fingerprint, key }
    try {
      const snapshot = await request<Conversation>('/support/messages', { body: message, key, signal })
      if (signal.aborted) return
      apply(snapshot)
      if ('text' in message) setDraft((value) => value.trim() === message.text ? '' : value)
      retry.current = undefined
    } catch (cause) {
      if (cause instanceof APIError && cause.status === 409) retry.current = undefined
      report(cause, signal)
    } finally {
      isSending.current = false
      if (!signal.aborted) setSending(false)
    }
  }

  const latestMerchantTurn = conversation?.turns.filter((turn) => turn.buyer_message !== null).at(-1)
  return <main className="page">
    <div className="page-title">
      <div><h1>平台客服</h1><p>查询店铺订单物流，处理物流停滞退款。</p></div>
      <span className="badge">演示店铺</span>
    </div>
    <div className="merchant-layout">
      <section className="panel chat-panel" aria-label="客服对话">
        <header className="chat-header">
          <span className="avatar platform-avatar" aria-hidden="true"><MessageCircle size={20} /></span>
          <div><h2>商家服务专席</h2><p className="muted">订单物流与售后</p></div>
          {conversation && <span className="connection" data-phase={connection}>{connectionLabel[connection]}</span>}
        </header>
        <StreamingScrollViewport label="会话滚动窗口" className="merchant-scroll">
          <div className="conversation-turns" role="log" aria-label="聊天记录">
            {loading && <p className="muted" role="status">正在加载对话…</p>}
            {conversation && !conversation.turns.length &&
              <MerchantMessageRow messageKey="welcome" speaker="平台客服" role="assistant">
                <p>您好。您可以查询店铺订单的物流情况，或提交物流停滞退款申请。</p>
              </MerchantMessageRow>}
            {conversation?.turns.map((turn) => <Fragment key={turn.id}>
              {turn.buyer_message !== null && <MerchantMessageRow messageKey={`${turn.id}-merchant`} speaker={`${shopName} · 商家`} role="merchant">
                <p>{turn.buyer_message}</p>
              </MerchantMessageRow>}
              <MerchantMessageRow messageKey={`${turn.id}-reply`} speaker={turn.buyer_message === null ? '工单通知' : '平台客服'}
                                  role={turn.buyer_message === null ? 'notice' : 'assistant'}>
                <p>{turn.reply.text}</p>
                {turn.reply.tracking && <div className="tracking-reply">
                  <strong>{trackingLabel(turn.reply.tracking)}</strong><p>{turn.reply.tracking.last_event}</p>
                  <time dateTime={turn.reply.tracking.last_event_at}>{formatTime(turn.reply.tracking.last_event_at)}</time>
                </div>}
                {turn.id === latestMerchantTurn?.id && turn.reply.choices && turn.reply.choices.length > 0 && <div className="order-choices">
                  {turn.reply.choices.map((order) => <button type="button" className="choose-order" key={order.id}
                                                              disabled={sending} onClick={() => void send({ order_id: order.id })}>
                    <Photo order={order} /><span><strong>{order.title}</strong><small>{order.id}</small></span><ChevronRight size={16} />
                  </button>)}
                </div>}
              </MerchantMessageRow>
            </Fragment>)}
          </div>
        </StreamingScrollViewport>
        {error && <div className="chat-error"><p className="alert" role="alert">{error}</p>
          {!conversation && <Button type="button" size="sm" variant="outline"
                                     onClick={() => lifecycle.current && void load(lifecycle.current.signal)}>重新加载</Button>}</div>}
        {conversation && <MerchantComposer value={draft} onChange={setDraft} sending={sending}
                                          onSend={() => void send({ text: draft.trim() })}>
          <Button type="button" variant="secondary" size="sm" disabled={sending} onClick={() => void send({ text: '查一下店铺订单物流' })}>查询物流</Button>
          <Button type="button" variant="secondary" size="sm" disabled={sending} onClick={() => void send({ text: '这个订单可以退款吗？' })}>查看退款条件</Button>
          {conversation.selected_order && !conversation.ticket &&
            <Button type="button" variant="secondary" size="sm" disabled={sending} onClick={() => void send({ text: '申请退款' })}>申请退款</Button>}
        </MerchantComposer>}
      </section>
      <CaseContext conversation={conversation} decision={latestMerchantTurn?.reply.decision} disabled={sending}
                   onSwitch={() => void send({ text: '换个订单' })} />
    </div>
  </main>
}
