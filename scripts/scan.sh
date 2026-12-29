#!/usr/bin/env bash
# scripts/scan.sh [version]   security scans, the same locally and in CI. Exit code 1 means: do not release.
# BLOCKS:  any secret; HIGH or CRITICAL vulnerabilities that have a fix; HIGH or CRITICAL misconfigurations.
# WARNS:   everything lower, and anything without a fix yet.
set -uo pipefail
cd "$(dirname "$0")/.." || exit
version=${1:-current}
failed=0
gate() { # gate <name> <command...>
  local out; if out=$("${@:2}" 2>&1); then echo "PASS   $1"; else echo "BLOCK  $1"; echo "$out" | tail -40; failed=1; fi
}
warn() { echo "WARN   $1: $("${@:2}" 2>/dev/null | python3 -c '
import collections, json, sys
c = collections.Counter(v["Severity"] for r in json.load(sys.stdin).get("Results", []) for v in r.get("Vulnerabilities") or [])
print(", ".join(f"{n} {s.lower()}" for s, n in c.items()) or "none")')"; }
trivy() { docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:/repo:ro" -v edxso-trivy-cache:/root/.cache aquasec/trivy:0.77.0 "$@"; }
blocking=(--quiet --exit-code 1 --severity "HIGH,CRITICAL")

echo "scan of $(git rev-parse --short HEAD 2>/dev/null) and images :$version, $(date -Is)"
gate "secrets in git history (gitleaks)"       docker run --rm -v "$PWD:/repo:ro" zricethezav/gitleaks:v8.30.1 git /repo --no-banner --redact --no-color -v
gate "locked dependencies (trivy)"             trivy fs "${blocking[@]}" --scanners vuln --ignore-unfixed --include-dev-deps --skip-dirs node_modules /repo
gate "Dockerfiles (trivy)"                     trivy config "${blocking[@]}" --skip-dirs node_modules /repo
for i in edxso-backend edxso-edge; do
  gate "image $i (trivy)"                      trivy image "${blocking[@]}" --scanners vuln,secret --ignore-unfixed "$i:$version"
  warn "image $i, all severities and unfixed"  trivy image --quiet --scanners vuln -f json "$i:$version"
done
exit $failed
