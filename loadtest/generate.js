// 50 people log in at the same moment, submit videos and watch their progress, as the dashboard does.
// Run through scripts/loadtest.sh, which seeds the users and records queue behaviour until it drains.
import http from 'k6/http'
import { check, sleep } from 'k6'
import { Counter, Rate, Trend } from 'k6/metrics'

const BASE = __ENV.BASE_URL
const JOBS_PER_USER = 2
const USERS = 50

const submitted = new Counter('jobs_submitted')
const failures = new Rate('unexpected_responses')
const loginTime = new Trend('login_ms', true)
const submitTime = new Trend('submit_ms', true)
const readTime = new Trend('read_ms', true)

export const options = {
  scenarios: { users: { executor: 'per-vu-iterations', vus: USERS, iterations: 1, maxDuration: '3m' } },
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    unexpected_responses: ['rate<0.01'],
    submit_ms: ['p(95)<500'],
    read_ms: ['p(95)<300'],
  },
}

const json = { 'Content-Type': 'application/json' }

function expect(res, trend, name, ...ok) {
  trend.add(res.timings.duration)
  const good = ok.includes(res.status)
  failures.add(!good, { step: name })
  check(res, { [`${name} ok`]: () => good })
  if (!good) console.log(`${name}: ${res.status} ${res.error || ''}`)
  return good
}

export default function () {
  const email = `load${String(__VU).padStart(2, '0')}@example.test`
  const credentials = JSON.stringify({ email, password: __ENV.LOADTEST_PASSWORD })
  for (let i = 0; i < 5; i++) {
    if (expect(http.post(`${BASE}/api/auth/login`, credentials, { headers: json }), loginTime, 'login', 200)) break
    sleep(2)
  }

  const jobs = []
  const end = Date.now() + 90000
  while (Date.now() < end) {
    if (jobs.length < JOBS_PER_USER) {
      const n = jobs.length
      const res = http.post(`${BASE}/api/generate`, JSON.stringify({ product_name: `Load test ${n}`, brief: 'Fictional' }),
        { headers: { ...json, 'Idempotency-Key': `load-${__ENV.RUN_ID}-${__VU}-${n}` } })
      if (expect(res, submitTime, 'submit', 202, 200)) {
        jobs.push(res.json('job_id'))
        submitted.add(1)
      }
    }
    for (const path of ['/api/me', '/api/jobs', ...jobs.slice(-1).map((id) => `/api/jobs/${id}`)])
      expect(http.get(`${BASE}${path}`, { tags: { name: path.replace(/[0-9a-f-]{36}/, '{id}') } }), readTime, 'read', 200)
    sleep(2 + Math.random() * 2)
  }
}

export function handleSummary(data) {
  const m = data.metrics
  const t = (x) => x && Object.fromEntries(Object.entries(x.values).map(([k, v]) => [k, Math.round(v * 10) / 10]))
  const out = {
    run: __ENV.RUN_ID, users: USERS,
    http_requests: m.http_reqs.values.count,
    requests_per_second: Math.round(m.http_reqs.values.rate * 10) / 10,
    jobs_submitted: m.jobs_submitted ? m.jobs_submitted.values.count : 0,
    unexpected_response_rate: m.unexpected_responses.values.rate,
    login_ms: t(m.login_ms), submit_ms: t(m.submit_ms), read_ms: t(m.read_ms),
  }
  const text = JSON.stringify(out, null, 2)
  return { stdout: text + '\n', [`/results/${__ENV.RUN_ID}-k6.json`]: text + '\n' }
}
