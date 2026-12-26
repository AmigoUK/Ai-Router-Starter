'use strict';
const $ = id => document.getElementById(id);
const esc = text => String(text ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const AGENTS = {claude: 'Claude', codex: 'Codex'};
const EVERY = 15000;  // milliseconds between two updates
const PAGES = {};     // name: {title, args, render}

// --- Formats: British English, the time zone of the configuration, 24-hour clock ---
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const CLOCK = new Intl.DateTimeFormat('en-GB', {timeZone: document.body.dataset.zone, year: 'numeric', month: 'numeric',
  day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
const parts = at => Object.fromEntries(CLOCK.formatToParts(new Date(at * 1000)).map(p => [p.type, p.value]));
const day = at => Number(parts(at).day) + ' ' + MONTHS[parts(at).month - 1];
const clock = at => parts(at).hour + ':' + parts(at).minute;
const when = at => day(at) === day(now()) && Math.abs(now() - at) < 86400 ? clock(at) : day(at) + ', ' + clock(at);
const hours = (value, places = 1) => Number(value).toFixed(places) + ' h';
const percent = value => Math.round(value) + '%';
const lasts = seconds => {
  const m = Math.floor(Math.max(0, seconds) / 60), h = Math.floor(m / 60);
  return h >= 48 ? Math.floor(h / 24) + ' d ' + h % 24 + ' h' : h ? h + ' h ' + m % 60 + ' min' : m + ' min';
};

// --- Pieces of a page. Every text that comes from data goes through esc() ---
const agent = name => '<span><span class="dot ' + esc(name) + '"></span>' + esc(AGENTS[name] || name) + '</span>';
const empty = text => '<div class="empty">' + esc(text) + '</div>';
const box = (title, html, side = '') =>
  '<section><div class="spread"><h2>' + esc(title) + '</h2><div class="dim">' + side + '</div></div>' + html + '</section>';
const bar = (value, name = '', label = '') => '<span class="track" ' + (label ? 'role="img" aria-label="' + esc(label) + '"' : 'aria-hidden="true"')
  + '><i class="' + esc(name) + '" data-width="' + Math.min(100, Math.max(0, value)) + '"></i></span>';
const table = (head, rows) => '<table><thead><tr>' + head.map(h => '<th>' + esc(h) + '</th>').join('') + '</tr></thead><tbody>'
  + rows.map(row => '<tr>' + row.map(cell => '<td>' + cell + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
const NO_LOGS = 'No Claude Code or Codex logs found. Run python3 -m panel setup.';

// What is wrong with the recording, on every page.
function warning({at, late, failed, unreadable}) {
  const lines = [];
  if (failed && !at) lines.push('Recording failed. No hours could be read.');
  else if (failed || late) lines.push('Recording ' + (failed ? 'failed' : 'is late') + '. '
    + (at ? 'Hours after ' + when(at) + ' may be missing.' : 'Nothing has been recorded yet.'));
  if (unreadable) lines.push(unreadable + (unreadable === 1 ? ' log' : ' logs') + ' could not be read. Hours may be missing.');
  return lines.map(line => '<div class="warning">▲ ' + esc(line) + '</div>').join('');
}

// --- Server ---
async function api(op, options = {}, seconds = 30) {
  const reply = await fetch(location.pathname, {method: 'POST', headers: {'Content-Type': 'application/json'}, cache: 'no-store',
    body: JSON.stringify({...options, op}), signal: AbortSignal.timeout?.(seconds * 1000)});
  let data = {};
  try { data = await reply.json() } catch { /* told by the status below */ }
  if (!reply.ok) throw Error(data.error || 'This address is no longer valid. Start the panel again and open the address it prints.');
  return data;
}
let noticeTimer;
function notice(text) {
  if ($('dialog').open) $('dialog-note').textContent = text;
  $('notice').textContent = text;
  $('notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $('notice').hidden = true }, 6000);
}
function dialog(title, html) {
  $('dialog-title').textContent = title;
  $('dialog-note').textContent = '';
  $('dialog-body').innerHTML = html;
  $('dialog').showModal();
}

// --- Pages ---
let page = '', turn = 0, offline = false, painted = '';
const DATA = {}, GOT = {};  // the last answer for each page, and when it came by this browser's clock
const now = () => DATA[page] ? DATA[page].at + (Date.now() - GOT[page]) / 1000 : Date.now() / 1000;

function status() {
  const at = DATA[page]?.at, old = at && now() - at > 4 * EVERY / 1000;
  $('status').textContent = offline ? 'Not connected. ' + (at ? 'Last update ' + when(at) : 'Is the panel running?')
    : !at ? 'Connecting…' : (old ? 'Last update ' : 'Updated ') + when(at);
  $('status').className = offline || old ? 'amber' : 'dim';
  $('view').classList.toggle('old', !!at && !!(offline || old));
}
const content = data => warning(data.recorder)
  + (data.recorder.failed && !data.recorder.at ? empty('Not available') : PAGES[page].render(data));
function paint() {
  const data = DATA[page], html = data ? content(data) : offline ? empty('Not available') : '<p>Loading…</p>';
  if (html !== painted) {
    const mark = element => element.id || element.dataset.key || element.textContent;
    const active = document.activeElement?.closest?.('#view') && mark(document.activeElement);
    $('view').innerHTML = painted = html;
    for (const line of $('view').querySelectorAll('[data-width]')) line.style.width = line.dataset.width + '%';
    if (active) [...$('view').querySelectorAll('button, select, summary')].find(e => mark(e) === active)?.focus({preventScroll: true});
  }
  status();
}
async function load() {
  const name = page, mine = ++turn;
  try {
    const data = await api('view', {name, ...PAGES[name].args?.()});
    if (mine !== turn) return;
    DATA[name] = data; GOT[name] = Date.now(); offline = false;
  } catch (error) {
    if (mine !== turn) return;
    offline = true;
    if (!(error instanceof TypeError)) notice(error.message);
  }
  paint();
}
function show() {
  const name = location.hash.slice(1);
  page = Object.hasOwn(PAGES, name) ? name : 'overview';
  painted = '';
  $('title').textContent = PAGES[page].title;
  document.title = PAGES[page].title + ' · ' + document.body.dataset.title;
  for (const button of document.querySelectorAll('nav button'))
    button.dataset.page === page ? button.setAttribute('aria-current', 'page') : button.removeAttribute('aria-current');
  scrollTo(0, 0);
  paint();
  load();
}
// One request per press: the button stays disabled until the answer.
async function refresh(button) {
  button.disabled = true;
  try { notice((await api('refresh', {}, 90)).message) } catch (error) { notice(error.message) } finally { button.disabled = false }
  load();
}
document.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.dataset.page) location.hash = button.dataset.page;
  else if ('close' in button.dataset) $('dialog').close();
  else if ('refresh' in button.dataset) refresh(button);
});
addEventListener('hashchange', show);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load() });
setInterval(() => {
  if (document.hidden) return;
  status();
  if (!$('dialog').open && document.activeElement?.tagName !== 'SELECT') load();
}, EVERY);
