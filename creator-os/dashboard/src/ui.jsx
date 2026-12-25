import { useEffect, useRef, useState } from 'react'
import { media } from './api'

export const Card = ({ title, children, right, className = '' }) => (
  <section className={`card ${className}`}>
    {(title || right) && <header><h3>{title}</h3>{right}</header>}
    {children}
  </section>
)

// A card whose body is folded away until asked for.
export const Fold = ({ title, children, right, open }) => (
  <details className="card fold" open={open}>
    <summary><h3>{title}</h3>{right}</summary>
    <div className="fold-body">{children}</div>
  </details>
)

const TONES = { completed: 'ok', succeeded: 'ok', uploaded: 'ok', passed: 'ok', active: 'ok', running: 'run', queued: 'run',
  awaiting_approval: 'warn', awaiting_script: 'warn', awaiting_gpu: 'warn', paused: 'warn', partial: 'warn', planned: 'muted', failed: 'bad', cancelled: 'muted', candidate: 'muted',
  produced: 'ok', selected: 'run' }
const LABELS = { awaiting_approval: 'ready for review', awaiting_script: 'waiting for script', awaiting_gpu: 'waiting for GPU' }
export const Badge = ({ s, label }) => <span className={`badge ${TONES[s] || 'muted'}`}>{label || LABELS[s] || String(s).replaceAll('_', ' ')}</span>

export const Err = ({ error }) => error ? <p className="error">{error.status === 401 ? 'Not signed in: enter your owner token in Settings.' : error.message}</p> : null
export const Loading = ({ error }) => error ? <Err error={error} /> : <p className="muted" role="status">Loading…</p>
export const Empty = ({ children }) => <p className="muted">{children}</p>

const date = (t) => new Date(t.endsWith?.('Z') || /[+-]\d\d:\d\d$/.test(t) ? t : t + 'Z')
export const when = (t) => (t ? date(t).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }) : '')
export const When = ({ t }) => (t ? <time dateTime={date(t).toISOString()} title={date(t).toLocaleString()}>{when(t)}</time> : null)
export const isWithin = (t, hours) => Boolean(t) && Date.now() - date(t).getTime() < hours * 3600e3
export const secs = (s) => {
  if (s == null) return ''
  if (s < 60) return `${s.toFixed(1)} s`
  const n = Math.round(s)
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`
}
export const usd = (n) => `$${(n || 0).toFixed(2)}`
export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`
export const runName = (r) => r.title || `Choosing a topic (${r.id.slice(-8)})`
export const cleanError = (e) => String(e || '').replace(/^(\w*(Error|Exception)): /, '')

// The pipeline's steps in order (backend/creator_os/orchestrator/graph.py), in plain words.
const STEPS = [['discover_topic', 'Choosing the topic'], ['research', 'Researching'], ['fact_check', 'Checking facts'], ['write_script', 'Writing the script'],
  ['storyboard', 'Planning the visuals'], ['quality_gate', 'Checking script quality'], ['voice', 'Recording the voice'], ['keyframes', 'Drawing key frames'],
  ['ai_clips', 'Preparing AI clips'], ['render_scenes', 'Rendering scenes'], ['edit_video', 'Editing the video'], ['shorts', 'Making the Shorts'],
  ['thumbnails', 'Making thumbnails'], ['seo', 'Writing title and description'], ['register_videos', 'Saving the videos'], ['video_qa', 'Checking video quality'],
  ['compliance', 'Checking compliance'], ['await_approval', 'Ready for your review'], ['publish', 'Uploading to YouTube']]
export const stepLabel = (s) => (STEPS.find(([k]) => k === s)?.[1]) || { done: 'Finished', rejected: 'Rejected by you', quality_failed: 'Stopped at the quality check' }[s] || (s ? s.replaceAll('_', ' ') : 'Waiting to start')

export function Progress({ run }) {
  const i = STEPS.findIndex(([k]) => k === run.current_step)
  const n = run.status === 'completed' ? STEPS.length : Math.max(0, i)
  return (
    <div className="progress">
      <div className="bar" role="progressbar" aria-label="Progress" aria-valuemin="0" aria-valuemax={STEPS.length} aria-valuenow={n}><i style={{ width: `${(n / STEPS.length) * 100}%` }} /></div>
      <span className="muted small">{stepLabel(run.current_step)}{i >= 0 && run.status !== 'completed' ? ` · step ${i + 1} of ${STEPS.length}` : ''}</span>
    </div>
  )
}

// Short messages in the corner, in place of the browser's alert boxes.
export const toast = (text, tone = 'ok') => window.dispatchEvent(new CustomEvent('toast', { detail: { text, tone } }))
export const fail = (e) => toast(e.status === 401 ? 'Not signed in. Enter your owner token in Settings.' : e.message, 'bad')
export function Toasts() {
  const [list, setList] = useState([])
  useEffect(() => {
    let n = 0
    const drop = (id) => setList((l) => l.filter((t) => t.id !== id))
    const on = (e) => {
      const id = ++n
      setList((l) => [...l.slice(-3), { id, ...e.detail }])
      if (e.detail.tone !== 'bad') setTimeout(() => drop(id), 6000)  // errors stay until closed
    }
    window.addEventListener('toast', on)
    return () => window.removeEventListener('toast', on)
  }, [])
  return (
    <div className="toasts" role="status" aria-live="polite">
      {list.map((t) => <div key={t.id} className={`toast ${t.tone}`}><span>{t.text}</span><button aria-label="Close message" onClick={() => setList((l) => l.filter((x) => x.id !== t.id))}>×</button></div>)}
    </div>
  )
}

// A video that only starts loading once it is close to the screen.
export function Player({ v }) {
  const ref = useRef(null)
  const [near, setNear] = useState(false)
  useEffect(() => {
    const o = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setNear(true); o.disconnect() } }, { rootMargin: '300px' })
    o.observe(ref.current)
    return () => o.disconnect()
  }, [])
  return (
    <div ref={ref} className={`player ${v.kind}`}>
      {near && (
        <video controls preload="metadata" aria-label={v.metadata?.title} poster={media(v.thumbnail_url) || undefined} src={media(v.file_url)}>
          {v.captions_vtt_url && <track kind="captions" srcLang="en" label="English" src={media(v.captions_vtt_url)} />}
        </video>)}
    </div>
  )
}

export const YouTubeLink = ({ id, children }) => <a href={`https://www.youtube.com/watch?v=${id}`} target="_blank" rel="noreferrer">{children || 'Watch on YouTube'}</a>

export const Phase2 = ({ title, children }) => (
  <Card title={title} right={<Badge s="planned" label="not built yet" />}>
    <p>{children}</p>
    <p className="muted">This page is a placeholder until its agents are built. Nothing on it is simulated.</p>
  </Card>
)

export function Checks({ checks }) {
  if (!checks?.length) return <Empty>No checks yet.</Empty>
  const rank = (c) => (c.passed ? 2 : c.severity === 'info' ? 1 : 0)  // problems first
  return (
    <div className="scroll"><table className="checks"><tbody>
      {[...checks].sort((a, b) => rank(a) - rank(b)).map((c) => (
        <tr key={c.check}><td className={['bad', 'muted', 'ok'][rank(c)]} aria-label={['Failed', 'Note', 'Passed'][rank(c)]}>{['✗', 'i', '✓'][rank(c)]}</td><td>{c.check.replaceAll('_', ' ')}</td><td className="muted">{String(c.detail)}</td></tr>
      ))}
    </tbody></table></div>
  )
}
