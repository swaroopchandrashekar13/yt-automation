import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import './styles.css'
import { setToken } from './api'
import { useApi } from './hooks'
import { Card, Toasts } from './ui'
import Agents from './pages/Agents'
import Command from './pages/Command'
import Compliance from './pages/Compliance'
import Money from './pages/Money'
import { Analytics, Competitors, Ideas, Niche } from './pages/Phase2'
import { ScriptStudio, ShortsStudio, VideoProduction } from './pages/Production'
import { Publishing } from './pages/Publishing'
import Settings from './pages/Settings'

const GROUPS = [
  ['', [['/', 'Home', Command], ['/publishing', 'Review and publish', Publishing]]],
  ['Content', [['/videos', 'Videos', VideoProduction], ['/shorts', 'Shorts', ShortsStudio], ['/scripts', 'Scripts', ScriptStudio], ['/ideas', 'Topic ideas', Ideas]]],
  ['Behind the scenes', [['/agents', 'Runs and agents', Agents], ['/money', 'Costs', Money], ['/compliance', 'Compliance', Compliance], ['/settings', 'Settings', Settings]]],
  ['Not built yet', [['/analytics', 'Analytics', Analytics], ['/niche', 'Niche intelligence', Niche], ['/competitors', 'Competitor analysis', Competitors]]],
]
const PAGES = GROUPS.flatMap(([, p]) => p)

function SignIn() {
  const [t, setT] = useState('')
  const save = (e) => { e.preventDefault(); setToken(t.trim()); location.reload() }
  return (
    <Card title="Sign in">
      <p>Enter your owner token. It is the <code>CREATOR_OS_OWNER_TOKEN</code> line in <code>backend/.env</code>, and it is kept only in this browser.</p>
      <form className="row" onSubmit={save}>
        <input type="password" aria-label="Owner token" autoFocus value={t} onChange={(e) => setT(e.target.value)} />
        <button className="primary" disabled={!t.trim()}>Sign in</button>
      </form>
    </Card>
  )
}

function Shell() {
  const { pathname } = useLocation()
  const [menu, setMenu] = useState(false)
  const { data, error } = useApi('/api/overview', 10000)
  const title = (PAGES.find(([p]) => p === pathname) || PAGES[0])[1]
  const waiting = data?.run_counts.awaiting_approval || 0
  useEffect(() => { setMenu(false); window.scrollTo(0, 0); document.title = `${title} · AI Creator OS` }, [pathname, title])
  return (
    <div className="shell">
      <nav className={menu ? 'open' : ''} aria-label="Main">
        <div className="brand"><Link to="/">AI Creator OS</Link>
          <button className="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>{menu ? 'Close' : 'Menu'}</button></div>
        <div className="links">
          {GROUPS.map(([g, pages]) => (
            <div key={g} className="group">
              {g && <div className="group-name">{g}</div>}
              {pages.map(([p, label]) => (
                <NavLink key={p} to={p} end>{label}{p === '/publishing' && waiting > 0 && <span className="count" aria-label={`${waiting} waiting for review`}>{waiting}</span>}</NavLink>))}
            </div>))}
        </div>
      </nav>
      <main>
        {error && error.status !== 401 && <p className="banner bad" role="alert">Can't reach the server. Check that it is running; this page reconnects by itself.</p>}
        <h1>{title}</h1>
        {error?.status === 401 ? <SignIn /> : <Routes>{PAGES.map(([p, , C]) => <Route key={p} path={p} element={<C />} />)}</Routes>}
      </main>
      <Toasts />
    </div>
  )
}

createRoot(document.getElementById('root')).render(<StrictMode><HashRouter><Shell /></HashRouter></StrictMode>)
