import { useState } from 'react'
import { api, media } from '../api'
import { useApi } from '../hooks'
import { Badge, Card, cleanError, Empty, fail, Fold, isWithin, Loading, Player, plural, runName, toast, usd, when, When, YouTubeLink } from '../ui'

function AIVideoNote({ runId }) {
  const d = useApi(`/api/runs/${runId}`)
  const ai = d.data?.state?.ai_clips
  if (!ai || !ai.total) return null
  return (
    <p className="muted">
      AI video: {ai.used} of {ai.total} clips came from the video model{ai.usd ? ` (GPU cost ${usd(ai.usd)})` : ''}.
      {ai.fallbacks?.length > 0 && ` ${ai.fallbacks.length} used motion graphics instead (${[...new Set(ai.fallbacks.map((f) => f.reason))].slice(0, 3).join('; ')}).`}
      {' '}Watch the AI scenes closely: models can draw wrong details, hands, text or faces. The upload is marked as altered or synthetic content.
    </p>
  )
}

const PRIVACY = { public: 'Public: anyone can find it', unlisted: 'Unlisted: only people with the link', private: 'Private: only you' }

function Approval({ run, videos, connected, settings, uploaded, onDone }) {
  const [choice, setPrivacy] = useState(null)
  const creator = run.params?.episode_format === 'creator'
  const privacy = choice || (!creator && settings?.public_publishing_enabled ? 'public' : 'private')
  const [dates, setDates] = useState({})
  const scheduled = Object.values(dates).some(Boolean)
  const [busy, setBusy] = useState(false)
  const mine = videos.filter((v) => v.run_id === run.id).sort((a, b) => (b.kind === 'long') - (a.kind === 'long'))
  const shorts = mine.filter((v) => v.kind === 'short').length
  const calibrating = settings && uploaded < settings.calibration_uploads
  const what = [mine.length - shorts > 0 && plural(mine.length - shorts, 'video'), shorts > 0 && plural(shorts, 'Short')].filter(Boolean).join(' and ')
  const approve = () => {
    if (scheduled && mine.some(v => !dates[v.id])) return alert('Choose a time for each video or clear every date.')
    const schedule = scheduled ? Object.fromEntries(mine.map(v => [v.id, new Date(dates[v.id]).toISOString()])) : {}
    const time = scheduled ? ' with public releases at these local times?\n' + mine.map(v => dates[v.id] + ' ' + v.metadata.title).join('\n') : ''
    if (!confirm(`Upload ${what} to your YouTube channel as ${scheduled ? "private" : privacy}${time}${scheduled ? "" : "?"}`)) return
    setBusy(true)
    api.post(`/api/runs/${run.id}/approve`, { privacy: scheduled ? 'private' : privacy, schedule })
      .then(() => { toast(`Uploading ${what}. Progress shows under Uploads.`); onDone() }).catch(fail).finally(() => setBusy(false))
  }
  const reject = () => confirm(`Reject “${runName(run)}”? Nothing will be uploaded, and this can't be undone.`)
    && api.post(`/api/runs/${run.id}/reject`).then(() => { toast('Rejected. Nothing was uploaded.'); onDone() }).catch(fail)
  return (
    <Card title={runName(run)} right={<Badge s={run.status} />} className="approval">
      <div className="review">
        {mine.map((v) => (
          <div key={v.id} className={v.kind}>
            <Player v={v} />
            <label>Public release · local time <input type="datetime-local" value={dates[v.id] || ''} onChange={e => setDates({...dates, [v.id]: e.target.value})} /></label>
            <p><b>{v.metadata?.title}</b><br />
              <span className="muted small">{v.kind === 'long' ? 'Full video' : 'Short'} · </span>
              <span className={`small ${v.qa?.passed ? 'ok' : 'error'}`}>quality {v.qa?.passed ? '✓' : '✗'}</span>{' '}
              <span className={`small ${v.compliance?.passed ? 'ok' : 'error'}`}>compliance {v.compliance?.passed ? '✓' : '✗'}</span>
              {v.thumbnail_url && <> · <a className="small" href={media(v.thumbnail_url)} target="_blank" rel="noreferrer">Open thumbnail</a></>}</p>
          </div>))}
      </div>
      <AIVideoNote runId={run.id} />
      <div className="row">
        <label>Who can see it <select disabled={scheduled} value={scheduled ? 'private' : privacy} onChange={(e) => setPrivacy(e.target.value)}>{Object.entries(PRIVACY).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>

      </div>
      {calibrating && <p className="warn small">The first {settings.calibration_uploads} uploads go up as {settings.calibration_privacy} for quality checks, whatever you choose here.</p>}
      {scheduled && <p className="warn small">All uploads stay private until their individual public release times. Schedule the full episode first. Set Related video in Studio before each Short goes live.</p>}
      <div className="row">
        <button className="primary" disabled={!connected || busy || !mine.length} onClick={approve}>{busy ? 'Starting upload…' : `Approve and upload ${what}`}</button>
        <button className="danger" onClick={reject}>Reject</button>
      </div>
      {connected === false && <p className="error">Connect your YouTube channel in Settings before approving.</p>}
    </Card>
  )
}

export function Publishing() {
  const runs = useApi('/api/runs', 5000)
  const videos = useApi('/api/videos', 10000)
  const pubs = useApi('/api/publications', 10000)
  const yt = useApi('/api/youtube/status')
  const settings = useApi('/api/settings')
  const sched = useApi('/api/schedule')
  const [all, setAll] = useState(false)
  if (!runs.data || !videos.data) return <Loading error={runs.error || videos.error} />
  const waiting = runs.data.filter((r) => r.status === 'awaiting_approval')
  const list = pubs.data || []
  const done = list.filter((p) => p.status === 'uploaded')
  const recent = done.filter((p) => isWithin(p.updated_at, 24)).length
  return (
    <>
      <h2>Ready for review{waiting.length > 0 && ` (${waiting.length})`}</h2>
      {waiting.length ? waiting.map((r) => <Approval key={r.id} run={r} videos={videos.data} connected={yt.data?.connected} settings={settings.data} uploaded={done.length}
        onDone={() => { runs.reload(); pubs.reload() }} />) : <Card><Empty>Nothing is waiting for you.</Empty></Card>}
      <h2>Uploads</h2>
      <Card>
        {list.length ? (
          <>
            <p className="muted">{done.length} uploaded, {recent} in the last 24 hours. YouTube limits how many a channel can upload a day, and Shorts count too.</p>
            <div className="scroll"><table><thead><tr><th>Video</th><th>Uploaded</th><th>Visibility</th><th>Status</th><th></th></tr></thead><tbody>
              {(all ? list : list.slice(0, 12)).map((p) => (
                <tr key={p.id}><td>{p.title || p.video_id.slice(-8)}{p.kind === 'short' && <span className="muted small"> · Short</span>}</td>
                  <td className="nowrap"><When t={p.updated_at} /></td>
                  <td>{p.privacy}{p.publish_at && <div className="muted small">publishes {when(p.publish_at)}</div>}</td>
                  <td><Badge s={p.status} />{p.error && p.status !== 'uploaded' && <div className="error small">{cleanError(p.error).slice(0, 200)}</div>}</td>
                  <td className="nowrap">{p.youtube_video_id && <YouTubeLink id={p.youtube_video_id}>Watch</YouTubeLink>}</td></tr>))}
            </tbody></table></div>
            {list.length > 12 && <button onClick={() => setAll(!all)}>{all ? 'Show fewer' : `Show all ${list.length}`}</button>}
          </>) : <Empty>No uploads yet.</Empty>}
      </Card>
      <Fold title="Automatic schedule" right={<Badge s={sched.data?.enabled ? 'active' : 'paused'} label={sched.data?.enabled ? 'on' : 'off'} />}>
        <p className="muted">Recurring jobs (UTC cron). Change them in Settings.</p>
        <div className="scroll"><table><tbody>{sched.data && Object.entries(sched.data.jobs).map(([k, j]) => (
          <tr key={k}><td>{j.description}</td><td><code>{j.cron}</code></td><td><Badge s={j.active ? 'active' : 'planned'} label={j.active ? 'on' : 'off'} /></td></tr>))}</tbody></table></div>
      </Fold>
    </>
  )
}
