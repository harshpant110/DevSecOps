// Counts finished requests by route and status, so requests rejected at the edge are visible too.
function count(r) {
    ngx.shared.metrics.incr(`route="${r.variables.route}",status="${r.variables.status}"`, 1, 0);
    return '';
}

function expose(r) {
    const lines = ngx.shared.metrics.items().map((i) => `edxso_edge_requests_total{${i[0]}} ${i[1]}`);
    r.headersOut['Content-Type'] = 'text/plain; version=0.0.4';
    r.return(200, `# TYPE edxso_edge_requests_total counter\n${lines.join('\n')}\n`);
}

export default { count, expose };
