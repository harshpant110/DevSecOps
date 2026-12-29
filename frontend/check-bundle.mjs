// Release gate: fail when the built frontend would call a developer machine or contains something private.
// This is the check that would have stopped the 10:05 deployment in the incident.
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const dir = process.argv[2] ?? 'dist'
const files = readdirSync(dir, { recursive: true }).filter((f) => /\.(html|js|css|map)$/.test(f))
const rules = [
  ['developer or internal address', /https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0|api:|10\.\d|192\.168\.)[^\s"'`]*/g],
  ['internal service or credential name', /postgres(ql)?:\/\/|redis:\/\/|edxso_(api|worker)|_DB_PASSWORD|PRIVATE KEY/g],
  ['proprietary prompt', /EDXSO-PROPRIETARY-PROMPT/g],
]

let bad = 0
for (const f of files) {
  if (f.endsWith('.map')) { console.error(`BLOCK ${f}: source map would publish the source`); bad++ }
  const text = readFileSync(join(dir, f), 'utf8')
  for (const [name, re] of rules)
    for (const m of text.match(re) ?? [])
      if (m !== 'http://localhost') { // React contains this bare string for URL parsing
        console.error(`BLOCK ${f}: ${name}: ${m}`)
        bad++
      }
}
const base = readFileSync(join(dir, 'index.html'), 'utf8').match(/name="api-base" content="([^"]*)"/)?.[1]
if (!base || !(base.startsWith('/') || base.startsWith('https://'))) { console.error(`BLOCK api-base is "${base}"`); bad++ }
console.log(`${files.length} files checked, api-base "${base}", ${bad} problem(s)`)
process.exit(bad ? 1 : 0)
