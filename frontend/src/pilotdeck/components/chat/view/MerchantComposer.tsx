// Textarea and send action adapted from PilotDeck Composer.tsx. See frontend/LICENSE.
import type { FormEvent, ReactNode } from 'react'
import { ArrowUp } from 'lucide-react'
import { isImeEnterEvent } from '../../../utils/ime'
import { Button } from '../../ui/button'

export function MerchantComposer({ value, onChange, onSend, sending, children }: {
  value: string
  onChange: (value: string) => void
  onSend: () => void
  sending: boolean
  children: ReactNode
}) {
  function submit(event: FormEvent) {
    event.preventDefault()
    if (!sending && value.trim()) onSend()
  }

  return <form className="composer" onSubmit={submit}>
    <div className="quick-actions" aria-label="常用咨询">{children}</div>
    <div className="composer-box">
      <label className="sr-only" htmlFor="support-message">发送消息</label>
      <textarea id="support-message" value={value} maxLength={800} rows={2}
                placeholder="输入订单问题，按 Enter 发送" onChange={(event) => onChange(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.shiftKey && !isImeEnterEvent(event)) {
                    event.preventDefault()
                    event.currentTarget.form?.requestSubmit()
                  }
                }} />
      <Button type="submit" className="home-send-button" disabled={sending || !value.trim()}>
        {sending ? '发送中' : '发送'} <ArrowUp size={15} />
      </Button>
    </div>
  </form>
}
