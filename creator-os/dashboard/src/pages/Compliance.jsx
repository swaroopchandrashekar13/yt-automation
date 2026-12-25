import { useApi } from '../hooks'
import { Badge, Checks, Empty, Fold, Loading, When } from '../ui'

export default function Compliance() {
  const { data, error } = useApi('/api/compliance', 10000)
  const videos = useApi('/api/videos')
  if (!data) return <Loading error={error} />
  if (!data.length) return <Empty>No compliance reports yet.</Empty>
  const names = Object.fromEntries((videos.data || []).map((v) => [v.id, v.metadata?.title]))
  const failed = data.filter((c) => !c.passed).length
  return (
    <>
      <p className="muted">{failed ? `${failed} of ${data.length} reports have a problem.` : `All ${data.length} reports passed.`} Open one to see its checks.</p>
      {data.map((c) => (
        <Fold key={c.id} open={!c.passed} title={names[c.video_id] || `Video ${c.video_id.slice(-8)}`} right={<span className="muted small"><When t={c.created_at} /> <Badge s={c.passed ? 'passed' : 'failed'} /></span>}>
          <Checks checks={c.checks} />
        </Fold>))}
    </>
  )
}
