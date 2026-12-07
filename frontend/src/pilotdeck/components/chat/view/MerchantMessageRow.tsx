// Text and role layout adapted from PilotDeck MessageRow.tsx. See frontend/LICENSE.
import { Bell, MessageCircle } from 'lucide-react'
import type { ReactNode } from 'react'

export function MerchantMessageRow({ messageKey, speaker, role, children }: {
  messageKey: string
  speaker: string
  role: 'merchant' | 'assistant' | 'notice'
  children: ReactNode
}) {
  if (role === 'notice') {
    return <article className="conversation-notice" data-message-key={messageKey}>
      <Bell size={17} aria-hidden="true" />
      <div><strong>{speaker}</strong>{children}</div>
    </article>
  }

  const merchant = role === 'merchant'
  return <article className={merchant ? 'message-row from-merchant' : 'message-row from-platform'} data-message-key={messageKey}>
    {!merchant && <span className="avatar platform-avatar" aria-hidden="true"><MessageCircle size={15} /></span>}
    <div className="message-content">
      <div className="message-author">{speaker}</div>
      <div className={merchant ? 'pd-user-message-bubble message-bubble' : 'message-bubble'}>{children}</div>
    </div>
  </article>
}
