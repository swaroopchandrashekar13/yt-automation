import { useSearchParams } from 'react-router-dom'
import { useApi } from '../hooks'
import { Badge, Card, cleanError, Empty, Fold, Loading, Progress, runName, secs, when, When } from '../ui'
import { RunControls } from './Command'

function RunDetail({ id }) {
  const { data, error, reload } = useApi(`/api/runs/${id}`, 3000)
  if (!data) return <Loading error={error} />
  return (
    <Card title={runName(data)} right={<span className="actions"><Badge s={data.status} /> <RunControls run={data} onChange={reload} /></span>}>
      <Progress run={data} />
      {data.error && <p className="error">{cleanError(data.error)}</p>}
      <p className="muted small">Run {id.slice(-8)}{data.state?.topic?.score != null && ` · topic score ${data.state.topic.score}`}</p>
      {data.agents.length === 0 ? <Empty>No agent has started yet.</Empty> : (
        <div className="scroll"><table><thead><tr><th>Agent</th><th>Status</th><th>Attempt</th><th>Time</th><th>Started</th></tr></thead><tbody>
          {data.agents.map((a) => (
            <tr key={a.id}><td>{a.agent.replaceAll('_', ' ')}</td><td><Badge s={a.status} />{a.error && <div className="error small">{cleanError(a.error.split('\n')[0])}</div>}</td>
              <td>{a.attempt}</td><td>{secs(a.duration_s)}</td><td><When t={a.started_at} /></td></tr>))}
        </tbody></table></div>)}
    </Card>
  )
}

export default function Agents() {
  const [q, setQ] = useSearchParams()
  const agents = useApi('/api/agents')
  const runs = useApi('/api/runs', 5000)
  const run = q.get('run') || runs.data?.[0]?.id
  if (!runs.data) return <Loading error={runs.error} />
  return (
    <>
      {runs.data.length > 0 && (
        <label className="picker">Run
          <select value={run || ''} onChange={(e) => setQ({ run: e.target.value })}>
            {runs.data.map((r) => <option key={r.id} value={r.id}>{runName(r)} · {r.status.replaceAll('_', ' ')} · {when(r.created_at)}</option>)}
          </select>
        </label>)}
      {run ? <RunDetail key={run} id={run} /> : <Empty>No runs yet. Start one from Home.</Empty>}
      <Fold title="All agents and what they may do">
        <div className="scroll"><table><thead><tr><th>Agent</th><th>Responsibility</th><th>Permissions</th><th>Retries / timeout</th><th>Status</th></tr></thead><tbody>
          {(agents.data || []).map((a) => (
            <tr key={a.name}><td>{a.name}{a.part_of && <div className="muted small">part of {a.part_of}</div>}</td><td>{a.responsibility}</td>
              <td className="small">{(a.permissions || []).join(', ')}</td><td>{a.max_attempts ? `${a.max_attempts} / ${a.timeout_s}s` : ''}</td><td><Badge s={a.status} /></td></tr>))}
        </tbody></table></div>
      </Fold>
    </>
  )
}
