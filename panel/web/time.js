// Hours per project in one month, and the CSV file.
const MONTH = new Intl.DateTimeFormat('en-GB', {month: 'long', year: 'numeric', timeZone: 'UTC'});
const monthName = month => MONTH.format(new Date(month + '-15T12:00:00Z'));
const dateOf = date => Number(date.slice(8)) + ' ' + MONTHS[date.slice(5, 7) - 1];
const exact = value => hours(value, 2);
const opened = new Set();
let month;

const projectRow = (row, most) => '<details class="project" data-project="' + esc(row.project) + '"' + (opened.has(row.project) ? ' open' : '') + '>'
  + '<summary data-key="' + esc(row.project) + '"><span>' + esc(row.project) + '</span>' + bar(100 * row.work / most)
  + '<b>' + exact(row.work) + '</b><span>' + exact(row.session) + '</span><span>' + percent(row.share) + '</span></summary><div>'
  + table(['Day', 'Working time'], Object.entries(row.days).map(([date, h]) => [dateOf(date), exact(h)]))
  + table(['Agent', 'Working time'], Object.entries(row.agents).map(([name, h]) => [agent(name), exact(h)])) + '</div></details>';

function changedNote({changed, open}) {
  if (!changed) return '';
  return '<p' + (open ? '>' : ' class="amber">▲ ') + 'The file exported on ' + day(changed.at) + ', ' + clock(changed.at) + ' has '
    + exact(changed.exported) + '. ' + (changed.exported === changed.current ? 'The total is the same now, but hours moved between projects or days.'
      : 'The same projects now have ' + exact(changed.current) + '.') + (open ? '' : ' Export again if you bill from it.') + '</p>';
}
PAGES.time = {title: 'Time', args: () => month ? {month} : {}, render(data) {
  const most = Math.max(...data.projects.map(r => r.work), .01);
  const choice = '<select id="month" aria-label="Month">' + data.months.map(m =>
    '<option value="' + esc(m) + '"' + (m === data.month ? ' selected' : '') + '>' + monthName(m) + '</option>').join('') + '</select>';
  const rows = data.projects.length
    ? '<div class="columns"><span></span><span>Project</span><span class="wide"></span><span>Working time</span><span>Sessions</span><span>Share</span></div>'
      + data.projects.map(r => projectRow(r, most)).join('')
      + '<div class="total"><span></span><span>Total</span><span class="wide"></span><span>' + exact(data.totals.work) + '</span><span>'
      + exact(data.totals.session) + '</span><span></span></div>'
    : empty(data.agents.length ? 'No agent work recorded in ' + monthName(data.month) : NO_LOGS);
  return '<section><div class="spread">' + choice
    + (data.projects.length ? '<button class="primary" data-export>' + (data.open ? 'Export so far' : 'Export CSV') + '</button>' : '') + '</div>'
    + changedNote(data) + rows
    + (data.unassigned.work ? '<p>Without a project: ' + exact(data.unassigned.work) + ', not in the total.</p>' : '') + '</section>'
    + '<footer><p><b>Working time</b> is the time with at least one agent at work. Parallel work counts once. <b>Sessions</b> adds all '
    + 'sessions up, and share is a part of that. Agents work in parallel, so their hours can add up to more than the working time.</p>'
    + '<p>This computer only. ' + (data.first ? 'Recorded since ' + day(data.first) + '. ' : '') + 'Days follow ' + esc(document.body.dataset.zone) + '.</p></footer>';
}};

function exportDialog() {
  const data = DATA.time;
  dialog('Export ' + monthName(data.month), '<p>One row per day and project: date, project, hours.' + (data.open ? ' This month is not over yet.' : '') + '</p>'
    + data.projects.map(r => '<label class="check"><input type="checkbox" checked value="' + esc(r.project) + '"><span>' + esc(r.project)
      + ' <span class="dim">' + exact(r.work) + '</span></span></label>').join('')
    + (data.unassigned.work ? '<p>' + exact(data.unassigned.work) + ' without a project are not in this file.</p>' : '')
    + '<div class="end"><button class="primary" data-download="' + esc(data.month) + '" data-revision="' + esc(data.revision) + '">Download CSV</button></div>');
}
async function download(button) {
  const boxes = [...$('dialog-body').querySelectorAll('input')], chosen = boxes.filter(b => b.checked).map(b => b.value);
  if (!chosen.length) return notice('Choose at least one project.');
  button.disabled = true;
  try {
    const file = await api('export', {month: button.dataset.download, revision: button.dataset.revision,
      projects: chosen.length === boxes.length ? null : chosen});
    const link = document.createElement('a'), url = URL.createObjectURL(new Blob([file.csv], {type: 'text/csv;charset=utf-8'}));
    link.href = url; link.download = file.name; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    $('dialog').close();
    notice('Exported ' + exact(file.hours) + ' to ' + file.name);
    load();
  } catch (error) { notice(error.message) } finally { button.disabled = false }
}
document.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (button && 'export' in button.dataset) exportDialog();
  else if (button?.dataset.download) download(button);
});
document.addEventListener('change', event => {
  if (event.target.id !== 'month') return;
  month = event.target.value;
  delete DATA.time;
  paint();
  load();
});
document.addEventListener('toggle', event => {
  const project = event.target.dataset?.project;
  if (project == null || !event.target.isConnected) return;
  event.target.open ? opened.add(project) : opened.delete(project);
  if (DATA.time && page === 'time') painted = content(DATA.time);
}, true);
show();
