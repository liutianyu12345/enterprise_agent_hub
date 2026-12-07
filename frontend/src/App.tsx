import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { ArrowRight, Layers3, LogOut } from 'lucide-react'
import { Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { APIError, errorText, request, type Account } from './api'
import { Merchant } from './Merchant'
import { RefundDesk, RefundRoute } from './RefundDesk'
import { Button } from './pilotdeck/components/ui/button'

function Brand() {
  return <div className="brand">
    <span className="brand-mark" aria-hidden="true"><Layers3 size={21} /></span>
    <div><strong>PilotDeck</strong><span>栖集商城</span></div>
  </div>
}

function Login({ onSignedIn, notice }: { onSignedIn: (account: Account) => void; notice: string }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function signIn(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      onSignedIn(await request<Account>('/login', { body: { username: username.trim(), password } }))
    } catch (cause) {
      setError(errorText(cause))
    } finally {
      setBusy(false)
    }
  }

  return <main className="login-page">
    <div className="login-intro">
      <Brand />
      <h1>商家服务台</h1>
      <p>查物流、跟进退款，在同一段对话里看到处理结果。</p>
    </div>
    <section className="panel login-card" aria-labelledby="login-title">
      <h2 id="login-title">登录</h2>
      <div className="login-roles" aria-label="演示账号">
        <Button type="button" variant="outline" aria-pressed={username === 'applicant'} onClick={() => setUsername('applicant')}>商家</Button>
        <Button type="button" variant="outline" aria-pressed={username === 'approver'} onClick={() => setUsername('approver')}>平台客服</Button>
      </div>
      <form className="login-form" onSubmit={signIn}>
        <label htmlFor="username">用户名</label>
        <input id="username" autoComplete="username" autoCapitalize="none" maxLength={40} required
               value={username} onChange={(event) => setUsername(event.target.value)} />
        <label htmlFor="password">密码</label>
        <input id="password" type="password" autoComplete="current-password" required
               value={password} onChange={(event) => setPassword(event.target.value)} />
        {(error || notice) && <p className="alert" role="alert">{error || notice}</p>}
        <Button type="submit" disabled={busy}>{busy ? '正在登录' : '登录'}<ArrowRight size={16} /></Button>
      </form>
    </section>
  </main>
}

export function App() {
  const [account, setAccount] = useState<Account | null>(null)
  const [loading, setLoading] = useState(true)
  const [signingOut, setSigningOut] = useState(false)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    async function restoreSession() {
      try {
        setAccount(await request<Account>('/me', { signal: controller.signal }))
      } catch (cause) {
        if (!controller.signal.aborted && !(cause instanceof APIError && cause.status === 401)) {
          setNotice(errorText(cause))
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void restoreSession()
    return () => controller.abort()
  }, [])

  const expire = useCallback(() => {
    setAccount(null)
    setNotice('会话已过期，请重新登录。')
  }, [])

  async function signOut() {
    setSigningOut(true)
    setNotice('')
    try {
      await request('/logout', { body: {} })
      setAccount(null)
    } catch (cause) {
      if (cause instanceof APIError && cause.status === 401) expire()
      else setNotice(errorText(cause))
    } finally {
      setSigningOut(false)
    }
  }

  if (loading) return <main className="loading-page" role="status">正在恢复登录状态…</main>
  if (!account) return <Login notice={notice} onSignedIn={(user) => { setNotice(''); setAccount(user) }} />

  const merchant = account.role === 'applicant'
  const displayName = merchant && account.username === 'applicant' ? '栖集生活馆' : account.username
  return <div className="app-frame">
    <header className="topbar">
      <div className="topbar-inner">
        <Brand />
        <nav aria-label={merchant ? '商家导航' : '客服导航'}>
          {merchant ? <NavLink to="/support">平台客服</NavLink> : <>
            <NavLink to="/inbox">待我审批</NavLink>
            <NavLink to="/reviewed">已处理</NavLink>
          </>}
        </nav>
        <div className="account">
          <span className="avatar account-avatar" aria-hidden="true">{displayName.slice(0, 1).toUpperCase()}</span>
          <span className="account-name">{displayName}</span>
          <Button type="button" variant="ghost" size="sm" onClick={() => void signOut()} disabled={signingOut}><LogOut />退出</Button>
        </div>
      </div>
    </header>
    {notice && <div className="page banner"><p className="alert" role="alert">{notice}</p></div>}
    <Routes>
      {merchant ? <Route path="/support" element={<Merchant shopName={displayName} onExpired={expire} />} /> : <>
        <Route path="/inbox" element={<RefundDesk key="inbox" scope="inbox" onExpired={expire} />} />
        <Route path="/reviewed" element={<RefundDesk key="reviewed" scope="reviewed" onExpired={expire} />} />
        <Route path="/task/:id" element={<RefundRoute username={account.username} onExpired={expire} />} />
      </>}
      <Route path="*" element={<Navigate to={merchant ? '/support' : '/inbox'} replace />} />
    </Routes>
  </div>
}
