/* hydra gui — local front-end logic */
'use strict';

const $ = (id) => document.getElementById(id);
const fmtNum = new Intl.NumberFormat();
const FOUND_LINE = /^\[\d+\]\[[^\]]+\]\s+host:\s+\S+.*\blogin:\s+\S+\s+password:/;

const state = {
  meta: null,
  activeId: null,
  job: null,
  offset: 0,
  timer: null,
  fsPath: null,
  fsParent: null,
  fsEntries: [],
  fsPicked: null,
  browseField: null,
  follow: true,
  previewTimer: null,
  interacted: false,
  allServices: [],
};

/* ------------------------------------------------------------------ utils */

function toast(message) {
  const el = $('toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 1600);
}

async function copyText(text) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    toast('copied');
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand('copy');
    area.remove();
    toast('copied');
  }
}

function fmtDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '—';
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
           : `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function fmtBytes(bytes) {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${unit === 0 ? value : value.toFixed(1)} ${units[unit]}`;
}

function fmtWhen(epoch) {
  if (!epoch) return '—';
  const date = new Date(epoch * 1000);
  return date.toLocaleString(undefined, {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

function statusLabel(status) {
  return ({
    running: 'running', queued: 'queued', finished: 'done', stopped: 'stopped',
    interrupted: 'interrupted', error: 'error',
  })[status] || status || 'idle';
}

/* ------------------------------------------------------------- meta setup */

function filterServiceList(query) {
  const q = (query || '').trim().toLowerCase();
  const all = state.allServices || [];
  if (!q) return all;
  return all.filter((s) => s.name.toLowerCase().includes(q) || String(s.port || '').includes(q));
}

function renderServiceOptions(list) {
  const select = $('service');
  if (!select) return;
  const prev = select.value;
  select.innerHTML = '';
  for (const svc of list) {
    const opt = document.createElement('option');
    opt.value = svc.name;
    opt.textContent = `${svc.name}  ·  ${svc.port}`;
    opt.dataset.port = svc.port;
    select.appendChild(opt);
  }
  if (prev && [...select.options].some((o) => o.value === prev)) select.value = prev;
  else if ([...select.options].some((o) => o.value === 'ssh')) select.value = 'ssh';
  else if (select.options.length) select.selectedIndex = 0;
}

function updateModuleHint() {
  const svc = ($('service')?.value || '').toLowerCase();
  const m = $('module_opts');
  if (!m) return;
  if (svc.includes('http-post-form') || svc.includes('http-get-form')) {
    m.placeholder = '/path:user=^USER^&pass=^PASS^:F=login failed';
  } else {
    m.placeholder = 'e.g. /path or OPT:value';
  }
}

async function loadMeta() {
  try {
    const res = await fetch('/api/meta');
    const meta = await res.json();
    state.meta = meta;
    $('version-pill').textContent = meta.version || 'hydra';
    $('bind-pill').textContent = `${meta.host}:${meta.port}`;

    state.allServices = (meta.services || []).map((s) => ({ name: s.name, port: s.port }));
    renderServiceOptions(filterServiceList(($('service-filter') && $('service-filter').value) || ''));
    updateServiceHint();

    const quick = $('quick-lists');
    quick.innerHTML = '';
    const qp = $('quick-pass');
    const ql = $('quick-login');
    const qc = $('quick-combo');
    if (qp) qp.innerHTML = '';
    if (ql) ql.innerHTML = '';
    if (qc) qc.innerHTML = '';
    for (const item of meta.quick_lists || []) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = item.name;
      btn.title = item.path;
      btn.addEventListener('click', () => takeQuickList(item.path));
      quick.appendChild(btn);
    }
    const bundled = (meta.quick_lists || []).filter((i) => i.bundled);
    if (bundled.length) {
      const addChip = (container, item, fieldId, modeName, modeVal) => {
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.textContent = item.name;
        chip.title = item.path;
        chip.addEventListener('click', () => {
          $(fieldId).value = item.path;
          const radio = document.querySelector(`input[name="${modeName}"][value="${modeVal}"]`);
          if (radio) radio.checked = true;
          refreshConditionals();
          updateFileMeta(fieldId, item.path);
          schedulePreview();
          toast(`${item.name} selected`);
        });
        container.appendChild(chip);
      };
      if (ql) { const l = document.createElement('span'); l.className = 'qi-label'; l.textContent = 'defaults:'; ql.appendChild(l); }
      if (qp) { const l = document.createElement('span'); l.className = 'qi-label'; l.textContent = 'defaults:'; qp.appendChild(l); }
      if (qc) { const l = document.createElement('span'); l.className = 'qi-label'; l.textContent = 'defaults:'; qc.appendChild(l); }
      for (const item of bundled) {
        const n = item.name.toLowerCase();
        if ((n.includes('cred') || n.includes('combo') || n.includes('pair')) && qc) addChip(qc, item, 'combo_file', 'pass_mode', 'combo');
        else if (n.includes('user') && ql) addChip(ql, item, 'login_file', 'login_mode', 'file');
        if ((n.includes('pass') || n.includes('password')) && qp) addChip(qp, item, 'password_file', 'pass_mode', 'file');
      }
    }
  } catch {
    $('version-pill').textContent = 'backend unreachable';
  }
}
function updateServiceHint() {
  const service = $('service').value;
  const host = $('host').value.trim();
  const port = $('port').value.trim();
  const option = $('service').selectedOptions[0];
  const defaultPort = option?.dataset.port || '';
  $('port').placeholder = defaultPort ? `default ${defaultPort}` : 'default';
  updateModuleHint();

  if ($('use-targets').checked) {
    $('target-hint').textContent = `${service}  ·  one target per line in the file`;
    return;
  }
  if (!host) {
    $('target-hint').textContent = `${service}://<host>`;
    return;
  }
  $('target-hint').textContent = `${service}://${host}${port ? `:${port}` : ''}`;
}

/* ----------------------------------------------------------- spec + form */

function currentMode(name) {
  const checked = document.querySelector(`input[name="${name}"]:checked`);
  return checked ? checked.value : null;
}

function collectSpec() {
  const val = (id) => ($(id)?.value ?? '').trim();
  const checked = (id) => Boolean($(id)?.checked);
  return {
    service: val('service'),
    host: val('host'),
    port: val('port'),
    use_targets_file: checked('use-targets'),
    targets_file: val('targets_file'),
    label: val('label'),
    login_mode: currentMode('login_mode') || 'single',
    login: val('login'),
    login_file: val('login_file'),
    pass_mode: currentMode('pass_mode') || 'single',
    password: $('password')?.value ?? '',
    password_file: val('password_file'),
    combo_file: val('combo_file'),
    brute_min: val('brute_min'),
    brute_max: val('brute_max'),
    brute_charset: [...document.querySelectorAll('#charset-boxes input:checked')].map((i) => i.value).join(''),
    brute_custom: val('brute_custom'),
    tasks: val('tasks'),
    timeout: val('timeout'),
    module_opts: val('module_opts'),
    proxy: val('proxy'),
    e_null: checked('e-null'),
    e_same: checked('e-same'),
    e_reverse: checked('e-reverse'),
    exit_fast: checked('exit-fast'),
    loop_users: checked('loop-users'),
    ssl: checked('ssl'),
    verbose: checked('verbose'),
  };
}

function refreshConditionals() {
  const targets = $('use-targets').checked;
  $('host-field').classList.toggle('hidden', targets);
  $('targets-row').classList.toggle('hidden', !targets);

  document.querySelectorAll('[data-panel^="login:"]').forEach((panel) => {
    panel.classList.toggle('hidden', panel.dataset.panel !== `login:${currentMode('login_mode')}`);
  });
  document.querySelectorAll('[data-panel^="pass:"]').forEach((panel) => {
    panel.classList.toggle('hidden', panel.dataset.panel !== `pass:${currentMode('pass_mode')}`);
  });
  updateServiceHint();
}

function showCmdError(message) {
  const el = $('cmd-error');
  if (!message) {
    el.classList.add('hidden');
    el.textContent = '';
    return;
  }
  el.textContent = message;
  el.classList.remove('hidden');
}

function schedulePreview() {
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(preview, 180);
}

async function preview() {
  const previewEl = $('cmd-preview');
  try {
    const res = await fetch('/api/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collectSpec()),
    });
    const data = await res.json();
    if (data.ok) {
      previewEl.textContent = data.command;
      previewEl.classList.remove('invalid');
      showCmdError('');
    } else if (state.interacted) {
      showCmdError(data.error || 'incomplete configuration');
    }
  } catch {
    showCmdError('backend unreachable');
  }
}

/* ------------------------------------------------------------- job control */

async function startAttack(event) {
  event.preventDefault();
  const button = $('start-btn');
  button.disabled = true;
  try {
    const res = await fetch('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collectSpec()),
    });
    const data = await res.json();
    if (!res.ok) {
      showCmdError(data.error || 'could not start attack');
      return;
    }
    attachJob(data);
    refreshHistory();
  } catch {
    showCmdError('backend unreachable');
  } finally {
    button.disabled = false;
  }
}

async function stopAttack() {
  if (!state.activeId) return;
  try {
    await fetch(`/api/jobs/${state.activeId}/stop`, { method: 'POST' });
    poll();
  } catch { /* ignore */ }
}

async function restoreJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/restore`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) { toast(data.error || 'restore failed'); return; }
    attachJob(data);
    refreshHistory();
    toast('session restored');
  } catch {
    toast('restore failed');
  }
}

async function deleteJob(jobId) {
  const ok = window.confirm(`Delete run ${jobId} and its log?`);
  if (!ok) return;
  try {
    await fetch(`/api/jobs/${jobId}`, { method: 'DELETE' });
    if (state.activeId === jobId) resetOutput();
    refreshHistory();
    toast('run deleted');
  } catch {
    toast('delete failed');
  }
}

async function openJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}?offset=0`);
    if (!res.ok) return;
    const job = await res.json();
    attachJob(job);
    localStorage.setItem('hydra-gui:last', jobId);
    highlightHistory();
  } catch { /* ignore */ }
}

function attachJob(job, { keepScroll = false } = {}) {
  state.activeId = job.id;
  state.job = job;
  state.offset = 0;
  state.follow = true;
  clearTimeout(state.timer);
  clearConsole();
  renderJob(job);
  appendLines(job.lines || [], { forceBottom: !keepScroll });
  state.offset = job.offset;
  localStorage.setItem('hydra-gui:last', job.id);
  history.replaceState(null, '', `#job=${encodeURIComponent(job.id)}`);
  highlightHistory();
  if (job.status === 'running' || job.status === 'queued') schedulePoll(400);
}

function schedulePoll(delay) {
  clearTimeout(state.timer);
  state.timer = setTimeout(poll, delay);
}

async function poll() {
  const id = state.activeId;
  if (!id) return;
  let delay = 0;
  try {
    const res = await fetch(`/api/jobs/${id}?offset=${state.offset}`);
    if (res.ok) {
      const job = await res.json();
      if (id !== state.activeId) return;
      appendLines(job.lines || []);
      state.offset = job.offset;
      state.job = job;
      renderJob(job);
      if (job.status === 'running' || job.status === 'queued') {
        delay = 600;
      } else {
        refreshHistory();
      }
    } else if (res.status === 404) {
      resetOutput();
      refreshHistory();
      return;
    }
  } catch {
    delay = 2500;
  }
  if (delay) schedulePoll(delay);
}

/* ------------------------------------------------------------------ render */

function clearConsole() {
  $('console').innerHTML = '';
}

function classForLine(line) {
  if (FOUND_LINE.test(line)) return 'found';
  if (/^\[ERROR\]/i.test(line)) return 'err';
  if (/^\[WARNING\]/i.test(line)) return 'warn';
  if (/^\[gui\]/.test(line)) return 'gui';
  if (/^Hydra v|^Hydra \(/.test(line)) return 'accent';
  if (/valid password found|successfully completed/i.test(line)) return 'found';
  return '';
}

function appendLines(lines, { forceBottom = false } = {}) {
  if (!lines || !lines.length) return;
  const consoleEl = $('console');
  const atBottom = consoleEl.scrollHeight - consoleEl.scrollTop - consoleEl.clientHeight < 48;
  const fragment = document.createDocumentFragment();
  for (const line of lines) {
    if (/\btries\/min,/.test(line)) continue; // progress lives in the stat bar
    const span = document.createElement('span');
    span.className = `ln ${classForLine(line)}`.trim();
    span.textContent = line;
    fragment.appendChild(span);
  }
  consoleEl.appendChild(fragment);
  while (consoleEl.childElementCount > 1800) consoleEl.removeChild(consoleEl.firstElementChild);
  if (forceBottom || atBottom || state.follow) consoleEl.scrollTop = consoleEl.scrollHeight;
}

function renderJob(job) {
  $('job-ref').textContent = job.id ? `#${job.id}` : '';
  $('console-title').textContent = job.id ? `${job.label || 'run'} — ${job.target || ''}` : 'hydra output';

  const pill = $('status-pill');
  pill.textContent = statusLabel(job.status);
  pill.className = `status-pill ${job.status || 'idle'}`;

  $('stop-btn').classList.toggle('hidden', job.status !== 'running');
  $('download-btn').classList.toggle('hidden', !job.id);
  $('restore-btn').classList.toggle('hidden', !(job.restorable && job.status !== 'running'));

  const progress = job.progress || {};
  const total = progress.total;
  const attempts = progress.attempts;
  const running = job.status === 'running' || job.status === 'queued';

  let tries = '—';
  if (attempts != null) tries = fmtNum.format(attempts);
  else if (running && total) tries = `0 / ${fmtNum.format(total)}`;
  else if (job.status === 'finished' && total) tries = fmtNum.format(total);

  let left = '—';
  if (progress.remaining != null) left = fmtNum.format(progress.remaining);
  else if (running && total) left = fmtNum.format(total);
  else if (job.status === 'finished') left = '0';

  $('stat-tries').textContent = tries;
  $('stat-rate').textContent = progress.rate != null ? `${progress.rate.toFixed(1)}/min` : '—';
  $('stat-left').textContent = left;
  $('stat-found').textContent = String((job.found || []).length);

  let percent = 0;
  if (job.status === 'finished') percent = 100;
  else if (total && attempts != null) percent = Math.min(100, (attempts / total) * 100);
  $('progress-fill').style.width = `${percent}%`;

  updateElapsed();

  renderFound(job.found || []);
}

function updateElapsed() {
  const job = state.job;
  if (!job || !job.started) { $('stat-elapsed').textContent = '—'; return; }
  const end = job.ended || (job.status === 'running' ? Date.now() / 1000 : job.started);
  $('stat-elapsed').textContent = fmtDuration(end - job.started);
}

function renderFound(found) {
  const block = $('found-block');
  const body = $('found-body');
  $('found-count').textContent = String(found.length);
  block.classList.toggle('hidden', found.length === 0);
  body.innerHTML = '';
  for (const entry of found) {
    const tr = document.createElement('tr');

    const service = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'svc';
    badge.textContent = `${entry.service}:${entry.port}`;
    service.appendChild(badge);
    tr.appendChild(service);

    for (const [value, cls] of [[entry.host, ''], [entry.login, ''], [entry.password, 'pw']]) {
      const td = document.createElement('td');
      if (cls) td.className = cls;
      td.textContent = value;
      tr.appendChild(td);
    }

    const actions = document.createElement('td');
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'copy';
    btn.textContent = 'copy';
    btn.addEventListener('click', () => copyText(`${entry.login}:${entry.password}`));
    actions.appendChild(btn);
    tr.appendChild(actions);
    body.appendChild(tr);
  }
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[ch]);
}

function resetOutput() {
  state.activeId = null;
  state.job = null;
  state.offset = 0;
  clearTimeout(state.timer);
  clearConsole();
  const empty = document.createElement('span');
  empty.className = 'muted';
  empty.textContent = 'No job selected. Configure an attack on the left and hit start.';
  $('console').appendChild(empty);
  $('job-ref').textContent = '';
  $('console-title').textContent = 'hydra output';
  const pill = $('status-pill');
  pill.textContent = 'idle';
  pill.className = 'status-pill idle';
  ['stat-elapsed', 'stat-tries', 'stat-rate', 'stat-left'].forEach((id) => { $(id).textContent = '—'; });
  $('stat-found').textContent = '0';
  $('progress-fill').style.width = '0%';
  $('stop-btn').classList.add('hidden');
  $('download-btn').classList.add('hidden');
  $('restore-btn').classList.add('hidden');
  renderFound([]);
  history.replaceState(null, '', location.pathname);
  highlightHistory();
}

/* ---------------------------------------------------------------- history */

async function refreshHistory() {
  try {
    const res = await fetch('/api/jobs');
    const jobs = await res.json();
    renderHistory(jobs);
    $('history-hint').textContent = jobs.length ? `${jobs.length} run${jobs.length === 1 ? '' : 's'} · click a row to open` : '';
    const last = localStorage.getItem('hydra-gui:last');
    if (!state.activeId && !location.hash && last && jobs.some((job) => job.id === last)) openJob(last);
  } catch { /* ignore */ }
}

function renderHistory(jobs) {
  const body = $('history-body');
  body.innerHTML = '';
  if (!jobs.length) {
    body.innerHTML = '<tr class="empty-row"><td colspan="6">No runs yet.</td></tr>';
    return;
  }
  for (const job of jobs) {
    const tr = document.createElement('tr');
    tr.dataset.job = job.id;
    if (job.id === state.activeId) tr.classList.add('active');

    const labelCell = document.createElement('td');
    const label = document.createElement('div');
    label.className = 'run-label';
    label.textContent = job.label || job.id;
    const target = document.createElement('span');
    target.className = 'target';
    target.textContent = job.target || '';
    labelCell.append(label, target);
    tr.appendChild(labelCell);

    const status = document.createElement('td');
    status.innerHTML = `<span class="status-pill ${job.status}">${statusLabel(job.status)}</span>`;
    tr.appendChild(status);

    const found = document.createElement('td');
    found.textContent = (job.found || []).length ? String(job.found.length) : '—';
    if ((job.found || []).length) found.className = 'pw';
    tr.appendChild(found);

    const started = document.createElement('td');
    started.textContent = fmtWhen(job.started || job.created);
    tr.appendChild(started);

    const duration = document.createElement('td');
    duration.textContent = job.started ? fmtDuration((job.ended || job.started) - job.started) : '—';
    tr.appendChild(duration);

    const actions = document.createElement('td');
    const wrap = document.createElement('div');
    wrap.className = 'row-actions';

    if (job.restorable && job.status !== 'running') {
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.className = 'ghost tiny';
      restore.textContent = 'restore';
      restore.title = 'Resume this saved session';
      restore.addEventListener('click', (event) => { event.stopPropagation(); restoreJob(job.id); });
      wrap.appendChild(restore);
    }

    const log = document.createElement('button');
    log.type = 'button';
    log.className = 'ghost tiny';
    log.textContent = 'log';
    log.title = 'Download output log';
    log.addEventListener('click', (event) => {
      event.stopPropagation();
      window.location.href = `/api/jobs/${job.id}/log`;
    });
    wrap.appendChild(log);

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'ghost tiny';
    del.textContent = 'del';
    del.title = 'Delete run';
    del.addEventListener('click', (event) => { event.stopPropagation(); deleteJob(job.id); });
    wrap.appendChild(del);

    actions.appendChild(wrap);
    tr.appendChild(actions);
    tr.addEventListener('click', () => openJob(job.id));
    body.appendChild(tr);
  }
}

function highlightHistory() {
  document.querySelectorAll('#history-body tr[data-job]').forEach((row) => {
    row.classList.toggle('active', row.dataset.job === state.activeId);
  });
}

/* -------------------------------------------------------------- fs dialog */

async function openFileBrowser(fieldId) {
  state.browseField = fieldId;
  state.fsPicked = null;
  $('fs-choose').disabled = true;
  $('fs-selected').textContent = '';
  $('fs-filter').value = '';

  const current = ($(fieldId)?.value || '').trim();
  let dir = state.meta?.home || '/';
  if (current) {
    const slash = current.lastIndexOf('/');
    if (slash > 0) dir = current.slice(0, slash);
  }
  const roots = state.meta?.roots || [];
  if (roots.length && !roots.some((root) => dir === root || dir.startsWith(`${root}/`))) {
    dir = state.meta.home || roots[0];
  }
  $('file-dialog').showModal();
  await fsLoad(dir);
}

async function fsLoad(path) {
  try {
    const res = await fetch(`/api/fs?path=${encodeURIComponent(path)}`);
    const data = await res.json();
    if (!res.ok) {
      toast(data.error || 'cannot open folder');
      const home = state.meta?.home;
      if (home && path !== home) await fsLoad(home);
      return;
    }
    state.fsPath = data.path;
    state.fsParent = data.parent;
    state.fsEntries = data.entries || [];
    state.fsPicked = null;
    $('fs-choose').disabled = true;
    $('fs-selected').textContent = '';
    $('fs-path').textContent = data.path;
    $('fs-path').title = data.path;
    renderFsList();
  } catch {
    toast('cannot open folder');
  }
}

function renderFsList() {
  const list = $('fs-list');
  const filter = $('fs-filter').value.trim().toLowerCase();
  const entries = state.fsEntries.filter((entry) => !filter || entry.name.toLowerCase().includes(filter));
  list.innerHTML = '';
  if (!entries.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = 'nothing here';
    list.appendChild(li);
    return;
  }
  for (const entry of entries) {
    const li = document.createElement('li');
    li.className = entry.dir ? 'dir' : 'file';
    if (entry.path === state.fsPicked) li.classList.add('picked');
    li.innerHTML = `<span class="ico">${entry.dir ? '▸' : '·'}</span>
      <span class="name">${escapeHtml(entry.name)}</span>
      <span class="size">${entry.dir ? 'dir' : escapeHtml(entry.size_human)}</span>`;
    li.addEventListener('click', () => {
      if (entry.dir) {
        fsLoad(entry.path);
      } else {
        state.fsPicked = entry.path;
        $('fs-selected').textContent = entry.path;
        $('fs-choose').disabled = false;
        document.querySelectorAll('#fs-list li').forEach((node) => node.classList.remove('picked'));
        li.classList.add('picked');
      }
    });
    li.addEventListener('dblclick', () => {
      if (!entry.dir) { state.fsPicked = entry.path; chooseFile(); }
    });
    list.appendChild(li);
  }
}

async function chooseFile() {
  if (!state.fsPicked || !state.browseField) return;
  const field = $(state.browseField);
  field.value = state.fsPicked;
  const chosen = state.fsPicked;
  const targetField = state.browseField;
  $('file-dialog').close();
  field.dispatchEvent(new Event('change', { bubbles: true }));
  field.dispatchEvent(new Event('input', { bubbles: true }));
  updateFileMeta(targetField, chosen);
  schedulePreview();
}

async function updateFileMeta(fieldId, path) {
  const meta = document.querySelector(`[data-meta="${fieldId}"]`);
  if (!meta) return;
  try {
    const res = await fetch(`/api/stat?path=${encodeURIComponent(path)}`);
    const data = await res.json();
    if (!res.ok) { meta.textContent = ''; return; }
    const lines = data.lines != null ? `${fmtNum.format(data.lines)} lines` : 'large file';
    meta.textContent = `${lines} · ${data.size_human}`;
  } catch {
    meta.textContent = '';
  }
}

function takeQuickList(path) {
  if (!state.browseField) return;
  $(state.browseField).value = path;
  const fieldId = state.browseField;
  $('file-dialog').close();
  updateFileMeta(fieldId, path);
  schedulePreview();
  toast('wordlist selected');
}

/* ---------------------------------------------------------------- import */

async function doImport() {
  const command = $('import-text').value.trim();
  const errorEl = $('import-error');
  errorEl.classList.add('hidden');
  if (!command) { errorEl.textContent = 'paste a command first'; errorEl.classList.remove('hidden'); return; }
  try {
    const res = await fetch('/api/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command }),
    });
    const data = await res.json();
    if (!res.ok) {
      errorEl.textContent = data.error || 'could not parse command';
      errorEl.classList.remove('hidden');
      return;
    }
    applySpec(data.spec);
    $('import-dialog').close();
    $('import-text').value = '';
    toast('loaded into form');
  } catch {
    errorEl.textContent = 'backend unreachable';
    errorEl.classList.remove('hidden');
  }
}

function ensureServiceOption(name) {
  const select = $('service');
  if (!name) return;
  if (![...select.options].some((option) => option.value === name)) {
    const option = document.createElement('option');
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
    if (!state.allServices.some((s) => s.name === name)) state.allServices.push({ name, port: '' });
  }
  select.value = name;
}

function applySpec(spec) {
  if (spec.service) ensureServiceOption(spec.service);

  const textFields = ['host', 'port', 'targets_file', 'label', 'login', 'login_file',
    'password', 'password_file', 'combo_file', 'brute_min', 'brute_max', 'brute_custom',
    'tasks', 'timeout', 'module_opts', 'proxy'];
  for (const id of textFields) {
    if (spec[id] !== undefined && spec[id] !== null && $(id)) $(id).value = spec[id];
  }
  if (spec.password !== undefined && $('password')) $('password').value = spec.password;

  $('use-targets').checked = Boolean(spec.use_targets_file);

  const setRadio = (name, value) => {
    const input = document.querySelector(`input[name="${name}"][value="${value}"]`);
    if (input) input.checked = true;
  };
  if (spec.login_mode) setRadio('login_mode', spec.login_mode);
  if (spec.pass_mode) setRadio('pass_mode', spec.pass_mode);

  for (const key of ['e_null', 'e_same', 'e_reverse', 'exit_fast', 'loop_users', 'ssl', 'verbose']) {
    const id = key.replace(/_/g, '-');
    if (spec[key] !== undefined && $(id)) $(id).checked = Boolean(spec[key]);
  }

  if (spec.brute_charset !== undefined) {
    const wanted = String(spec.brute_charset || '');
    document.querySelectorAll('#charset-boxes input').forEach((box) => {
      if (['a', 'A', '1', 's'].includes(box.value)) box.checked = wanted.includes(box.value);
    });
    if (!wanted && spec.brute_custom) { /* custom only */ }
  }

  refreshConditionals();
  schedulePreview();
}

/* ------------------------------------------------------------------ wiring */

async function resolveHost() {
  const input = $('host');
  const raw = (input.value || '').trim();
  if (!raw) { toast('enter a URL or hostname'); return; }
  const btn = $('resolve-btn');
  btn.disabled = true;
  try {
    const res = await fetch('/api/resolve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: raw }),
    });
    const data = await res.json();
    if (!res.ok || data.error) { toast(data.error || 'could not resolve'); return; }
    input.value = data.host || data.ip;
    if (data.port) $('port').value = String(data.port);
    if (data.service) {
      ensureServiceOption(data.service);
      $('service').value = data.service;
    }
    updateServiceHint();
    schedulePreview();
    toast(`resolved ${data.hostname} → ${data.ip}`);
  } catch {
    toast('resolve failed');
  } finally {
    btn.disabled = false;
  }
}

function resetForm() {
  $('attack-form').reset();
  if ($('service-filter')) $('service-filter').value = '';
  renderServiceOptions(state.allServices || []);
  if ([...$('service').options].some((o) => o.value === 'ssh')) $('service').value = 'ssh';
  document.querySelectorAll('[data-meta]').forEach((el) => { el.textContent = ''; });
  if ($('brute_min')) $('brute_min').value = '1';
  if ($('brute_max')) $('brute_max').value = '4';
  document.querySelectorAll('#charset-boxes input').forEach((b) => { b.checked = (b.value === 'a' || b.value === '1'); });
  showCmdError('');
  refreshConditionals();
  schedulePreview();
  toast('form reset');
}

function downloadFound() {
  const found = (state.job && state.job.found) || [];
  if (!found.length) { toast('no credentials to save'); return; }
  const text = found.map((e) => `${e.host}\t${e.service}:${e.port}\t${e.login}\t${e.password}`).join('\n') + '\n';
  const blob = new Blob([text], { type: 'text/plain' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `hydra-found-${state.activeId || 'run'}.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function wire() {
  $('attack-form').addEventListener('submit', startAttack);
  $('attack-form').addEventListener('input', () => {
    state.interacted = true;
    refreshConditionals();
    schedulePreview();
  });
  $('attack-form').addEventListener('change', () => {
    state.interacted = true;
    refreshConditionals();
    schedulePreview();
  });

  $('resolve-btn').addEventListener('click', resolveHost);
  $('host').addEventListener('change', () => {
    const v = ($('host').value || '').trim();
    if (v.includes('://')) resolveHost();
  });

  if ($('service-filter')) {
    const refilter = () => {
      renderServiceOptions(filterServiceList($('service-filter').value));
      updateServiceHint();
      schedulePreview();
    };
    $('service-filter').addEventListener('input', refilter);
    $('service-filter').addEventListener('keyup', refilter);
  }
  if ($('reset-btn')) $('reset-btn').addEventListener('click', resetForm);
  document.querySelectorAll('#cred-presets [data-user]').forEach((btn) => {
    btn.addEventListener('click', () => {
      $('login').value = btn.dataset.user || '';
      $('password').value = btn.dataset.pass == null ? '' : btn.dataset.pass;
      const lm = document.querySelector('input[name="login_mode"][value="single"]');
      const pm = document.querySelector('input[name="pass_mode"][value="single"]');
      if (lm) lm.checked = true;
      if (pm) pm.checked = true;
      refreshConditionals();
      schedulePreview();
      toast('preset applied');
    });
  });
  if ($('save-found')) $('save-found').addEventListener('click', downloadFound);

  $('stop-btn').addEventListener('click', stopAttack);
  $('restore-btn').addEventListener('click', () => state.activeId && restoreJob(state.activeId));
  $('download-btn').addEventListener('click', () => {
    if (state.activeId) window.location.href = `/api/jobs/${state.activeId}/log`;
  });
  $('copy-cmd').addEventListener('click', () => copyText($('cmd-preview').textContent));
  $('copy-found').addEventListener('click', () => {
    const found = (state.job?.found) || [];
    copyText(found.map((entry) => `${entry.host} ${entry.service} ${entry.login}:${entry.password}`).join('\n'));
  });

  $('scroll-btn').addEventListener('click', () => {
    state.follow = true;
    const el = $('console');
    el.scrollTop = el.scrollHeight;
    toast('following output');
  });
  $('console').addEventListener('scroll', () => {
    const el = $('console');
    state.follow = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
  });

  document.querySelectorAll('[data-browse]').forEach((button) => {
    button.addEventListener('click', () => openFileBrowser(button.dataset.browse));
  });

  for (const id of ['password_file', 'login_file', 'combo_file', 'targets_file']) {
    let handle;
    $(id).addEventListener('input', () => {
      clearTimeout(handle);
      const value = $(id).value.trim();
      const meta = document.querySelector(`[data-meta="${id}"]`);
      if (!value) {
        if (meta) meta.textContent = '';
        return;
      }
      handle = setTimeout(() => updateFileMeta(id, value), 450);
    });
  }

  $('fs-up').addEventListener('click', () => { if (state.fsParent) fsLoad(state.fsParent); });
  $('fs-filter').addEventListener('input', renderFsList);
  $('fs-choose').addEventListener('click', chooseFile);
  $('fs-list').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') chooseFile();
  });

  document.querySelectorAll('dialog [data-close]').forEach((button) => {
    button.addEventListener('click', () => button.closest('dialog').close());
  });

  $('import-btn').addEventListener('click', () => {
    $('import-error').classList.add('hidden');
    // prefill with the current preview when it looks complete
    const current = $('cmd-preview').textContent;
    if (current && !current.includes('…')) $('import-text').value = current;
    $('import-dialog').showModal();
  });
  $('import-go').addEventListener('click', doImport);
  $('import-text').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) doImport();
  });

  document.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      const form = $('attack-form');
      if (document.activeElement && form.contains(document.activeElement)) {
        event.preventDefault();
        form.requestSubmit();
      }
    }
  });

  window.addEventListener('beforeunload', () => clearTimeout(state.timer));
}

function init() {
  if (!state.allServices.length && $('service')) {
    state.allServices = [...$('service').options].map((o) => ({
      name: o.value,
      port: (o.textContent.match(/·\s*(\d+)/) || [])[1] || '',
    }));
  }
  wire();
  refreshConditionals();
  loadMeta().then(() => { refreshConditionals(); schedulePreview(); });
  refreshHistory();
  setInterval(updateElapsed, 1000);
  setInterval(() => { if (!state.job || state.job.status !== 'running') refreshHistory(); }, 20000);

  const match = /^#job=(.+)$/.exec(location.hash);
  if (match) openJob(decodeURIComponent(match[1]));
}

document.addEventListener('DOMContentLoaded', init);
