import { useEffect, useState } from 'react'
import { api, getToken, setToken } from '../api'
import { useApi } from '../hooks'
import { Badge, Card, Err, fail, Fold, toast } from '../ui'

const Status = ({ on }) => <Badge s={on ? 'active' : 'planned'} label={on ? 'ready' : 'not set up'} />

function SecretField({ name, label, configured, onSaved }) {
  const [v, setV] = useState('')
  const save = (value) => api.put(`/api/secrets/${name}`, { value }).then(() => { setV(''); toast(value ? `${label} saved.` : `${label} removed.`); onSaved() }).catch(fail)
  return (
    <div className="row">
      <label>{label} <Status on={configured} /></label>
      <input type="password" autoComplete="off" placeholder={configured ? 'Saved (hidden). Enter a new value to replace.' : 'Not set'} value={v} onChange={(e) => setV(e.target.value)} />
      <button disabled={!v} onClick={() => save(v)}>Save</button>
      {configured && <button className="danger" onClick={() => confirm(`Remove the saved ${label}?`) && save('')}>Remove</button>}
    </div>
  )
}

function GeminiSignIn({ flag }) {
  const g = useApi('/api/gemini/status')
  const [test, setTest] = useState(null)
  const connect = () => api.post('/api/gemini/connect').then((r) => { location.href = r.authorization_url }).catch(fail)
  const disconnect = () => confirm('Disconnect Gemini? The stored Google sign-in is revoked and deleted.') && api.post('/api/gemini/disconnect').then(() => { setTest(null); g.reload() })
  const runTest = () => { setTest({ running: true }); api.post('/api/gemini/test').then(setTest).catch((e) => setTest({ ok: false, error: e.message })) }
  const d = g.data
  return (
    <Card title="Gemini (Google sign-in)" right={<Status on={d?.connected} />}>
      {flag.get('gemini') === 'connected' && <p className="ok">Gemini connected.</p>}
      {flag.get('gemini_error') && <p className="error">Gemini sign-in failed ({flag.get('gemini_error')}). Try again.</p>}
      <p className="muted">
        Use Gemini with your Google account instead of an API key. You sign in on Google's page; usage counts against your
        Cloud project's Gemini quota. Uses the same OAuth client file as YouTube; add <code>{d?.redirect_uri}</code> as an
        authorised redirect URI and enable the Generative Language API (see docs/SETUP.md).
        {d && !d.client_secrets_present && ' First add your OAuth client file.'}
      </p>
      {d?.connected && <p>Connected{d.project ? <> · project <code>{d.project}</code></> : ''}</p>}
      {d?.active_auth === 'api_key' && d?.connected && <p className="muted">An API key is also set; it takes precedence over the sign-in.</p>}
      <div className="row">
        {d?.connected
          ? <button className="danger" onClick={disconnect}>Disconnect</button>
          : <button className="primary" onClick={connect}>Connect Gemini with Google</button>}
        {d?.active_auth && <button onClick={runTest} disabled={test?.running}>Test Gemini</button>}
      </div>
      {test && !test.running && (test.ok
        ? <p className="ok">Works via {test.auth === 'oauth' ? 'Google sign-in' : 'API key'} ({test.model}): “{test.reply}”</p>
        : <p className="error">Test failed{test.auth ? ` via ${test.auth === 'oauth' ? 'Google sign-in' : 'API key'}` : ''}: {test.error}</p>)}
    </Card>
  )
}

const LABELS = { claude_code: 'Claude Code (your Claude plan)', codex: 'Codex CLI (your ChatGPT plan)', assistant: 'Chat assistant over MCP',
  gemini: 'Gemini', openrouter: 'OpenRouter', bedrock: 'AWS Bedrock', offline: 'Offline composer' }

function LLMProviders() {
  const p = useApi('/api/llm/providers', 10000)
  const [tests, setTests] = useState({})
  const run = (name) => {
    setTests((t) => ({ ...t, [name]: { running: true } }))
    api.post('/api/llm/test', { provider: name }).then((r) => setTests((t) => ({ ...t, [name]: r })))
      .catch((e) => setTests((t) => ({ ...t, [name]: { ok: false, error: e.message } })))
  }
  const d = p.data
  return (
    <Card title="AI writing and research" right={d?.active?.text ? <Status on /> : <Status />}>
      <p className="muted">
        Tried in this order (CREATOR_OS_LLM_CHAIN). Claude Code and Codex run on this computer, signed in with your own Claude or
        ChatGPT plan; the chat assistant is Claude Desktop, Claude Code or Codex connected through the MCP server.
        See docs/SUBSCRIPTION_LLM.md.
      </p>
      <Err error={p.error} />
      {d && (
        <div className="scroll"><table><tbody>{d.providers.map((r) => (
          <tr key={r.name}>
            <td>{LABELS[r.name] || r.name}</td>
            <td><Status on={r.available || r.name === 'offline'} /></td>
            <td className="muted">{r.billing}{r.web_search ? ' · web search' : ''}
              {r.name === 'assistant' && r.presence && (r.presence.connected ? ` · ${r.presence.client} connected` : ' · no chat connected')}</td>
            <td>{r.available && !['offline', 'assistant'].includes(r.name) && <button onClick={() => run(r.name)} disabled={tests[r.name]?.running}>Test</button>}
              {tests[r.name] && !tests[r.name].running && (tests[r.name].ok
                ? <span className="ok"> OK ({tests[r.name].model})</span>
                : <span className="error"> {tests[r.name].error}</span>)}</td>
          </tr>))}</tbody></table></div>)}
      {d && <p className="muted">Next writing step uses: <b>{d.active.text || 'offline composer'}</b> · research and fact-checking use: <b>{d.active.web_search || 'curated seed packs only'}</b></p>}
    </Card>
  )
}

function VideoGen({ st, onSaved }) {
  const v = useApi('/api/video-gen', 15000)
  const [test, setTest] = useState(null)
  const run = () => { setTest({ running: true }); api.post('/api/video-gen/test').then(setTest).catch((e) => setTest({ ok: false, detail: e.message })) }
  const d = v.data
  const vg = st.video_gen || {}
  const has = (n) => st.secrets_configured.includes(n) || vg.env_secrets?.[n]
  return (
    <Card title="AI video (optional)" right={<Status on={d?.configured} />}>
      <p className="muted">
        Used when you pick "AI video clips" for a run, or for every run when CREATOR_OS_DEFAULT_VISUALS=ai_video. Clips are made by an
        open-source video model on a GPU you rent; any clip that fails, times out or would pass a spending cap uses motion graphics.
        To set it up, save your RunPod key here (or in .env) and run <code>python -m creator_os.cli gpu-setup</code> in the backend
        folder. The default, budget, rents an hourly 24 GB GPU for each run and deletes it when the clips are done; the setup makes
        one test clip, measures it and writes the settings. See docs/AI_VIDEO.md.
      </p>
      <Err error={v.error} />
      {d && (
        <div className="scroll"><table><tbody>
          <tr><td>Provider</td><td>{d.provider || 'none'} {d.hourly && '(hourly machine, stopped when the clips are done or idle)'} {d.detail && <span className="muted">· {d.detail}</span>}</td></tr>
          <tr><td>Quality profiles</td><td>{Object.entries(d.profiles).map(([k, p]) => <div key={k}><b>{k}</b> {p.model} <span className="muted">· {p.license} · about {p.est_gpu_s_per_clip} GPU s per clip{p.measured ? ' (measured)' : ''} at ${p.usd_per_hour}/h{p.machine === 'pod' ? ' · hourly GPU rented per run' : ''}{p.own_endpoint ? ' · own endpoint' : ''}{p.max_clips ? ` · up to ${p.max_clips} AI clips a video` : ''}</span></div>)}</td></tr>
          <tr><td>Defaults</td><td>visuals {d.default_visuals === 'ai_video' ? 'AI video clips' : 'motion graphics'} · profile {d.default_profile} · start from {d.start_from} · graphics overlay {d.overlay}</td></tr>
          <tr><td>Limits</td><td>${d.limits.max_usd_per_video} per video · ${d.limits.monthly_budget_usd} per month (spent ${d.spent_this_month_usd}) · {d.limits.max_minutes_per_video} min per video · {d.limits.clip_timeout_s}s per clip · {d.limits.clip_retries} retries · {d.limits.max_parallel_jobs} jobs at once{d.limits.max_ai_clips ? ` · up to ${d.limits.max_ai_clips} AI clips a video` : ''}</td></tr>
          <tr><td>Paid calls</td><td>{d.paid_calls_enabled ? 'allowed' : 'disabled (real GPU jobs are not sent)'}</td></tr>
        </tbody></table></div>)}
      {d && d.provider !== 'mock' && <SecretField name="runpod_api_key" label="RunPod API key" configured={has('runpod_api_key')} onSaved={onSaved} />}
      {d?.provider === 'http_worker' && <SecretField name="video_worker_token" label="GPU worker token" configured={has('video_worker_token')} onSaved={onSaved} />}
      {d?.provider && <button onClick={run} disabled={test?.running}>Check connection</button>}
      {test && !test.running && <span className={test.ok ? 'ok' : 'error'}> {test.ok ? 'Reachable' : 'Not reachable'}: {test.detail}</span>}
      <p className="muted small">The check only asks the provider whether it is up; it doesn't start a machine or run a job.</p>
    </Card>
  )
}

export default function Settings() {
  const [tok, setTok] = useState(getToken())
  const s = useApi('/api/settings')
  const yt = useApi('/api/youtube/status')
  const sched = useApi('/api/schedule')
  const [schedule, setSchedule] = useState(null)
  useEffect(() => { if (sched.data) setSchedule(sched.data) }, [sched.data])
  const flag = new URLSearchParams(location.hash.split('?')[1] || '')

  const connect = () => api.post('/api/youtube/connect').then((r) => { location.href = r.authorization_url }).catch(fail)
  const disconnect = () => confirm('Disconnect YouTube? Stored tokens are deleted.') && api.post('/api/youtube/disconnect').then(yt.reload)
  const saveSchedule = () => api.put('/api/schedule', schedule).then(() => { toast('Schedule saved.'); sched.reload() }).catch(fail)
  const st = s.data
  return (
    <>
      <Err error={s.error} />
      <Card title="YouTube channel" right={<Status on={yt.data?.connected} />}>
        {flag.get('youtube') === 'connected' && <p className="ok">Channel connected.</p>}
        {flag.get('youtube_error') && <p className="error">Connection failed ({flag.get('youtube_error')}). Try again.</p>}
        {yt.data?.connected ? (
          <>
            <p>{yt.data.channel?.title} <span className="muted">{yt.data.channel?.statistics?.subscriberCount} subscribers</span></p>
            {yt.data.error && <p className="error">{yt.data.error}</p>}
            <button className="danger" onClick={disconnect}>Disconnect</button>
          </>
        ) : (
          <>
            <p className="muted">Uses Google's official OAuth sign-in. You sign in on Google's page; this app never sees your password. {yt.data && !yt.data.client_secrets_present && 'First add your OAuth client file (see docs/SETUP.md).'}</p>
            <button className="primary" onClick={connect}>Connect YouTube</button>
          </>
        )}
      </Card>
      <LLMProviders />
      <GeminiSignIn flag={flag} />
      {st && (
        <Card title="AI provider keys">
          <p className="muted">Keys are encrypted on the server and never sent back to the browser. Keys set in the server's .env take precedence.</p>
          <SecretField name="elevenlabs_api_key" label="ElevenLabs API key" configured={st.secrets_configured.includes('elevenlabs_api_key') || st.env_secrets.elevenlabs_api_key} onSaved={s.reload} />
          <SecretField name="gemini_api_key" label="Gemini API key" configured={st.secrets_configured.includes('gemini_api_key') || st.env_secrets.gemini_api_key} onSaved={s.reload} />
          <SecretField name="openrouter_api_key" label="OpenRouter API key" configured={st.secrets_configured.includes('openrouter_api_key') || st.env_secrets.openrouter_api_key} onSaved={s.reload} />
          {!st.encryption_ready && <p className="error">CREATOR_OS_ENCRYPTION_KEY is not set on the server, so keys can't be stored here.</p>}
        </Card>)}
      {st && <VideoGen st={st} onSaved={s.reload} />}
      {st && (
        <Card title="Cost and publishing guards">
          <div className="scroll"><table><tbody>
            <tr><td>Paid provider calls</td><td>{st.allow_paid_calls ? 'allowed' : 'disabled'}</td></tr>
            <tr><td>Daily / monthly budget</td><td>${st.daily_budget_usd} / ${st.monthly_budget_usd}</td></tr>
            <tr><td>Calibration uploads</td><td>first {st.calibration_uploads} videos as {st.calibration_privacy}</td></tr>
            <tr><td>Public publishing</td><td>{st.public_publishing_enabled ? 'enabled' : 'disabled'}</td></tr>
            <tr><td>Provider order</td><td>LLM: {st.llm_chain} · voice: {st.tts_chain} · images: {st.image_chain}</td></tr>
          </tbody></table></div>
          <p className="muted">{st.note}</p>
        </Card>)}
      {schedule && (
        <Card title="Automation schedule (UTC)">
          <label><input type="checkbox" checked={schedule.enabled} onChange={(e) => setSchedule({ ...schedule, enabled: e.target.checked })} /> Run scheduled jobs</label>
          <div className="scroll"><table><tbody>{Object.entries(schedule.jobs).map(([k, j]) => (
            <tr key={k}>
              <td><input type="checkbox" checked={j.active} onChange={(e) => setSchedule({ ...schedule, jobs: { ...schedule.jobs, [k]: { ...j, active: e.target.checked } } })} /></td>
              <td>{j.description}</td>
              <td><input value={j.cron} onChange={(e) => setSchedule({ ...schedule, jobs: { ...schedule.jobs, [k]: { ...j, cron: e.target.value } } })} /></td>
            </tr>))}</tbody></table></div>
          <button onClick={saveSchedule}>Save schedule</button>
          <p className="muted">Scheduled runs still stop at the approval step; nothing is uploaded without you.</p>
        </Card>)}
      <Fold title="Owner token (sign-in)">
        <p className="muted">The token set in the server's CREATOR_OS_OWNER_TOKEN. It is kept only in this browser.</p>
        <div className="row"><input type="password" aria-label="Owner token" value={tok} onChange={(e) => setTok(e.target.value)} /><button onClick={() => { setToken(tok); location.reload() }}>Save</button></div>
      </Fold>
    </>
  )
}
