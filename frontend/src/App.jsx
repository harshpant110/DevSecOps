import { useCallback, useEffect, useRef, useState } from 'react'
import { api, resultUrl, solveChallenge } from './api.js'

const time = (t) => new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
const STATUS = { queued: 'In queue', running: 'Generating', succeeded: 'Ready', failed: 'Failed' }
const REASON = {
  provider_rejected: 'The provider rejected this brief. Your credits were returned.',
  provider_timeout: 'The provider timed out.',
  worker_lost: 'The worker stopped unexpectedly.',
  expired_in_queue: 'Nobody picked this up in time. Your credits were returned.',
  internal_error: 'Generation hit an internal error.',
}
const KIND = { grant: 'Credits added', reserve: 'Reserved', charge: 'Charged', release: 'Returned' }

export default function App() {
  const [me, setMe] = useState(undefined) // undefined: loading, null: signed out
  const refreshMe = useCallback(async () => {
    try {
      setMe(await api('/me'))
    } catch (e) {
      if (e.status === 401) setMe(null)
      else setMe((m) => m ?? null)
    }
  }, [])
  useEffect(() => { refreshMe() }, [refreshMe])

  if (me === undefined) return <p className="loading">Loading…</p>
  return me ? <Studio me={me} refreshMe={refreshMe} /> : <Auth onDone={refreshMe} />
}

function Auth({ onDone }) {
  const [mode, setMode] = useState('login')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const register = mode === 'register'

  async function submit(e) {
    e.preventDefault()
    const { email, password } = Object.fromEntries(new FormData(e.currentTarget))
    setBusy(true)
    setError('')
    try {
      await api(`/auth/${mode}`, { method: 'POST', body: { email, password, ...(register && await solveChallenge()) } })
      await onDone()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="auth">
      <h1>Ad Studio</h1>
      <p className="muted">Turn a product brief into a short video advert. Fictional demo: videos are simulated and accounts are synthetic.</p>
      <form className="card" onSubmit={submit}>
        <h2>{register ? 'Create an account' : 'Log in'}</h2>
        <label>Email<input name="email" type="email" required maxLength="254" autoComplete="username" placeholder="maya@example.test" /></label>
        <label>Password
          <input name="password" type="password" required minLength="12" maxLength="128" autoComplete={register ? 'new-password' : 'current-password'} />
          {register && <small>At least 12 characters. You start with 100 free credits.</small>}
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button disabled={busy}>{busy ? 'Please wait…' : register ? 'Create account' : 'Log in'}</button>
        <button type="button" className="link" onClick={() => { setMode(register ? 'login' : 'register'); setError('') }}>
          {register ? 'I already have an account' : 'Create a new account'}
        </button>
      </form>
    </main>
  )
}

function Studio({ me, refreshMe }) {
  const [jobs, setJobs] = useState([])
  const [next, setNext] = useState(null)
  const [entries, setEntries] = useState([])
  const [notice, setNotice] = useState('')
  const active = jobs.some((j) => j.status === 'queued' || j.status === 'running')

  const refresh = useCallback(async () => {
    try {
      const [j, c] = await Promise.all([api('/jobs'), api('/credits'), refreshMe()])
      setJobs((old) => [...j.jobs, ...old.filter((o) => !j.jobs.some((n) => n.id === o.id) && o.created_at < (j.jobs.at(-1)?.created_at ?? ''))])
      setNext((n) => n ?? j.next)
      setEntries(c.entries)
      setNotice('')
    } catch (e) {
      setNotice(e.message)
    }
  }, [refreshMe])

  useEffect(() => {
    refresh()
    const t = setInterval(refresh, active ? 4000 : 15000)
    return () => clearInterval(t)
  }, [refresh, active])

  async function submit(body, key) {
    await api('/generate', { method: 'POST', body, headers: { 'Idempotency-Key': key } })
    await refresh()
  }
  async function more() {
    const j = await api(`/jobs?before=${next}`)
    setJobs((old) => [...old, ...j.jobs])
    setNext(j.next ?? false)
  }
  async function logout() {
    await api('/auth/logout', { method: 'POST' }).catch(() => {})
    refreshMe()
  }

  return (
    <>
      <header>
        <strong>Ad Studio</strong>
        <span className="muted">{me.email}</span>
        <button className="link" onClick={logout}>Log out</button>
      </header>
      <main className="studio">
        <section aria-label="Credits" className="credits">
          <div><b>{me.available}</b> credits available</div>
          <div><b>{me.reserved}</b> reserved for videos in progress</div>
          <p className="muted">A video costs {me.job_cost} credits. They are reserved when you submit and charged only when the video is ready.</p>
        </section>
        {notice && <p className="error" role="alert">{notice}</p>}
        <div className="columns">
          <Generate me={me} submit={submit} />
          <section className="card">
            <h2>Your videos</h2>
            {jobs.length === 0 && <p className="muted">No videos yet. Describe a product to generate the first one.</p>}
            <ul className="jobs">
              {jobs.map((j) => <Job key={j.id} job={j} retry={() => submit(
                { product_name: j.product_name, brief: j.brief, style: j.style }, `retry-${j.id}`).catch((e) => setNotice(e.message))} />)}
            </ul>
            {next && <button className="link" onClick={more}>Show older videos</button>}
          </section>
        </div>
        <Ledger entries={entries} />
        {me.role === 'admin' && <Admin />}
      </main>
    </>
  )
}

function Generate({ me, submit }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const key = useRef(null) // kept until the server answers, so pressing the button again cannot order twice

  async function onSubmit(e) {
    e.preventDefault()
    const form = e.currentTarget
    setBusy(true)
    setError('')
    key.current ??= crypto.randomUUID()
    try {
      await submit(Object.fromEntries(new FormData(form)), key.current)
      key.current = null
      form.reset()
    } catch (err) {
      if (err.status) key.current = null
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2>New video</h2>
      <label>Product name<input name="product_name" required maxLength="80" placeholder="Nimbus Lunchbox" /></label>
      <label>Brief<textarea name="brief" rows="4" maxLength="500" placeholder="Who is it for, and what should they remember?" /></label>
      <label>Style
        <select name="style"><option value="cinematic">Cinematic</option><option value="playful">Playful</option><option value="minimal">Minimal</option></select>
      </label>
      {me.can_simulate && (
        <label>Demo outcome
          <select name="simulate">
            <option value="success">Succeeds</option>
            <option value="flaky">Fails once, then succeeds</option>
            <option value="fail">Fails, credits returned</option>
          </select>
        </label>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <button disabled={busy || me.available < me.job_cost}>{busy ? 'Submitting…' : `Generate video (${me.job_cost} credits)`}</button>
    </form>
  )
}

function Job({ job, retry }) {
  return (
    <li>
      {job.status === 'succeeded'
        ? <img src={resultUrl(job.id)} alt={`Simulated advert for ${job.product_name}`} width="160" height="90" />
        : <div className={`thumb ${job.status}`} aria-hidden="true" />}
      <div>
        <strong>{job.product_name}</strong>
        <span className={`badge ${job.status}`}>{STATUS[job.status]}</span>
        <p className="muted">
          Submitted {time(job.created_at)}{job.finished_at && `, finished ${time(job.finished_at)}`}
          {job.attempts > 1 && `, attempt ${job.attempts} of ${job.max_attempts}`}
        </p>
        {job.error_code && <p className="muted">{REASON[job.error_code] ?? job.error_code}{job.status === 'queued' && ' Trying again automatically.'}</p>}
        <code title="Job ID">{job.id}</code>
        {job.status === 'failed' && <button className="link" onClick={retry}>Try again</button>}
      </div>
    </li>
  )
}

function Ledger({ entries }) {
  return (
    <section className="card">
      <h2>Credit history</h2>
      <div className="scroll">
        <table>
          <thead><tr><th>Time</th><th>What</th><th>Job</th><th className="num">Balance</th><th className="num">Reserved</th></tr></thead>
          <tbody>
            {entries.map((e) => (
              <tr key={e.id}>
                <td>{time(e.created_at)}</td>
                <td>{KIND[e.kind]}{e.note && <span className="muted"> {REASON[e.note] ? '' : e.note}</span>}</td>
                <td>{e.job_id && <code>{e.job_id.slice(0, 8)}</code>}</td>
                <td className="num">{signed(e.balance_delta)}</td>
                <td className="num">{signed(e.reserved_delta)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
const signed = (n) => (n > 0 ? `+${n}` : n || '')

function Admin() {
  const [stats, setStats] = useState(null)
  const [message, setMessage] = useState('')
  const load = () => api('/admin/stats').then(setStats).catch((e) => setMessage(e.message))
  useEffect(() => { load() }, [])

  async function grant(e) {
    e.preventDefault()
    const form = e.currentTarget
    const { email, amount, note } = Object.fromEntries(new FormData(form))
    try {
      const r = await api('/admin/credits', { method: 'POST', body: { email, amount: Number(amount), note } })
      setMessage(`${r.email} now has a balance of ${r.balance}. This action was recorded.`)
      form.reset()
    } catch (err) {
      setMessage(err.message)
    }
  }

  return (
    <section className="card">
      <h2>Administration</h2>
      {stats && <p>{stats.queued} queued, {stats.running} running, {stats.succeeded} ready, {stats.failed} failed. {stats.credit_mismatches} accounts disagree with their ledger.</p>}
      <form className="inline" onSubmit={grant}>
        <label>Email<input name="email" type="email" required /></label>
        <label>Credits<input name="amount" type="number" min="1" max="10000" required /></label>
        <label>Reason<input name="note" required minLength="3" maxLength="200" /></label>
        <button>Add credits</button>
      </form>
      {message && <p role="status">{message}</p>}
    </section>
  )
}
