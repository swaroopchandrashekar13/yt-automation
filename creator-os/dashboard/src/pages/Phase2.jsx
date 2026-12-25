import { useApi } from '../hooks'
import { Badge, Card, Empty, Loading, Phase2, When, YouTubeLink } from '../ui'

export const Niche = () => (
  <Phase2 title="Niche Intelligence">Planned: score 30+ niches on audience demand, competition, monetisation potential, production cost, automation difficulty, copyright risk and long-term growth, with the evidence for every score. Today the pipeline works inside the history-and-engineering explainer niche set in the seed topics.</Phase2>
)

export const Competitors = () => (
  <Phase2 title="Competitor Analysis">Planned: public channel and video statistics from the YouTube Data API (titles, upload frequency, duration, views per day, comments) to find formats that work and gaps to fill. No other creator's videos are downloaded or reused.</Phase2>
)

export function Ideas() {
  const { data, error } = useApi('/api/topics')
  if (!data) return <Loading error={error} />
  return (
    <Card title="Topic candidates">
      <p className="muted">Scored by Topic Discovery. Signal values are editor estimates from the seed packs, not measured search data. Weights: {Object.entries(data.weights).map(([k, v]) => `${k} ${v}`).join(', ')}.</p>
      <div className="scroll"><table><thead><tr><th>Topic</th><th>Angle</th><th>Signals</th><th>Status</th></tr></thead><tbody>
        {data.candidates.map((t) => (
          <tr key={t.slug}><td><b>{t.title}</b><div className="muted small">{t.category} · {t.format}</div></td><td>{t.angle}</td>
            <td className="small">{t.signals && Object.entries(t.signals).map(([k, v]) => `${k} ${v}`).join(', ')}</td><td><Badge s={t.status} /></td></tr>))}
      </tbody></table></div>
    </Card>
  )
}

export function Analytics() {
  const pubs = useApi('/api/publications')
  const growth = useApi('/api/growth')
  const percent = n => n == null ? '—' : (100*n).toFixed(1)+'%'
  return (
    <>
      <Card title="Retention and subscriber gains">
        <p>Latest local YouTube snapshots. Each rate uses attributed subscriber gains per 1,000 engaged views. Compare matching dates and formats. A dash means data is unavailable.</p>
        {growth.data ? <>
          {growth.data.recommendations.map((x,i) => <p key={i} className="muted small">{x}</p>)}
          {growth.data.table.length ? <div className="scroll"><table>
            <thead><tr><th>Video</th><th>Window</th><th>Engaged</th><th>Viewed</th><th>5s</th><th>10s</th><th>30s</th><th>Gains</th><th>Gains / 1K</th></tr></thead>
            <tbody>{growth.data.table.map(r => <tr key={r.video_id}>
              <td><YouTubeLink id={r.video_id}>{r.title || r.video_id}</YouTubeLink><div className="muted small">{r.kind}</div></td>
              <td>{r.start} – {r.end}</td><td>{r.engagedViews ?? '—'}</td><td>{r.averageViewPercentage == null ? '—' : r.averageViewPercentage+'%'}</td>
              {[5,10,30].map(t => <td key={t}>{percent(r.watchRatio?.[t+'s'])}</td>)}
              <td>{r.subscribersGained ?? '—'}</td><td>{r.subscriberGainsPer1000Engaged ?? '—'}</td>
            </tr>)}</tbody>
          </table></div> : <Empty>Run creator-os analytics to collect the first snapshots.</Empty>}
        </> : <Loading error={growth.error} />}
      </Card>
      <Card title="Uploaded videos">
        {pubs.data?.filter((p) => p.status === 'uploaded').length ? (
          <table><tbody>{pubs.data.filter((p) => p.status === 'uploaded').map((p) => <tr key={p.id}><td><YouTubeLink id={p.youtube_video_id}>{p.title || p.youtube_video_id}</YouTubeLink></td><td>{p.privacy}</td><td><When t={p.updated_at} /></td></tr>)}</tbody></table>
        ) : <Empty>No uploads yet, so there is no analytics data.</Empty>}
      </Card>
    </>
  )
}
