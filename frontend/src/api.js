const BASE = document.querySelector('meta[name="api-base"]').content

const MESSAGES = {
  invalid_credentials: 'Email or password is incorrect.',
  email_taken: 'That email already has an account. Log in instead.',
  insufficient_credits: 'Not enough credits for another video.',
  too_many_active_jobs: 'You have reached the limit of videos in progress. Wait for one to finish.',
  invalid_request: 'Check the highlighted rules and try again.',
  challenge_failed: 'The sign-up check expired. Try again.',
  signup_unavailable: 'Sign-up is paused. Try again in a few minutes.',
  rate_limited: 'Too many requests. Wait a moment and try again.',
}

export async function api(path, { method = 'GET', body, headers } = {}) {
  let res
  try {
    res = await fetch(BASE + path, {
      method,
      headers: { ...(body && { 'Content-Type': 'application/json' }), ...headers },
      body: body && JSON.stringify(body),
    })
  } catch {
    throw Object.assign(new Error('Cannot reach the server. Nothing was charged.'), { status: 0 })
  }
  const data = res.status === 204 ? null : await res.json().catch(() => ({}))
  if (res.ok) return data
  const code = data.error ?? (res.status === 429 ? 'rate_limited' : 'error')
  const ref = data.request_id ? ` (reference ${data.request_id.slice(0, 8)})` : ''
  throw Object.assign(new Error((MESSAGES[code] ?? 'Something went wrong.') + ref), { status: res.status })
}

export const resultUrl = (id) => `${BASE}/jobs/${id}/result`

// Sign-up proof of work: find n so that SHA-256("nonce:n") starts with `bits` zero bits.
export async function solveChallenge() {
  const { nonce, bits } = await api('/auth/challenge')
  const encoder = new TextEncoder()
  for (let n = 0; ; n++) {
    const digest = await crypto.subtle.digest('SHA-256', encoder.encode(`${nonce}:${n}`))
    if (new DataView(digest).getUint32(0) >>> (32 - bits) === 0) return { challenge: nonce, solution: String(n) }
  }
}
