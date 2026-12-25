import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { useApi } from '../hooks'
import { Badge, Card, cleanError, Empty, fail, Fold, Loading, plural, Progress, runName, toast, usd, When } from '../ui'

export function RunControls({ run, onChange }) {
  const act = (a) => api.post(`/api/runs/${run.id}/${a}`).then(onChange).catch(fail)
  const cancel = () => confirm(`Cancel “${runName(run)}”? It stops for good and can't be resumed.`) && act('cancel')
  return (
    <span className="actions">
      {['queued', 'running', 'awaiting_gpu'].includes(run.status) && <button onClick={() => act('pause')}>Pause</button>}
      {['paused', 'failed'].includes(run.status) && <button onClick={() => act('resume')}>Resume</button>}
      {!['completed', 'cancelled'].includes(run.status) && <button className="danger" onClick={cancel}>Cancel</button>}
    </span>
  )
}

export default function Command() {
  const { data, error, reload } = useApi('/api/overview', 4000)
  const topics = useApi('/api/topics')
  const [format, setFormat] = useState('')
  const [topic, setTopic] = useState('')
  const [custom, setCustom] = useState('')
  const [estimate, setEstimate] = useState(null)
  const [busy, setBusy] = useState(false)
  const sending = useRef(false)  // set at once, so a fast double click can't start two runs
  const [visualsChoice, setVisuals] = useState(null)
  const [profile, setProfile] = useState('')
  const [startFrom, setStartFrom] = useState('')
  const [maxClips, setMaxClips] = useState('')
  const vg = useApi('/api/video-gen')
  const defaultVisuals = vg.data?.default_visuals || 'motion_graphics'  // CREATOR_OS_DEFAULT_VISUALS on the server
  const visuals = format === 'quick_explainer' ? 'motion_graphics' : visualsChoice || defaultVisuals
  const ai = visuals === 'ai_video'
  const selectedProfile = (vg.data?.profiles || {})[profile || vg.data?.default_profile]
  const body = {
    ...(custom.trim() ? { topic_title: custom.trim() } : topic ? { topic_slug: topic } : {}),
    ...(format ? {episode_format: format} : {}),
    visuals,
    ...(ai ? { ...(profile ? { video_profile: profile } : {}), ...(startFrom ? { video_start_from: startFrom } : {}),
      ...(maxClips !== '' ? { max_ai_clips: Number(maxClips) } : {}) } : {}),
  }
  const start = (e) => {
    e.preventDefault()
    if (sending.current) return
    sending.current = true
    setBusy(true)
    api.post('/api/runs', body).then((r) => { setEstimate(r.estimate); setCustom(''); setTopic(''); toast('Started. You can follow its progress here.'); reload() })
      .catch(fail).finally(() => { sending.current = false; setBusy(false) })
  }
  if (!data) return <Loading error={error} />
  const c = data.run_counts
  const live = data.runs.filter((r) => ['running', 'queued', 'paused', 'awaiting_gpu', 'awaiting_script'].includes(r.status))
  const past = data.runs.filter((r) => !live.includes(r))
  const review = data.runs.filter((r) => r.status === 'awaiting_approval')
  return (
    <>
      {c.awaiting_approval > 0 && (
        <div className="banner warn">
          <span><b>{plural(c.awaiting_approval, 'video is', 'videos are')} ready for your review.</b> {review.slice(0, 2).map(runName).join('; ')}{c.awaiting_approval > 2 && ' and more'}</span>
          <Link className="button primary" to="/publishing">Review</Link>
        </div>)}
      {live.length > 0 && (
        <Card title="In progress">
          {live.map((r) => (
            <div key={r.id} className="live">
              <div className="live-head"><Link to={`/agents?run=${r.id}`}>{runName(r)}</Link><span className="actions"><Badge s={r.status} /> <RunControls run={r} onChange={reload} /></span></div>
              <Progress run={r} />
            </div>))}
        </Card>)}
      <form className="card" onSubmit={start}>
        <header><h3>Make a video</h3></header>
        <p className="muted">Your film and Shorts are researched, fact-checked and narrated. Nothing is uploaded until you approve it.</p>
        <div className="row">
          <select aria-label="Topic" value={topic} disabled={!!custom.trim()} onChange={(e) => setTopic(e.target.value)}>
            <option value="">Pick a topic for me</option>
            {topics.data?.candidates.filter((t) => t.status !== 'produced').map((t) => <option key={t.slug} value={t.slug}>{t.title}</option>)}
          </select>
          <input className="grow" aria-label="Your own topic" placeholder="or type your own topic" value={custom} maxLength={150} onChange={(e) => setCustom(e.target.value)} />
          <button className="primary" disabled={busy}>{busy ? 'Starting…' : 'Make video'}</button>
        </div>
        <div className="row">
          <label className="small">Format{' '}
            <select value={format} onChange={e => setFormat(e.target.value)}>
              <option value="">Channel default</option>
              <option value="quick_explainer">Quick Explainer ? 1?3 min</option>
              <option value="engineers_cut">Engineer's Cut ? 12?20 min</option>
              <option value="classic">Classic</option>
            </select>
          </label>
          <label className="small">Visuals{' '}
            <select disabled={format === 'quick_explainer'} value={visuals} onChange={(e) => setVisuals(e.target.value)}>
              <option value="motion_graphics">Motion graphics (free){defaultVisuals === 'motion_graphics' ? ', default' : ''}</option>
              <option value="ai_video">AI video clips on a rented GPU (paid){defaultVisuals === 'ai_video' ? ', default' : ''}</option>
            </select>
          </label>
          {ai && (
            <>
              <label className="small">Quality{' '}
                <select value={profile} onChange={(e) => setProfile(e.target.value)}>
                  <option value="">Default ({vg.data?.default_profile || 'budget'})</option>
                  {Object.entries(vg.data?.profiles || {}).map(([k, p]) => <option key={k} value={k}>{p.label || k} · about {usd(p.est_gpu_s_per_clip * p.usd_per_hour / 3600)} a clip{p.machine === 'pod' ? ' + machine start' : ''}</option>)}
                </select>
              </label>
              <label className="small">AI clips at most{' '}
                <input type="number" min="0" max="500" style={{ width: '6em' }} value={maxClips} onChange={(e) => setMaxClips(e.target.value)}
                  placeholder={String(selectedProfile?.max_clips || vg.data?.limits?.max_ai_clips || 'all')} title="0 = no limit. The rest of the video uses motion graphics." />
              </label>
              <label className="small">Start each clip from{' '}
                <select value={startFrom} onChange={(e) => setStartFrom(e.target.value)}>
                  <option value="">Default ({vg.data?.start_from || 'auto'})</option>
                  <option value="auto">Auto (keyframe for picture scenes, text for the rest)</option>
                  <option value="keyframe">Keyframe image</option>
                  <option value="text">Text prompt only</option>
                </select>
              </label>
            </>
          )}
        </div>
        {ai && vg.data && !vg.data.configured && <p className="error small">No GPU is set up ({vg.data.detail || 'see Settings'}). The run will wait up to the configured time and then use motion graphics.</p>}
        {ai && vg.data?.configured && !vg.data.paid_calls_enabled && vg.data.provider !== 'mock' && <p className="error small">Paid calls are off on the server, so no GPU job will be sent and this run will use motion graphics.</p>}
        {ai && selectedProfile?.machine === 'pod' && <p className="muted small">This profile rents an hourly GPU for the run and deletes it as soon as the clips are done, so nothing keeps billing between runs. Key scenes get AI footage first (picture scenes, then Shorts, then data scenes).</p>}
        {ai && <p className="muted small">Each clip that fails, times out or would pass the spending cap uses motion graphics instead. Nothing is uploaded without your approval.</p>}
        {custom.trim() && !data.llm_active?.web_search && <p className="error small">A new topic needs a provider with web search (Claude Code, Codex, a connected chat or Gemini). See Settings.</p>}
        {data.assistant?.pending_tasks > 0 && <p className="muted">{data.assistant.pending_tasks} step(s) are waiting for your chat assistant to answer through the MCP tools.</p>}
        {estimate && (
          <details className="small muted"><summary>Estimated cost: {usd(estimate.total_usd + (estimate.ai_video?.gpu_usd || 0))}</summary>
            <p>{estimate.assumptions.join(' ')}</p>
            {estimate.ai_video && <p>AI video: about {estimate.ai_video.clips} clips, {estimate.ai_video.gpu_hours} GPU hours, {usd(estimate.ai_video.gpu_usd)} (capped at {usd(estimate.ai_video.capped_at_usd)}), roughly {estimate.ai_video.wall_clock_minutes} minutes. {estimate.ai_video.assumptions.join(' ')}</p>}
          </details>)}
      </form>
      <div className="stats">
        <Link to="/videos"><b>{data.videos}</b><span>videos and Shorts made</span></Link>
        <Link to="/publishing"><b>{data.uploaded}</b><span>uploaded to YouTube</span></Link>
        <Link to="/money"><b>{usd(data.costs.month_usd)}</b><span>spent this month</span></Link>
      </div>
      <Card title="Recent videos" right={<Link className="small" to="/agents">All runs</Link>}>
        {past.length === 0 ? <Empty>Nothing finished yet.</Empty> : (
          <div className="scroll"><table><thead><tr><th>Video</th><th>Status</th><th>Started</th><th>Cost</th><th></th></tr></thead><tbody>
            {past.map((r) => (
              <tr key={r.id}>
                <td><Link to={`/agents?run=${r.id}`}>{runName(r)}</Link></td>
                <td><Badge s={r.status} />{r.error && <div className="error small">{cleanError(r.error).slice(0, 160)}</div>}</td>
                <td className="nowrap"><When t={r.created_at} /></td><td>{usd(r.cost_usd)}</td>
                <td>{r.status === 'awaiting_approval' ? <Link to="/publishing">Review</Link> : <RunControls run={r} onChange={reload} />}</td>
              </tr>))}
          </tbody></table></div>)}
      </Card>
      <Fold title="System status" right={data.youtube_connected ? <span className="muted small">YouTube connected</span> : <Badge s="failed" label="YouTube not connected" />}>
        <table><tbody>
          {[['llm', 'Writing and research'], ['tts', 'Voice'], ['images', 'Graphics'], ['video', 'AI video']].filter(([k]) => data.providers[k]).map(([k, label]) => (
            <tr key={k}><td>{label}</td><td>{data.providers[k].map((p) => <span key={p.name} className={`chip ${p.available ? 'on' : 'off'}`}>{p.name.replaceAll('_', ' ')}{p.available ? '' : ' (not set up)'}</span>)}</td></tr>))}
          <tr><td>Automatic schedule</td><td><span className={`chip ${data.schedule_enabled ? 'on' : 'off'}`}>{data.schedule_enabled ? 'on' : 'off'}</span></td></tr>
        </tbody></table>
      </Fold>
    </>
  )
}
