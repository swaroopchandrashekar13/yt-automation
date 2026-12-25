import { useState } from 'react'
import { media } from '../api'
import { useApi } from '../hooks'
import { Badge, Card, Checks, Empty, Err, Loading, Player, runName, secs, When, YouTubeLink } from '../ui'

const PAGE = 8
const TABS = [['meta', 'Description'], ['qa', 'Quality'], ['compliance', 'Compliance']]

function VideoCard({ v, pub }) {
  const [tab, setTab] = useState(null)
  const bad = [!v.qa?.passed && 'Quality', !v.compliance?.passed && 'Compliance'].filter(Boolean)
  return (
    <section className={`card video ${v.kind}`}>
      <Player v={v} />
      <div className="info">
        <h3>{v.metadata?.title || v.id}</h3>
        <p className="muted small">{secs(v.duration_s)} · made <When t={v.created_at} /></p>
        <p>
          {pub ? <Badge s="uploaded" label={`on YouTube · ${pub.privacy}`} /> : <Badge s="planned" label="not uploaded" />}{' '}
          {bad.length ? <Badge s="failed" label={`${bad.join(' and ')} check not passed`} /> : <Badge s="passed" label="checks passed" />}
        </p>
        <p className="links-row">
          {pub?.youtube_video_id && <YouTubeLink id={pub.youtube_video_id} />}
          {v.thumbnail_url && <a href={media(v.thumbnail_url)} target="_blank" rel="noreferrer">Open thumbnail</a>}
        </p>
        <div className="tabs">{TABS.map(([t, label]) => <button key={t} aria-expanded={tab === t} className={tab === t ? 'on' : ''} onClick={() => setTab(tab === t ? null : t)}>{label}</button>)}</div>
        {tab === 'meta' && <pre className="desc">{v.metadata?.description}{'\n\nTags: '}{(v.metadata?.tags || []).join(', ')}</pre>}
        {tab === 'qa' && <Checks checks={v.qa?.checks} />}
        {tab === 'compliance' && <Checks checks={v.compliance?.checks} />}
      </div>
    </section>
  )
}

function Library({ kind, noun }) {
  const { data, error } = useApi('/api/videos', 15000)
  const pubs = useApi('/api/publications', 15000)
  const [q, setQ] = useState('')
  const [show, setShow] = useState('all')
  const [n, setN] = useState(PAGE)
  if (!data) return <Loading error={error} />
  const up = Object.fromEntries((pubs.data || []).filter((p) => p.status === 'uploaded').map((p) => [p.video_id, p]))
  const all = data.filter((v) => v.kind === kind)
  if (!all.length) return <Empty>No {noun} yet. Start a video from Home.</Empty>
  const list = all.filter((v) => (v.metadata?.title || '').toLowerCase().includes(q.trim().toLowerCase()) && (show === 'all' || (show === 'up') === Boolean(up[v.id])))
  return (
    <>
      <div className="row">
        <input type="search" aria-label={`Search ${noun}`} placeholder={`Search ${noun} by title`} value={q} onChange={(e) => { setQ(e.target.value); setN(PAGE) }} />
        <select aria-label="Show" value={show} onChange={(e) => { setShow(e.target.value); setN(PAGE) }}>
          <option value="all">All</option><option value="up">On YouTube</option><option value="not">Not uploaded</option>
        </select>
        <span className="muted small">{list.length} of {all.length}</span>
      </div>
      {list.length === 0 && <Empty>Nothing matches. Try another word or show all.</Empty>}
      <div className={kind === 'short' ? 'grid shorts' : ''}>{list.slice(0, n).map((v) => <VideoCard key={v.id} v={v} pub={up[v.id]} />)}</div>
      {list.length > n && <button onClick={() => setN(n + PAGE)}>Show {Math.min(PAGE, list.length - n)} more</button>}
    </>
  )
}

export const VideoProduction = () => <Library kind="long" noun="videos" />
export const ShortsStudio = () => <Library kind="short" noun="Shorts" />

export function ScriptStudio() {
  const runs = useApi('/api/runs')
  const [picked, setRun] = useState('')
  const done = (runs.data || []).filter((r) => r.current_step && !['discover_topic', 'research', 'fact_check', 'write_script'].includes(r.current_step))
  const run = picked || done[0]?.id || ''
  const script = useApi(run ? `/api/runs/${run}/script` : null)
  if (!runs.data) return <Loading error={runs.error} />
  if (!done.length) return <Empty>No scripts yet. Start a video from Home.</Empty>
  const s = script.data
  return (
    <>
      <label className="picker">Script
        <select value={run} onChange={(e) => setRun(e.target.value)}>
          {done.map((r) => <option key={r.id} value={r.id}>{runName(r)}</option>)}
        </select>
      </label>
      <Err error={script.error && (script.error.status === 404 ? { message: 'This run has no saved script.' } : script.error)} />
      {s && !script.error && (
        <>
          <Card title={s.working_title || 'Script'}>
            <p className="muted">Written by {s.provider} · {s.sections?.length} sections</p>
            {s.sections?.map((sec) => (
              <div key={sec.id} className="section"><h4>{sec.title}</h4>
                {sec.beats.map((b, i) => <p key={i}>{b.text} {b.fact_ids?.length > 0 && <span className="muted small" title="Facts this line is based on">[{b.fact_ids.join(', ')}]</span>}</p>)}
              </div>))}
          </Card>
          {s.fact_check && (
            <Card title="Fact-check">
              <p className="muted">Method: {s.fact_check.method}. {s.fact_check.note}</p>
              {s.fact_check.rejected?.length ? (
                <div className="scroll"><table><thead><tr><th>Rejected claim</th><th>Why</th></tr></thead><tbody>
                  {s.fact_check.rejected.map((r) => <tr key={r.id}><td>{r.claim}</td><td>{r.reasons.join('; ')}</td></tr>)}
                </tbody></table></div>) : <Empty>No claims rejected.</Empty>}
            </Card>)}
        </>)}
    </>
  )
}
