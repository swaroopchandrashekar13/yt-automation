import { useApi } from '../hooks'
import { Card, Empty, Loading, usd } from '../ui'

export default function Money() {
  const { data, error } = useApi('/api/costs', 10000)
  if (!data) return <Loading error={error} />
  return (
    <>
      <div className="stats">
        <div><b>{usd(data.today_usd)}</b><span>today (budget {usd(data.daily_budget_usd)})</span></div>
        <div><b>{usd(data.month_usd)}</b><span>this month (budget {usd(data.monthly_budget_usd)})</span></div>
        <div><b>{data.paid_calls_enabled ? 'On' : 'Off'}</b><span>paid provider calls</span></div>
      </div>
      <Card title="Spend by provider (30 days)">
        {data.by_provider.length ? (
          <table><thead><tr><th>Provider</th><th>Calls</th><th>Cost</th></tr></thead><tbody>
            {data.by_provider.map((p) => <tr key={p.provider}><td>{p.provider}</td><td>{p.calls}</td><td>{usd(p.usd)}</td></tr>)}
          </tbody></table>) : <Empty>No provider calls recorded.</Empty>}
        <p className="muted">Costs are recorded from each provider's usage and the price table in the server config. Free-tier calls are recorded at $0.</p>
      </Card>
      <Card title="Revenue">
        <p>Revenue appears here once the channel is in the YouTube Partner Program and the Analytics API reports it. No RPM, CPM or revenue forecast is shown, because there is no data to base one on yet.</p>
      </Card>
    </>
  )
}
