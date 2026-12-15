/* ARAL panel — original frontend (vanilla JS, no build step) */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const state = { token: localStorage.getItem('aral_token'), admin: null, view: 'overview', data: {} };

const STATUS_FA = {
  active: 'فعال', disabled: 'غیرفعال', limited: 'محدود شده', expired: 'منقضی', on_hold: 'در انتظار شروع',
  connected: 'متصل', connecting: 'در انتظار', error: 'خطا',
};
const STATUS_CLASS = {
  active: 'ok', connected: 'ok', disabled: 'bad', limited: 'warn', expired: 'bad', on_hold: 'warn', error: 'bad', connecting: 'warn',
};
const PROTOCOLS = ['vless', 'vmess', 'trojan', 'shadowsocks'];
const NETWORKS = ['tcp', 'ws', 'grpc', 'xhttp', 'h2'];
const SECURITIES = ['none', 'tls', 'reality'];
const RESET_FA = { no_reset: 'بدون ریست', daily: 'روزانه', weekly: 'هفتگی', monthly: 'ماهانه' };

function formatBytes(n) {
  n = Number(n || 0);
  if (n < 1024) return n + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
  return n.toFixed(n >= 100 ? 0 : 1) + ' ' + units[i];
}
function formatDate(v) {
  if (!v) return '—';
  try { return new Date(v).toLocaleString('fa-IR', { dateStyle: 'short', timeStyle: 'short' }); } catch { return v; }
}
function toast(msg, isErr = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (isErr ? ' err' : '');
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('کپی شد'); }
  catch { toast('کپی نشد', true); }
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  if (state.token) headers.Authorization = 'Bearer ' + state.token;
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (res.status === 401) {
    clearSession();
    renderLogin();
    throw new Error('نشست منقضی شد؛ دوباره وارد شوید');
  }
  if (!res.ok) throw new Error((data && data.detail) || ('خطای ' + res.status));
  return data;
}

function clearSession() {
  state.token = null;
  state.admin = null;
  localStorage.removeItem('aral_token');
}

/* ---------------- modal ---------------- */
function openModal(title, bodyHtml, onSubmit) {
  const root = $('#modal-root');
  root.innerHTML = `<div class="modal-back"><div class="modal"><h3>${esc(title)}</h3>
    <form id="modal-form">${bodyHtml}
      <div class="modal-foot"><button type="button" class="btn ghost" id="modal-cancel">انصراف</button>
      <button type="submit" class="btn primary">ذخیره</button></div>
    </form></div></div>`;
  $('#modal-cancel').onclick = closeModal;
  $('.modal-back').addEventListener('click', (e) => { if (e.target.classList.contains('modal-back')) closeModal(); });
  $('#modal-form').onsubmit = async (e) => {
    e.preventDefault();
    try {
      await onSubmit(new FormData(e.target));
      closeModal();
    } catch (err) { toast(err.message, true); }
  };
}
function closeModal() { $('#modal-root').innerHTML = ''; }
function checkList(name, items, selected = []) {
  if (!items.length) return '<div class="muted">موردی موجود نیست</div>';
  return `<div class="checks">${items.map((it) => `
    <label class="check"><input type="checkbox" name="${name}" value="${it.value}" ${selected.includes(it.value) ? 'checked' : ''}/> ${esc(it.label)}</label>`).join('')}</div>`;
}
function selectHtml(name, options, selected, allowEmpty = false) {
  const opts = (allowEmpty ? [['', '—']] : []).concat(options.map((o) => (Array.isArray(o) ? o : [o, o])));
  return `<select class="input" name="${name}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(selected ?? '') ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
}

/* ---------------- auth screens ---------------- */
function authCard(inner, title, sub) {
  $('#app').innerHTML = `<div class="auth-wrap"><div class="auth-card">
    <div class="brand"><div class="logo">A</div><div><h1>ARAL</h1><small>${esc(sub)}</small></div></div>
    <h3 style="margin:0 0 14px">${esc(title)}</h3>${inner}</div></div>`;
}
function renderSetup() {
  authCard(`<form id="setup-form">
    <div class="field"><label>نام کاربری مدیر اصلی</label><input class="input" name="username" autocomplete="username" required /></div>
    <div class="field"><label>رمز عبور (حداقل ۶ کاراکتر)</label><input class="input" name="password" type="password" autocomplete="new-password" minlength="6" required /></div>
    <div class="field"><label>تکرار رمز عبور</label><input class="input" name="confirm" type="password" required /></div>
    <button class="btn primary" style="width:100%;justify-content:center">راه‌اندازی پنل</button></form>`,
    'راه‌اندازی اولیه', 'پنل مدیریت پروکسی');
  $('#setup-form').onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    if (fd.get('password') !== fd.get('confirm')) return toast('رمزها یکسان نیستند', true);
    try {
      const res = await api('/api/setup', { method: 'POST', body: { username: fd.get('username'), password: fd.get('password') } });
      state.token = res.access_token;
      localStorage.setItem('aral_token', state.token);
      await boot();
    } catch (err) { toast(err.message, true); }
  };
}
function renderLogin() {
  authCard(`<form id="login-form">
    <div class="field"><label>نام کاربری</label><input class="input" name="username" autocomplete="username" required /></div>
    <div class="field"><label>رمز عبور</label><input class="input" name="password" type="password" autocomplete="current-password" required /></div>
    <button class="btn primary" style="width:100%;justify-content:center">ورود</button></form>`,
    'ورود به پنل', 'پنل مدیریت پروکسی');
  $('#login-form').onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api('/api/auth/login', { method: 'POST', body: { username: fd.get('username'), password: fd.get('password') } });
      state.token = res.access_token;
      localStorage.setItem('aral_token', state.token);
      await boot();
    } catch (err) { toast(err.message, true); }
  };
}

/* ---------------- shell ---------------- */
const NAV = [
  ['overview', 'داشبورد', '◈', ['owner', 'admin', 'reseller']],
  ['users', 'کاربران', '◉', ['owner', 'admin', 'reseller']],
  ['groups', 'گروه‌ها', '▦', ['owner', 'admin', 'reseller']],
  ['inbounds', 'اینباندها', '⇄', ['owner', 'admin', 'reseller']],
  ['hosts', 'هاست‌ها', '⌂', ['owner', 'admin', 'reseller']],
  ['nodes', 'نودها', '⬡', ['owner', 'admin', 'reseller']],
  ['team', 'مدیران', '♟', ['owner', 'admin']],
  ['settings', 'تنظیمات', '⚙', ['owner', 'admin', 'reseller']],
];
function renderShell() {
  const admin = state.admin;
  const roleFa = { owner: 'مالک', admin: 'مدیر', reseller: 'نماینده' }[admin.role] || admin.role;
  const nav = NAV.filter((n) => n[3].includes(admin.role)).map(([key, label, icon]) => `
    <button class="nav-btn ${state.view === key ? 'active' : ''}" onclick="A.go('${key}')"><span>${icon}</span>${label}</button>`).join('');
  $('#app').innerHTML = `<div class="shell">
    <aside class="side">
      <div class="brand"><div class="logo">A</div><div><h1>ARAL</h1><small>${roleFa}</small></div></div>
      ${nav}
      <div class="side-foot">وارد شده: <b>${esc(admin.username)}</b>
        <button class="btn small" style="width:100%;justify-content:center" onclick="A.logout()">خروج</button></div>
    </aside>
    <main class="main"><div class="topbar"><h2 id="page-title"></h2>
      <div class="who"><span class="chip">${roleFa}</span></div></div>
      <div id="view"></div></main></div>`;
}
function setView(html) { $('#view').innerHTML = html; }
async function go(view) {
  state.view = view;
  const item = NAV.find((n) => n[0] === view);
  renderShell();
  $('#page-title').textContent = item ? item[1] : '';
  setView('<div class="empty">در حال بارگذاری…</div>');
  try { await VIEWS[view](); } catch (err) { setView(`<div class="card">${esc(err.message)}</div>`); }
}

/* ---------------- views ---------------- */
const VIEWS = {};

VIEWS.overview = async () => {
  const s = await api('/api/system/stats');
  const max = Math.max(1, ...s.top_users.map((u) => u.used_traffic || 0));
  const cards = [
    ['کل کاربران', s.users_total, ''],
    ['کاربران فعال', s.users_by_status.active || 0, ''],
    ['مصرف کل', formatBytes(s.used_traffic), ''],
    ['نودهای متصل', `${s.nodes_connected} / ${s.nodes_total}`, ''],
  ].map(([l, v]) => `<div class="card stat"><div class="label">${l}</div><div class="value">${esc(v)}</div></div>`).join('');
  const bars = s.top_users.length ? s.top_users.map((u) => `<div class="bar-row">
      <span>${esc(u.username)}</span><div class="bar"><i style="width:${Math.round((u.used_traffic || 0) / max * 100)}%"></i></div>
      <span class="muted" style="text-align:left">${formatBytes(u.used_traffic)}</span></div>`).join('')
    : '<div class="empty">هنوز مصرفی ثبت نشده است</div>';
  setView(`<div class="grid cols-4">${cards}</div>
    <div class="section-head"><h3>پرمصرف‌ترین کاربران</h3>
      <span class="muted">گروه‌ها: ${s.groups} · اینباندها: ${s.inbounds}</span></div>
    <div class="card">${bars}</div>`);
};

VIEWS.users = async () => {
  const [res, groups] = await Promise.all([api('/api/users'), api('/api/groups')]);
  state.data.groups = groups;
  state.data.users = res.items;
  renderUsersTable(res.items, res.total);
  const search = $('#user-search');
  if (search) search.oninput = () => {
    const q = search.value.trim().toLowerCase();
    renderUsersTable(res.items.filter((u) => u.username.toLowerCase().includes(q)), res.total, true);
  };
};
function renderUsersTable(items, total, keepFilter = false) {
  const admin = state.admin;
  const rows = items.map((u) => `<tr>
    <td><b>${esc(u.username)}</b>${u.online_at ? ' <span class="chip ok">آنلاین</span>' : ''}
      ${u.note ? `<div class="muted" style="font-size:11px">${esc(u.note)}</div>` : ''}</td>
    <td><span class="chip ${STATUS_CLASS[u.status] || ''}">${STATUS_FA[u.status] || u.status}</span></td>
    <td>${formatBytes(u.used_traffic)} <span class="muted">/ ${u.data_limit ? formatBytes(u.data_limit) : '∞'}</span></td>
    <td>${u.expire_at ? formatDate(u.expire_at) : '—'}</td>
    <td>${u.groups.map((g) => `<span class="chip">${esc(g.name)}</span>`).join(' ') || '—'}</td>
    <td><div class="row-actions">
      <button class="btn small" onclick="A.editUser(${u.id})">ویرایش</button>
      <button class="btn small" onclick="A.subLink(${u.id})">لینک ساب</button>
      <button class="btn small" onclick="A.resetTraffic(${u.id})">ریست مصرف</button>
      <button class="btn small danger" onclick="A.delUser(${u.id})">حذف</button>
    </div></td></tr>`).join('');
  const searchVal = keepFilter && $('#user-search') ? $('#user-search').value : '';
  setView(`<div class="section-head">
      <div style="display:flex;gap:8px;align-items:center">
        <input class="input" id="user-search" placeholder="جستجوی کاربر…" style="width:220px" value="${esc(searchVal)}" />
        <span class="muted">${total} کاربر</span></div>
      <button class="btn primary" onclick="A.newUser()">+ کاربر جدید</button></div>
    <div class="table-wrap">${items.length ? `<table><thead><tr>
      <th>کاربر</th><th>وضعیت</th><th>مصرف</th><th>انقضا</th><th>گروه‌ها</th><th>عملیات</th></tr></thead>
      <tbody>${rows}</tbody></table>` : '<div class="empty">کاربری وجود ندارد</div>'}</div>`);
  const search = $('#user-search');
  if (search) search.oninput = () => {
    const q = search.value.trim().toLowerCase();
    const filtered = (state.data.users || []).filter((u) => u.username.toLowerCase().includes(q));
    renderUsersTable(filtered, total, true);
    const el = $('#user-search'); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  };
}
function userForm(u, groups) {
  const gb = u && u.data_limit ? +(u.data_limit / 1073741824).toFixed(2) : '';
  const exp = u && u.expire_at ? new Date(u.expire_at).toISOString().slice(0, 16) : '';
  return `<div class="row-2">
      <div class="field"><label>نام کاربری</label><input class="input" name="username" value="${esc(u ? u.username : '')}" ${u ? 'disabled' : 'required'} /></div>
      <div class="field"><label>سقف مصرف (گیگابایت، خالی = نامحدود)</label><input class="input" name="data_limit_gb" type="number" step="0.01" min="0" value="${gb}" /></div>
    </div>
    <div class="row-2">
      <div class="field"><label>انقضا (خالی = بدون انقضا)</label><input class="input" name="expire_at" type="datetime-local" value="${exp}" /></div>
      <div class="field"><label>استراتژی ریست مصرف</label>${selectHtml('reset_strategy', Object.entries(RESET_FA).map(([v, l]) => [v, l]), u ? u.reset_strategy : 'no_reset')}</div>
    </div>
    <div class="row-2">
      <div class="field"><label>وضعیت</label>${selectHtml('status', [['active', 'فعال'], ['disabled', 'غیرفعال'], ['on_hold', 'در انتظار شروع']], u ? (u.stored_status === 'disabled' ? 'disabled' : 'active') : 'active')}</div>
      <div class="field"><label>حذف خودکار پس از انقضا/محدودیت (روز)</label><input class="input" name="auto_delete_in_days" type="number" min="0" value="${u && u.auto_delete_in_days != null ? u.auto_delete_in_days : ''}" /></div>
    </div>
    <div class="row-2">
      <div class="field"><label>مدت اعتبار در حالت on_hold (ثانیه)</label><input class="input" name="on_hold_expire_duration" type="number" min="0" value="${u && u.on_hold_expire_duration ? u.on_hold_expire_duration : ''}" /></div>
      <div class="field"><label>سقف دستگاه (HWID)</label><input class="input" name="hwid_limit" type="number" min="0" value="${u && u.hwid_limit ? u.hwid_limit : ''}" /></div>
    </div>
    <div class="field"><label>یادداشت</label><input class="input" name="note" value="${esc(u ? u.note || '' : '')}" /></div>
    <div class="field"><label>گروه‌ها</label>${checkList('group_ids', groups.map((g) => ({ value: g.id, label: g.name })), u ? u.group_ids : [])}</div>`;
}
function parseUserForm(fd) {
  const num = (v) => (v === null || v === '' ? null : Number(v));
  const gb = num(fd.get('data_limit_gb'));
  const expVal = fd.get('expire_at');
  return {
    data_limit: gb === null ? null : Math.round(gb * 1073741824),
    expire_at: expVal ? new Date(expVal).toISOString() : null,
    reset_strategy: fd.get('reset_strategy'),
    status: fd.get('status'),
    auto_delete_in_days: num(fd.get('auto_delete_in_days')),
    on_hold_expire_duration: num(fd.get('on_hold_expire_duration')),
    hwid_limit: num(fd.get('hwid_limit')),
    note: fd.get('note') || null,
    group_ids: fd.getAll('group_ids').map(Number),
  };
}

VIEWS.groups = async () => {
  const [groups, inbounds] = await Promise.all([api('/api/groups'), api('/api/inbounds')]);
  state.data.groups = groups; state.data.inbounds = inbounds;
  const rows = groups.map((g) => `<tr>
    <td><b>${esc(g.name)}</b></td><td class="muted">${esc(g.description || '—')}</td>
    <td>${g.inbounds.map((i) => `<span class="chip">${esc(i.tag)}</span>`).join(' ') || '—'}</td>
    <td><span class="chip ${g.is_disabled ? 'bad' : 'ok'}">${g.is_disabled ? 'غیرفعال' : 'فعال'}</span></td>
    <td><div class="row-actions"><button class="btn small" onclick="A.editGroup(${g.id})">ویرایش</button>
      <button class="btn small danger" onclick="A.delGroup(${g.id})">حذف</button></div></td></tr>`).join('');
  setView(`<div class="section-head"><span class="muted">${groups.length} گروه</span>
    <button class="btn primary" onclick="A.editGroup(null)">+ گروه جدید</button></div>
    <div class="table-wrap">${groups.length ? `<table><thead><tr><th>نام</th><th>توضیح</th><th>اینباندها</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="empty">گروهی وجود ندارد</div>'}</div>`);
};

VIEWS.inbounds = async () => {
  const [inbounds, nodes] = await Promise.all([api('/api/inbounds'), api('/api/nodes')]);
  state.data.inbounds = inbounds; state.data.nodes = nodes;
  const rows = inbounds.map((i) => `<tr>
    <td><b>${esc(i.tag)}</b>${i.remark ? `<div class="muted" style="font-size:11px">${esc(i.remark)}</div>` : ''}</td>
    <td>${esc(i.protocol)}</td><td>${i.port}</td><td>${esc(i.network)}</td>
    <td>${esc(i.security)}</td><td>${esc(i.node_name || 'نود اصلی')}</td><td>${i.host_count}</td>
    <td><span class="chip ${i.is_disabled ? 'bad' : 'ok'}">${i.is_disabled ? 'غیرفعال' : 'فعال'}</span></td>
    <td><div class="row-actions"><button class="btn small" onclick="A.editInbound(${i.id})">ویرایش</button>
      <button class="btn small danger" onclick="A.delInbound(${i.id})">حذف</button></div></td></tr>`).join('');
  setView(`<div class="section-head"><span class="muted">${inbounds.length} اینباند</span>
    <button class="btn primary" onclick="A.editInbound(null)">+ اینباند جدید</button></div>
    <div class="table-wrap">${inbounds.length ? `<table><thead><tr><th>تگ</th><th>پروتکل</th><th>پورت</th><th>شبکه</th><th>امنیت</th><th>نود</th><th>هاست</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="empty">اینباندی وجود ندارد</div>'}</div>`);
};

VIEWS.hosts = async () => {
  const [hosts, inbounds] = await Promise.all([api('/api/hosts'), api('/api/inbounds')]);
  state.data.hosts = hosts; state.data.inbounds = inbounds;
  const rows = hosts.map((h) => `<tr>
    <td><b>${esc(h.remark)}</b></td><td>${esc(h.inbound_tag || h.inbound_id)}</td>
    <td class="code" style="direction:ltr;text-align:right">${esc(h.address)}:${h.port || '—'}</td>
    <td>${esc(h.sni || '—')}</td><td>${esc(h.path || '—')}</td><td>${esc(h.security || '—')}</td>
    <td><span class="chip ${h.is_disabled ? 'bad' : 'ok'}">${h.is_disabled ? 'غیرفعال' : 'فعال'}</span></td>
    <td><div class="row-actions"><button class="btn small" onclick="A.editHost(${h.id})">ویرایش</button>
      <button class="btn small danger" onclick="A.delHost(${h.id})">حذف</button></div></td></tr>`).join('');
  setView(`<div class="section-head"><span class="muted">${hosts.length} هاست</span>
    <button class="btn primary" onclick="A.editHost(null)">+ هاست جدید</button></div>
    <div class="table-wrap">${hosts.length ? `<table><thead><tr><th>نام</th><th>اینباند</th><th>آدرس</th><th>SNI</th><th>مسیر</th><th>امنیت</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="empty">هاستی ثبت نشده است</div>'}</div>`);
};

VIEWS.nodes = async () => {
  const nodes = await api('/api/nodes');
  state.data.nodes = nodes;
  const rows = nodes.map((n) => `<tr>
    <td><b>${esc(n.name)}</b></td>
    <td class="code" style="direction:ltr;text-align:right">${esc(n.address)}${n.port ? ':' + n.port : ''}</td>
    <td><span class="chip ${STATUS_CLASS[n.status] || ''}">${STATUS_FA[n.status] || n.status}</span>
      ${n.message ? `<div class="muted" style="font-size:11px">${esc(n.message)}</div>` : ''}</td>
    <td>${formatDate(n.last_seen_at)}</td>
    <td>↑ ${formatBytes(n.usage_up)} · ↓ ${formatBytes(n.usage_down)}</td>
    <td><div class="row-actions">
      ${n.secret ? `<button class="btn small" onclick="A.nodeHelp(${n.id})">راه‌اندازی</button>` : ''}
      <button class="btn small" onclick="A.toggleNode(${n.id}, '${n.status === 'disabled' ? 'connecting' : 'disabled'}')">${n.status === 'disabled' ? 'فعال‌سازی' : 'غیرفعال'}</button>
      <button class="btn small danger" onclick="A.delNode(${n.id})">حذف</button></div></td></tr>`).join('');
  setView(`<div class="section-head"><span class="muted">${nodes.length} نود</span>
    <button class="btn primary" onclick="A.newNode()">+ نود جدید</button></div>
    <div class="table-wrap">${nodes.length ? `<table><thead><tr><th>نام</th><th>آدرس</th><th>وضعیت</th><th>آخرین گزارش</th><th>مصرف</th><th>عملیات</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="empty">نودی ثبت نشده است. اینباندهای بدون نود روی خود پنل اجرا می‌شوند.</div>'}</div>`);
};

VIEWS.team = async () => {
  const admins = await api('/api/admins');
  state.data.admins = admins;
  const isOwner = state.admin.role === 'owner';
  const rows = admins.map((a) => `<tr>
    <td><b>${esc(a.username)}</b></td>
    <td>${{ owner: 'مالک', admin: 'مدیر', reseller: 'نماینده' }[a.role] || a.role}</td>
    <td><span class="chip ${a.status === 'active' ? 'ok' : 'bad'}">${a.status === 'active' ? 'فعال' : 'غیرفعال'}</span></td>
    <td>${a.role === 'reseller' ? `${formatBytes(a.used_traffic)} / ${a.data_limit ? formatBytes(a.data_limit) : '∞'}` : '—'}</td>
    <td>${a.expires_at ? formatDate(a.expires_at) : '—'}</td>
    <td>${isOwner ? `<div class="row-actions"><button class="btn small" onclick="A.editAdmin(${a.id})">ویرایش</button>
      ${a.id !== state.admin.id ? `<button class="btn small danger" onclick="A.delAdmin(${a.id})">حذف</button>` : ''}</div>` : '—'}</td></tr>`).join('');
  setView(`<div class="section-head"><span class="muted">${admins.length} مدیر</span>
    ${isOwner ? '<button class="btn primary" onclick="A.editAdmin(null)">+ مدیر جدید</button>' : ''}</div>
    <div class="table-wrap"><table><thead><tr><th>نام کاربری</th><th>نقش</th><th>وضعیت</th><th>مصرف / سقف</th><th>انقضا</th><th>عملیات</th></tr></thead><tbody>${rows}</tbody></table></div>`);
};

VIEWS.settings = async () => {
  const [settings, keys] = await Promise.all([api('/api/settings'), api('/api/api-keys')]);
  const isOwner = state.admin.role === 'owner';
  state.data.settings = settings;
  const keyRows = keys.map((k) => `<tr><td>${esc(k.name)}</td><td class="code" style="direction:ltr;text-align:right">aral_${esc(k.prefix)}_…</td>
    <td>${esc((k.scopes || []).join(', '))}</td><td>${formatDate(k.last_used_at)}</td>
    <td><button class="btn small danger" onclick="A.delKey(${k.id})">حذف</button></td></tr>`).join('');
  setView(`<div class="grid cols-2">
    <div class="card"><h3 style="margin-top:0">تنظیمات عمومی</h3>
      <form id="settings-form">
        <div class="field"><label>آدرس سرور پیش‌فرض برای لینک‌ها</label><input class="input" name="server_address" value="${esc(settings.server_address)}" ${isOwner ? '' : 'disabled'} /></div>
        <div class="field"><label>عنوان پیش‌فرض اشتراک</label><input class="input" name="sub_title" value="${esc(settings.sub_title)}" ${isOwner ? '' : 'disabled'} /></div>
        <div class="field"><label>لینک پشتیبانی</label><input class="input" name="support_url" value="${esc(settings.support_url || '')}" ${isOwner ? '' : 'disabled'} /></div>
        <div class="field"><label>فاصله به‌روزرسانی اشتراک (ساعت)</label><input class="input" name="sub_update_interval_hours" type="number" min="1" value="${settings.sub_update_interval_hours}" ${isOwner ? '' : 'disabled'} /></div>
        ${isOwner ? '<button class="btn primary">ذخیره تنظیمات</button>' : '<span class="muted">فقط مالک پنل می‌تواند تغییر دهد</span>'}
      </form></div>
    <div class="card"><h3 style="margin-top:0">تغییر رمز عبور</h3>
      <form id="password-form">
        <div class="field"><label>رمز فعلی</label><input class="input" name="old_password" type="password" required /></div>
        <div class="field"><label>رمز جدید</label><input class="input" name="new_password" type="password" minlength="6" required /></div>
        <button class="btn">تغییر رمز</button></form></div></div>
    <div class="section-head"><h3>کلیدهای API</h3>
      <button class="btn" onclick="A.newKey()">+ کلید جدید</button></div>
    <div class="table-wrap">${keys.length ? `<table><thead><tr><th>نام</th><th>پیشوند</th><th>دسترسی</th><th>آخرین استفاده</th><th></th></tr></thead><tbody>${keyRows}</tbody></table>` : '<div class="empty">کلیدی ساخته نشده است</div>'}</div>`);
  const sf = $('#settings-form');
  if (sf && isOwner) sf.onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api('/api/settings', { method: 'PATCH', body: {
        server_address: fd.get('server_address'), sub_title: fd.get('sub_title'),
        support_url: fd.get('support_url'), sub_update_interval_hours: Number(fd.get('sub_update_interval_hours')),
      } });
      toast('تنظیمات ذخیره شد');
    } catch (err) { toast(err.message, true); }
  };
  const pf = $('#password-form');
  if (pf) pf.onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api('/api/auth/password', { method: 'POST', body: { old_password: fd.get('old_password'), new_password: fd.get('new_password') } });
      state.token = res.access_token; localStorage.setItem('aral_token', state.token);
      e.target.reset(); toast('رمز تغییر کرد');
    } catch (err) { toast(err.message, true); }
  };
};

/* ---------------- actions ---------------- */
const A = {};
window.A = A;

A.go = go;
A.logout = async () => { try { await api('/api/auth/logout', { method: 'POST' }); } catch {} clearSession(); renderLogin(); };

A.newUser = () => {
  openModal('کاربر جدید', userForm(null, state.data.groups || []), async (fd) => {
    const body = parseUserForm(fd);
    body.username = fd.get('username');
    await api('/api/users', { method: 'POST', body });
    toast('کاربر ساخته شد'); await VIEWS.users();
  });
};
A.editUser = (id) => {
  const u = (state.data.users || []).find((x) => x.id === id);
  if (!u) return;
  openModal('ویرایش کاربر ' + u.username, userForm(u, state.data.groups || []), async (fd) => {
    const body = parseUserForm(fd);
    delete body.username;
    await api(`/api/users/${id}`, { method: 'PATCH', body });
    toast('ذخیره شد'); await VIEWS.users();
  });
};
A.delUser = async (id) => {
  if (!confirm('این کاربر حذف شود؟')) return;
  try { await api(`/api/users/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.users(); }
  catch (err) { toast(err.message, true); }
};
A.resetTraffic = async (id) => {
  try { await api(`/api/users/${id}/reset-traffic`, { method: 'POST' }); toast('مصرف صفر شد'); await VIEWS.users(); }
  catch (err) { toast(err.message, true); }
};
A.subLink = (id) => {
  const u = (state.data.users || []).find((x) => x.id === id);
  if (!u) return;
  const base = window.location.origin;
  const path = u.subscription_path;
  openModal('لینک اشتراک ' + u.username, `
    <div class="field"><label>لینک اصلی (تشخیص خودکار فرمت)</label>
      <div class="code">${esc(base + path)}</div>
      <button type="button" class="btn small" onclick="A.copy('${esc(base + path)}')">کپی</button></div>
    <div class="field"><label>Clash / Mihomo</label>
      <div class="code">${esc(base + path + '/clash')}</div>
      <button type="button" class="btn small" onclick="A.copy('${esc(base + path + '/clash')}')">کپی</button></div>
    <div class="field"><label>Sing-box</label>
      <div class="code">${esc(base + path + '/sing-box')}</div>
      <button type="button" class="btn small" onclick="A.copy('${esc(base + path + '/sing-box')}')">کپی</button></div>
    <div class="field"><label>Xray JSON</label>
      <div class="code">${esc(base + path + '/xray')}</div>
      <button type="button" class="btn small" onclick="A.copy('${esc(base + path + '/xray')}')">کپی</button></div>
    ${u.status !== 'active' ? `<p class="muted">وضعیت کاربر «${STATUS_FA[u.status] || u.status}» است؛ اشتراک تا فعال شدن، خالی برمی‌گردد.</p>` : ''}`,
    async () => {});
  setTimeout(() => {
    const btn = document.querySelector('#modal-form button[type=submit]');
    if (btn) btn.textContent = 'بستن';
  }, 0);
};
A.copy = (text) => copyText(text);

A.editGroup = (id) => {
  const g = id == null ? null : (state.data.groups || []).find((x) => x.id === id);
  const inbounds = state.data.inbounds || [];
  openModal(g ? 'ویرایش گروه' : 'گروه جدید', `
    <div class="field"><label>نام</label><input class="input" name="name" value="${esc(g ? g.name : '')}" required /></div>
    <div class="field"><label>توضیح</label><input class="input" name="description" value="${esc(g ? g.description || '' : '')}" /></div>
    <div class="field"><label>اینباندهای این گروه</label>${checkList('inbound_ids', inbounds.map((i) => ({ value: i.id, label: i.tag })), g ? g.inbound_ids : [])}</div>
    <label class="check"><input type="checkbox" name="is_disabled" ${g && g.is_disabled ? 'checked' : ''}/> غیرفعال باشد</label>`, async (fd) => {
    const body = { name: fd.get('name'), description: fd.get('description') || null, is_disabled: !!fd.get('is_disabled'), inbound_ids: fd.getAll('inbound_ids').map(Number) };
    if (g) await api(`/api/groups/${g.id}`, { method: 'PATCH', body });
    else await api('/api/groups', { method: 'POST', body });
    toast('ذخیره شد'); await VIEWS.groups();
  });
};
A.delGroup = async (id) => {
  if (!confirm('این گروه حذف شود؟')) return;
  try { await api(`/api/groups/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.groups(); } catch (err) { toast(err.message, true); }
};

A.editInbound = (id) => {
  const i = id == null ? null : (state.data.inbounds || []).find((x) => x.id === id);
  const nodes = state.data.nodes || [];
  openModal(i ? 'ویرایش اینباند' : 'اینباند جدید', `
    <div class="row-2">
      <div class="field"><label>تگ</label><input class="input" name="tag" value="${esc(i ? i.tag : '')}" required /></div>
      <div class="field"><label>پروتکل</label>${selectHtml('protocol', PROTOCOLS, i ? i.protocol : 'vless')}</div></div>
    <div class="row-2">
      <div class="field"><label>پورت</label><input class="input" name="port" type="number" min="1" max="65535" value="${i ? i.port : ''}" required /></div>
      <div class="field"><label>شبکه</label>${selectHtml('network', NETWORKS, i ? i.network : 'tcp')}</div></div>
    <div class="row-2">
      <div class="field"><label>امنیت</label>${selectHtml('security', SECURITIES, i ? i.security : 'none')}</div>
      <div class="field"><label>نود</label>${selectHtml('node_id', nodes.map((n) => [n.id, n.name]), i ? i.node_id : '', true)}</div></div>
    <div class="field"><label>نام نمایشی</label><input class="input" name="remark" value="${esc(i ? i.remark || '' : '')}" /></div>
    <div class="field"><label>streamSettings (JSON) — مثلاً tlsSettings / realitySettings / wsSettings</label>
      <textarea class="input" name="stream_settings" rows="3" dir="ltr">${esc(JSON.stringify(i ? i.stream_settings : {}, null, 1))}</textarea></div>
    <div class="field"><label>settings (JSON) — برای shadowsocks: method</label>
      <textarea class="input" name="settings" rows="2" dir="ltr">${esc(JSON.stringify(i ? i.settings : {}, null, 1))}</textarea></div>
    <label class="check"><input type="checkbox" name="is_disabled" ${i && i.is_disabled ? 'checked' : ''}/> غیرفعال باشد</label>`, async (fd) => {
    let stream = {}, settings = {};
    try { stream = fd.get('stream_settings') ? JSON.parse(fd.get('stream_settings')) : {}; } catch { throw new Error('JSON مربوط به streamSettings نامعتبر است'); }
    try { settings = fd.get('settings') ? JSON.parse(fd.get('settings')) : {}; } catch { throw new Error('JSON مربوط به settings نامعتبر است'); }
    const nodeVal = fd.get('node_id');
    const body = {
      tag: fd.get('tag'), protocol: fd.get('protocol'), port: Number(fd.get('port')),
      network: fd.get('network'), security: fd.get('security'),
      node_id: nodeVal ? Number(nodeVal) : null, remark: fd.get('remark') || null,
      stream_settings: stream, settings, is_disabled: !!fd.get('is_disabled'),
    };
    if (i) await api(`/api/inbounds/${i.id}`, { method: 'PATCH', body });
    else await api('/api/inbounds', { method: 'POST', body });
    toast('ذخیره شد'); await VIEWS.inbounds();
  });
};
A.delInbound = async (id) => {
  if (!confirm('این اینباند حذف شود؟')) return;
  try { await api(`/api/inbounds/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.inbounds(); } catch (err) { toast(err.message, true); }
};

A.editHost = (id) => {
  const h = id == null ? null : (state.data.hosts || []).find((x) => x.id === id);
  const inbounds = state.data.inbounds || [];
  openModal(h ? 'ویرایش هاست' : 'هاست جدید', `
    ${h ? '' : `<div class="field"><label>اینباند</label>${selectHtml('inbound_id', inbounds.map((i) => [i.id, i.tag]), '')}</div>`}
    <div class="row-2">
      <div class="field"><label>نام نمایشی (remark)</label><input class="input" name="remark" value="${esc(h ? h.remark : '')}" required /></div>
      <div class="field"><label>آدرس (IP یا دامنه)</label><input class="input" name="address" value="${esc(h ? h.address : '')}" dir="ltr" required /></div></div>
    <div class="row-2">
      <div class="field"><label>پورت (خالی = پورت اینباند)</label><input class="input" name="port" type="number" min="1" max="65535" value="${h && h.port ? h.port : ''}" /></div>
      <div class="field"><label>SNI</label><input class="input" name="sni" value="${esc(h ? h.sni || '' : '')}" dir="ltr" /></div></div>
    <div class="row-2">
      <div class="field"><label>Host Header</label><input class="input" name="host_header" value="${esc(h ? h.host_header || '' : '')}" dir="ltr" /></div>
      <div class="field"><label>مسیر (path / serviceName)</label><input class="input" name="path" value="${esc(h ? h.path || '' : '')}" dir="ltr" /></div></div>
    <div class="row-2">
      <div class="field"><label>امنیت (خالی = امنیت اینباند)</label>${selectHtml('security', SECURITIES, h ? h.security || '' : '', true)}</div>
      <div class="field"><label>Fingerprint</label><input class="input" name="fingerprint" value="${esc(h ? h.fingerprint || '' : '')}" dir="ltr" placeholder="chrome" /></div></div>
    <div class="field"><label>ALPN</label><input class="input" name="alpn" value="${esc(h ? h.alpn || '' : '')}" dir="ltr" placeholder="h2,http/1.1" /></div>
    <label class="check"><input type="checkbox" name="is_disabled" ${h && h.is_disabled ? 'checked' : ''}/> غیرفعال باشد</label>`, async (fd) => {
    const body = {
      remark: fd.get('remark'), address: fd.get('address'),
      port: fd.get('port') ? Number(fd.get('port')) : null,
      sni: fd.get('sni') || null, host_header: fd.get('host_header') || null,
      path: fd.get('path') || null, security: fd.get('security') || null,
      alpn: fd.get('alpn') || null, fingerprint: fd.get('fingerprint') || null,
      is_disabled: !!fd.get('is_disabled'),
    };
    if (h) await api(`/api/hosts/${h.id}`, { method: 'PATCH', body });
    else await api('/api/hosts', { method: 'POST', body: { ...body, inbound_id: Number(fd.get('inbound_id')) } });
    toast('ذخیره شد'); await VIEWS.hosts();
  });
};
A.delHost = async (id) => {
  if (!confirm('این هاست حذف شود؟')) return;
  try { await api(`/api/hosts/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.hosts(); } catch (err) { toast(err.message, true); }
};

A.newNode = () => {
  openModal('نود جدید', `
    <div class="field"><label>نام نود</label><input class="input" name="name" required /></div>
    <div class="row-2">
      <div class="field"><label>آدرس عمومی</label><input class="input" name="address" dir="ltr" required /></div>
      <div class="field"><label>پورت (اختیاری)</label><input class="input" name="port" type="number" min="1" max="65535" /></div></div>`,
    async (fd) => {
      const res = await api('/api/nodes', { method: 'POST', body: { name: fd.get('name'), address: fd.get('address'), port: fd.get('port') ? Number(fd.get('port')) : null } });
      await VIEWS.nodes();
      A.nodeHelp(res.id);
    });
};
A.nodeHelp = (id) => {
  const n = (state.data.nodes || []).find((x) => x.id === id);
  if (!n || !n.secret) return;
  const base = window.location.origin;
  const cmd = `ARAL_PANEL_URL=${base} \\\nARAL_NODE_NAME=${n.name} \\\nARAL_NODE_ID=${n.id} \\\nARAL_NODE_SECRET=${n.secret} \\\npython -m aral.agent`;
  openModal('راه‌اندازی نود ' + n.name, `
    <p class="muted">این مقادیر را روی سرور نود به عنوان متغیر محیطی تنظیم کنید. عامل نود (agent) کانفیگ را از پنل می‌گیرد و مصرف را گزارش می‌دهد.</p>
    <div class="field"><label>secret (فقط یک بار بهتر است کپی شود)</label><div class="code">${esc(n.secret)}</div></div>
    <div class="field"><label>دستور اجرا</label><div class="code">${esc(cmd)}</div>
      <button type="button" class="btn small" onclick="A.copy(${JSON.stringify(cmd)})">کپی</button></div>`,
    async () => {});
  setTimeout(() => { const btn = document.querySelector('#modal-form button[type=submit]'); if (btn) btn.textContent = 'بستن'; }, 0);
};
A.toggleNode = async (id, status) => {
  try { await api(`/api/nodes/${id}`, { method: 'PATCH', body: { status } }); toast('ذخیره شد'); await VIEWS.nodes(); } catch (err) { toast(err.message, true); }
};
A.delNode = async (id) => {
  if (!confirm('این نود حذف شود؟')) return;
  try { await api(`/api/nodes/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.nodes(); } catch (err) { toast(err.message, true); }
};

function adminForm(a) {
  return `
    <div class="row-2">
      <div class="field"><label>نام کاربری</label><input class="input" name="username" value="${esc(a ? a.username : '')}" ${a ? 'disabled' : 'required'} /></div>
      <div class="field"><label>${a ? 'رمز جدید (خالی = بدون تغییر)' : 'رمز عبور'}</label><input class="input" name="password" type="password" ${a ? '' : 'minlength="6" required'} /></div></div>
    <div class="row-2">
      <div class="field"><label>نقش</label>${selectHtml('role', [['owner', 'مالک'], ['admin', 'مدیر'], ['reseller', 'نماینده']], a ? a.role : 'admin')}</div>
      <div class="field"><label>وضعیت</label>${selectHtml('status', [['active', 'فعال'], ['disabled', 'غیرفعال']], a ? a.status : 'active')}</div></div>
    <div class="row-2">
      <div class="field"><label>سقف مصرف نماینده (گیگابایت)</label><input class="input" name="data_limit_gb" type="number" step="0.01" min="0" value="${a && a.data_limit ? +(a.data_limit / 1073741824).toFixed(2) : ''}" /></div>
      <div class="field"><label>انقضا (اختیاری)</label><input class="input" name="expires_at" type="datetime-local" value="${a && a.expires_at ? new Date(a.expires_at).toISOString().slice(0, 16) : ''}" /></div></div>
    <div class="field"><label>عنوان اشتراک سفارشی</label><input class="input" name="sub_title" value="${esc(a ? a.sub_title || '' : '')}" /></div>
    <div class="field"><label>دامنه اشتراک سفارشی</label><input class="input" name="sub_domain" value="${esc(a ? a.sub_domain || '' : '')}" dir="ltr" /></div>
    <div class="field"><label>لینک پشتیبانی</label><input class="input" name="support_url" value="${esc(a ? a.support_url || '' : '')}" dir="ltr" /></div>`;
}
A.editAdmin = (id) => {
  const a = id == null ? null : (state.data.admins || []).find((x) => x.id === id);
  openModal(a ? 'ویرایش مدیر' : 'مدیر جدید', adminForm(a), async (fd) => {
    const gb = fd.get('data_limit_gb') === '' ? null : Number(fd.get('data_limit_gb'));
    const exp = fd.get('expires_at');
    const body = {
      role: fd.get('role'), status: fd.get('status'),
      data_limit: gb === null ? null : Math.round(gb * 1073741824),
      expires_at: exp ? new Date(exp).toISOString() : null,
      sub_title: fd.get('sub_title') || null, sub_domain: fd.get('sub_domain') || null, support_url: fd.get('support_url') || null,
    };
    if (fd.get('password')) body.password = fd.get('password');
    if (a) await api(`/api/admins/${a.id}`, { method: 'PATCH', body });
    else { body.username = fd.get('username'); await api('/api/admins', { method: 'POST', body }); }
    toast('ذخیره شد'); await VIEWS.team();
  });
};
A.delAdmin = async (id) => {
  if (!confirm('این مدیر حذف شود؟')) return;
  try { await api(`/api/admins/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.team(); } catch (err) { toast(err.message, true); }
};

A.newKey = () => {
  openModal('کلید API جدید', `
    <div class="field"><label>نام</label><input class="input" name="name" value="key" required /></div>
    <div class="field"><label>دسترسی‌ها</label>
      <label class="check"><input type="checkbox" name="scope" value="*" checked /> کامل (*)</label>
      <label class="check"><input type="checkbox" name="scope" value="read" /> فقط خواندن</label>
      <label class="check"><input type="checkbox" name="scope" value="write" /> نوشتن</label></div>`,
    async (fd) => {
      const scopes = fd.getAll('scope');
      const res = await api('/api/api-keys', { method: 'POST', body: { name: fd.get('name'), scopes: scopes.length ? scopes : ['*'] } });
      await VIEWS.settings();
      openModal('کلید ساخته شد', `<p class="muted">این کلید فقط همین یک بار نمایش داده می‌شود.</p>
        <div class="code">${esc(res.api_key)}</div>
        <button type="button" class="btn small" onclick="A.copy(${JSON.stringify(res.api_key)})">کپی</button>`, async () => {});
      setTimeout(() => { const btn = document.querySelector('#modal-form button[type=submit]'); if (btn) btn.textContent = 'بستن'; }, 0);
    });
};
A.delKey = async (id) => {
  if (!confirm('این کلید حذف شود؟')) return;
  try { await api(`/api/api-keys/${id}`, { method: 'DELETE' }); toast('حذف شد'); await VIEWS.settings(); } catch (err) { toast(err.message, true); }
};

/* ---------------- boot ---------------- */
async function boot() {
  try {
    if (!state.token) return renderLogin();
    state.admin = await api('/api/auth/me');
    await go('overview');
  } catch (err) {
    if (state.token) toast(err.message, true);
  }
}
(async function start() {
  try {
    const st = await api('/api/setup/status');
    if (!st.initialized) return renderSetup();
    await boot();
  } catch (err) {
    $('#app').innerHTML = `<div class="auth-wrap"><div class="auth-card"><h3>خطا در اتصال به سرور</h3><p class="muted">${esc(err.message)}</p></div></div>`;
  }
})();
