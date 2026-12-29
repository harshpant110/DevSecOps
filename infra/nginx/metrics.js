// Counts finished requests by route and status, so requests rejected at the edge are visible too.
const ROUTES = ['page', 'asset', 'auth', 'generate', 'admin', 'api'];
const STATUSES = ['200', '403', '429', '500', '502', '503', '504'];

function count(r) {
    ngx.shared.metrics.incr(`route="${r.variables.route}",status="${r.variables.status}"`, 1, 0);
    return '';
}

function expose(r) {
    // Start alertable series at zero. A counter that first appears at 259 looks like no increase at all.
    ROUTES.forEach((route) => STATUSES.forEach((s) => ngx.shared.metrics.add(`route="${route}",status="${s}"`, 0)));
    const lines = ngx.shared.metrics.items().map((i) => `edxso_edge_requests_total{${i[0]}} ${i[1]}`);
    r.headersOut['Content-Type'] = 'text/plain; version=0.0.4';
    r.return(200, `# TYPE edxso_edge_requests_total counter\n${lines.join('\n')}\n`);
}

export default { count, expose };
