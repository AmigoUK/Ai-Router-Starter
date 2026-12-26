// The first page: limits, work in progress, time per project.
// The state of a limit is told by icon and words, never by colour alone.
const STATES = {'used up': ['✕', 'red'], 'too fast': ['▲', 'amber'], 'nearly used': ['◆', 'amber'], 'old reading': ['⏱', 'amber'],
  ok: ['✓', 'good', 'lasts until reset'], renewed: ['↻', 'dim', 'renewed, waiting for a reading'], idle: ['○', 'dim', 'not in use']};

function limitState(row) {
  const [icon, tone, text] = row.status === 'ok' && row.pace == null ? ['○', 'dim', 'too early to judge'] : STATES[row.status] || ['?', 'dim'];
  const old = row.status === 'used up' && now() - row.read_at > 2400;
  const words = old ? 'used up, read ' + when(row.read_at) : row.status === 'old reading' ? 'read ' + when(row.read_at) : row.runs_out ? 'runs out ' + when(row.runs_out) : text || row.status;
  return '<span class="state ' + tone + '"><span aria-hidden="true">' + icon + '</span> ' + esc(words) + '</span>';
}
function limitRow(row) {
  const known = row.left != null && !['renewed', 'not reported'].includes(row.status);
  const reset = row.window ? row.window + (row.reset > now() ? ', resets ' + when(row.reset) : '') : '';
  const others = row.others.map(other => other.window + ': ' + (other.left == null ? other.status : percent(other.left) + ' left'));
  return '<li class="limit">' + agent(row.agent) + bar(known ? row.left : 0, row.agent, known ? percent(row.left) + ' left' : 'no current reading')
    + '<b>' + (known ? percent(row.left) : '—') + '</b>' + limitState(row) + '<span class="dim reset">' + esc(reset) + '</span>'
    + (others.length ? '<span class="dim others">' + esc(others.join(' · ')) + '</span>' : '') + '</li>';
}
PAGES.overview = {title: 'Overview', render(data) {
  const limits = data.limits.length ? '<ul class="list">' + data.limits.map(limitRow).join('') + '</ul>' : empty(NO_LOGS);
  const progress = data.progress.length
    ? table(['Project', 'Agent', 'Working for'], data.progress.map(r => [esc(r.project), agent(r.agent), lasts(now() - r.since)]))
    : empty('No agent is working');
  const time = data.time.length
    ? table(['Project', 'Today', '7 days', 'Total'], data.time.map(r => [esc(r.project), hours(r.today), '<b>' + hours(r.week) + '</b>', hours(r.total)]))
    : empty('No agent work in the last 7 days');
  return box('Limits', limits, data.limits.length ? '<button class="mini" data-refresh>Refresh</button>' : '')
    + box('In progress', progress) + box('Project time', time, '<button class="link" data-page="time">All projects ›</button>');
}};
