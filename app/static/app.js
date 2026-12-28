/* 闲鱼多账号工作台 —— 前端逻辑（无框架） */
const $ = (id) => document.getElementById(id);
const state = {
  accounts: [],
  convs: [],
  status: { max_accounts: 10, account_count: 0, online: 0, unread_total: 0, poll_interval: 30 },
  filterAccount: null,     // null = 全部账号
  filterUnread: false,
  search: '',
  active: null,            // {account_id, conv_id}
  messages: [],
  loadingMsgs: false,
  sending: false,
  qrAid: null,
  qrTimer: null,
};

const PALETTE = ['#ff9f43', '#5b8def', '#22a06b', '#e5484d', '#9b6bdf', '#2aa8b8', '#d98e2b', '#c2558f', '#6c7a89', '#3a9d5d'];
const colorOf = (aid) => PALETTE[(Number(aid) - 1 + PALETTE.length) % PALETTE.length];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const initial = (s) => (s || '?').trim().slice(0, 1).toUpperCase();

async function api(path, opts = {}) {
  const o = { headers: { 'Content-Type': 'application/json' }, ...opts };
  if (o.body && typeof o.body !== 'string') o.body = JSON.stringify(o.body);
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok && data && data.error) throw new Error(data.error);
  if (!r.ok) throw new Error('请求失败 ' + r.status);
  return data;
}

function toast(msg, isErr) {
  const el = document.createElement('div');
  el.className = 'toast' + (isErr ? ' err' : '');
  el.textContent = msg;
  $('toastWrap').appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

const STATUS_TEXT = { new: '未登录', logging_in: '等待扫码…', online: '在线', offline: '已离线', error: '异常' };

/* ── 数据加载 ── */
async function refreshAll() {
  try {
    const [status, accounts, convs] = await Promise.all([
      api('/api/status'), api('/api/accounts'), api('/api/conversations'),
    ]);
    state.status = status;
    state.accounts = accounts;
    state.convs = convs;
    renderTop();
    renderAccounts();
    renderConversations();
  } catch (e) {
    console.warn('refresh failed', e);
  }
}

function renderTop() {
  const s = state.status;
  $('statOnline').textContent = `在线 ${s.online}/${s.max_accounts}`;
  $('statUnread').textContent = `未读 ${s.unread_total}`;
  const sel = $('pollSelect');
  if (document.activeElement !== sel) sel.value = String(s.poll_interval);
  $('accountHint').textContent = `已添加 ${s.account_count}/${s.max_accounts} 个账号 · 每个账号独立浏览器登录`;
}

function acctById(id) { return state.accounts.find((a) => a.id === id); }

function renderAccounts() {
  const box = $('accountList');
  const allUnread = state.accounts.reduce((n, a) => n + (a.unread_total || 0), 0);
  let html = `
    <div class="acct-row ${state.filterAccount === null ? 'active' : ''}" data-all="1">
      <div class="acct-avatar" style="background:#6c7a89">全</div>
      <div class="acct-main">
        <div class="acct-name acct-all">全部账号</div>
        <div class="acct-status">${state.accounts.length} 个账号</div>
      </div>
      ${allUnread ? `<div class="acct-right"><span class="acct-unread">${allUnread > 99 ? '99+' : allUnread}</span></div>` : ''}
    </div>`;

  for (const a of state.accounts) {
    const st = a.status || 'new';
    const showLogin = st !== 'online';
    const loginLabel = st === 'logging_in' ? '扫码中' : '登录';
    const unread = a.unread_total || 0;
    html += `
    <div class="acct-row ${state.filterAccount === a.id ? 'active' : ''}" data-aid="${a.id}">
      <div class="acct-avatar" style="background:${colorOf(a.id)}">${esc(initial(a.name))}</div>
      <div class="acct-main">
        <div class="acct-name" title="${esc(a.name)}">${esc(a.name)}</div>
        <div class="acct-status" title="${esc(a.last_error || '')}"><span class="dot ${esc(st)}"></span>${STATUS_TEXT[st] || st}</div>
      </div>
      <div class="acct-right">
        ${unread ? `<span class="acct-unread">${unread > 99 ? '99+' : unread}</span>` : ''}
        ${showLogin ? `<button class="acct-login-btn" data-login="${a.id}">${loginLabel}</button>` : ''}
        <button class="acct-del" data-del="${a.id}" title="删除账号">×</button>
      </div>
    </div>`;
  }
  if (!state.accounts.length) {
    html += `<div class="empty-line">还没有账号<br>点右上角「＋ 添加」开始</div>`;
  }
  box.innerHTML = html;

  box.querySelectorAll('[data-all]').forEach((el) => el.onclick = () => { state.filterAccount = null; renderAccounts(); renderConversations(); });
  box.querySelectorAll('[data-aid]').forEach((el) => el.onclick = (ev) => {
    if (ev.target.closest('[data-login]') || ev.target.closest('[data-del]')) return;
    state.filterAccount = Number(el.dataset.aid);
    renderAccounts(); renderConversations();
  });
  box.querySelectorAll('[data-login]').forEach((el) => el.onclick = (ev) => {
    ev.stopPropagation();
    doLogin(Number(el.dataset.login));
  });
  box.querySelectorAll('[data-del]').forEach((el) => el.onclick = async (ev) => {
    ev.stopPropagation();
    const aid = Number(el.dataset.del);
    const acc = acctById(aid);
    if (!confirm(`删除账号「${acc ? acc.name : aid}」？\n会同时清除它的登录记录和本地消息缓存。`)) return;
    try {
      await api('/api/accounts/' + aid, { method: 'DELETE' });
      if (state.filterAccount === aid) state.filterAccount = null;
      if (state.active && state.active.account_id === aid) closeChat();
      toast('已删除账号');
      refreshAll();
    } catch (e) { toast(e.message, true); }
  });
}

async function doLogin(aid) {
  openQrModal(aid);
  try {
    const r = await api(`/api/accounts/${aid}/qr_start`, { method: 'POST' });
    applyQrState(r);
  } catch (e) { setQrStatus('启动失败：' + e.message, true); return; }
  clearInterval(state.qrTimer);
  state.qrTimer = setInterval(() => pollQr(aid), 1500);
  refreshAll();
}

/* ── 扫码登录弹窗 ── */
function openQrModal(aid) {
  state.qrAid = aid;
  $('qrMask').classList.remove('hidden');
  $('qrImg').style.display = 'none';
  $('qrImg').src = '';
  $('qrPlaceholder').style.display = 'flex';
  $('qrPlaceholder').textContent = '正在生成二维码…';
  $('qrStatus').textContent = '请用闲鱼 App 扫一扫';
  $('qrRetry').classList.add('hidden');
}
function closeQrModal() {
  clearInterval(state.qrTimer); state.qrTimer = null; state.qrAid = null;
  $('qrMask').classList.add('hidden');
}
function setQrStatus(text, isErr) {
  $('qrStatus').textContent = text;
  $('qrStatus').style.color = isErr ? 'var(--red)' : '#4a4f57';
}
function applyQrState(r) {
  if (r.qr_png) { $('qrImg').src = r.qr_png; $('qrImg').style.display = 'block'; $('qrPlaceholder').style.display = 'none'; }
  if (r.status_text) setQrStatus(r.status_text, r.state === 'error' || r.state === 'expired');
  const done = r.state === 'success';
  const ended = done || r.state === 'expired' || r.state === 'error' || r.state === 'cancelled';
  $('qrRetry').classList.toggle('hidden', !(r.state === 'expired' || r.state === 'error'));
  if (done) {
    toast('登录成功');
    closeQrModal();
    refreshAll();
  }
}
async function pollQr(aid) {
  if (state.qrAid !== aid) return;
  try {
    const r = await api(`/api/accounts/${aid}/qr_status`);
    applyQrState(r);
    if (!['starting', 'waiting', 'scanned', 'confirming'].includes(r.state)) {
      clearInterval(state.qrTimer); state.qrTimer = null;
    }
  } catch (e) { /* 忽略单次网络抖动 */ }
}

/* ── 会话列表 ── */
function filteredConvs() {
  let list = state.convs;
  if (state.filterAccount !== null) list = list.filter((c) => c.account_id === state.filterAccount);
  if (state.filterUnread) list = list.filter((c) => (c.unread || 0) > 0);
  const q = state.search.trim().toLowerCase();
  if (q) list = list.filter((c) => ((c.peer_name || '') + ' ' + (c.last_preview || '') + ' ' + (c.item_title || '')).toLowerCase().includes(q));
  return list;
}

function renderConversations() {
  const list = filteredConvs();
  const box = $('convList');
  if (state.filterAccount === null) $('convTitle').textContent = '全部会话';
  else { const a = acctById(state.filterAccount); $('convTitle').textContent = (a ? a.name : '账号') + ' · 会话'; }

  if (!list.length) {
    box.innerHTML = `<div class="empty-line">${state.convs.length ? '没有符合条件的会话' : '暂无会话<br>账号登录后会自动同步消息'}</div>`;
    return;
  }
  let html = '';
  for (const c of list) {
    const active = state.active && state.active.account_id === c.account_id && state.active.conv_id === c.conv_id;
    const av = c.peer_avatar
      ? `<img src="${esc(c.peer_avatar)}" referrerpolicy="no-referrer" onerror="this.remove()">`
      : esc(initial(c.peer_name));
    html += `
    <div class="conv-row ${active ? 'active' : ''}" data-aid="${c.account_id}" data-conv="${esc(c.conv_id)}">
      <div class="conv-avatar">${av}</div>
      <div class="conv-main">
        <div class="conv-top">
          <span class="conv-peer">${esc(c.peer_name || '未知用户')}</span>
          <span class="conv-time">${esc(c.last_time || '')}</span>
        </div>
        <div class="conv-preview">${esc(c.last_preview || '')}</div>
        <div class="conv-tags">
          <span class="acct-tag" style="background:${colorOf(c.account_id)}">${esc(c.account_name || '')}</span>
          ${c.item_title ? `<span class="item-tag" title="${esc(c.item_title)}">${esc(c.item_title)}</span>` : ''}
        </div>
      </div>
      ${c.unread ? `<span class="conv-unread">${c.unread > 99 ? '99+' : c.unread}</span>` : ''}
    </div>`;
  }
  box.innerHTML = html;
  box.querySelectorAll('.conv-row').forEach((el) => el.onclick = () => openConv(Number(el.dataset.aid), el.dataset.conv));
}

/* ── 聊天窗口 ── */
function closeChat() {
  state.active = null; state.messages = [];
  $('chatView').classList.add('hidden');
  $('chatEmpty').classList.remove('hidden');
  renderConversations();
}

async function openConv(aid, convId) {
  state.active = { account_id: aid, conv_id: convId };
  renderConversations();
  const conv = state.convs.find((c) => c.account_id === aid && c.conv_id === convId);
  showChatView(conv);
  state.loadingMsgs = true;
  renderMessages(null, '正在读取聊天记录…');
  try {
    const data = await api(`/api/messages?account_id=${aid}&conv_id=${encodeURIComponent(convId)}`);
    if (!state.active || state.active.account_id !== aid || state.active.conv_id !== convId) return;
    state.loadingMsgs = false;
    if (data.conversation) Object.assign(conv || {}, data.conversation);
    state.messages = data.messages || [];
    renderMessages(conv);
    if (!data.ok) toast(data.error || '读取失败', true);
    refreshAll();
  } catch (e) {
    state.loadingMsgs = false;
    renderMessages(conv, '读取失败：' + e.message);
    toast(e.message, true);
  }
}

function showChatView(conv) {
  $('chatEmpty').classList.add('hidden');
  $('chatView').classList.remove('hidden');
  $('chatPeer').textContent = (conv && conv.peer_name) || '—';
  const acc = acctById(state.active ? state.active.account_id : 0) || conv;
  const chip = $('chatAccount');
  if (state.active) {
    chip.textContent = acc && acc.name ? acc.name : ('#' + state.active.account_id);
    chip.style.background = colorOf(state.active.account_id);
    chip.classList.remove('hidden');
  } else chip.classList.add('hidden');
  $('chatItemTitle').textContent = (conv && conv.item_title) ? ('商品：' + conv.item_title) : '';
}

function renderMessages(conv, placeholder) {
  const box = $('chatMessages');
  if (placeholder) { box.innerHTML = `<div class="empty-line">${esc(placeholder)}</div>`; return; }
  const msgs = state.messages || [];
  if (!msgs.length) { box.innerHTML = `<div class="empty-line">还没有抓到消息内容<br>对方发来新消息后再点开看看</div>`; return; }
  box.innerHTML = msgs.map((m) => {
    const dir = m.direction === 'me' ? 'me' : (m.direction === 'system' ? 'system' : 'peer');
    return `<div class="msg-line ${dir}"><div class="msg-bubble">${esc(m.content)}</div></div>`;
  }).join('');
  box.scrollTop = box.scrollHeight;
}

async function sendReply() {
  if (!state.active || state.sending) return;
  const input = $('replyInput');
  const text = input.value.trim();
  if (!text) return;
  state.sending = true; $('btnSend').disabled = true; $('btnSend').textContent = '发送中…';
  try {
    const r = await api('/api/reply', { method: 'POST', body: { account_id: state.active.account_id, conv_id: state.active.conv_id, text } });
    if (r.ok) {
      input.value = '';
      state.messages = r.messages || state.messages;
      if (r.conversation) { const c = state.convs.find((x) => x.account_id === state.active.account_id && x.conv_id === state.active.conv_id); if (c) Object.assign(c, r.conversation); }
      renderMessages();
      renderConversations();
      toast('已发送');
    } else {
      toast(r.error || '发送失败', true);
    }
  } catch (e) { toast(e.message, true); }
  state.sending = false; $('btnSend').disabled = false; $('btnSend').textContent = '发送';
  refreshAll();
}

/* ── 新增账号 ── */
function openAddModal() { $('newAccountName').value = ''; $('modalMask').classList.remove('hidden'); setTimeout(() => $('newAccountName').focus(), 50); }
function closeAddModal() { $('modalMask').classList.add('hidden'); }

async function confirmAdd() {
  const name = $('newAccountName').value.trim();
  if (!name) { toast('先给账号起个名字', true); return; }
  $('modalConfirm').disabled = true;
  try {
    const r = await api('/api/accounts', { method: 'POST', body: { name } });
    closeAddModal();
    toast('账号已添加，正在打开登录窗口…');
    await refreshAll();
    await doLogin(r.id);
  } catch (e) { toast(e.message, true); }
  $('modalConfirm').disabled = false;
}

/* ── 事件绑定 ── */
$('btnAddAccount').onclick = openAddModal;
$('modalCancel').onclick = closeAddModal;
$('modalConfirm').onclick = confirmAdd;
$('modalMask').onclick = (ev) => { if (ev.target === $('modalMask')) closeAddModal(); };
$('newAccountName').addEventListener('keydown', (ev) => { if (ev.key === 'Enter') confirmAdd(); });

$('chipAll').onclick = () => { state.filterUnread = false; $('chipAll').classList.add('active'); $('chipUnread').classList.remove('active'); renderConversations(); };
$('chipUnread').onclick = () => { state.filterUnread = true; $('chipUnread').classList.add('active'); $('chipAll').classList.remove('active'); renderConversations(); };
$('convSearch').addEventListener('input', (ev) => { state.search = ev.target.value; renderConversations(); });

$('qrCancel').onclick = async () => {
  const aid = state.qrAid;
  closeQrModal();
  if (aid) { try { await api(`/api/accounts/${aid}/qr_cancel`, { method: 'POST' }); } catch (e) {} }
  refreshAll();
};
$('qrRetry').onclick = () => { if (state.qrAid) doLogin(state.qrAid); };

$('btnSend').onclick = sendReply;
$('replyInput').addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); sendReply(); }
});

$('btnSync').onclick = async () => { try { await api('/api/sync', { method: 'POST' }); toast('已触发刷新，稍等几秒'); } catch (e) { toast(e.message, true); } };
$('pollSelect').onchange = async (ev) => {
  try { await api('/api/settings', { method: 'POST', body: { poll_interval: Number(ev.target.value) } }); toast('轮询间隔已更新'); refreshAll(); }
  catch (e) { toast(e.message, true); }
};

document.querySelectorAll('.top-tab').forEach((tab) => tab.onclick = () => {
  document.querySelectorAll('.top-tab').forEach((t) => t.classList.toggle('active', t === tab));
  $('viewMessages').classList.toggle('hidden', tab.dataset.tab !== 'messages');
  $('viewItems').classList.toggle('hidden', tab.dataset.tab !== 'items');
});

/* ── 启动 ── */
refreshAll();
setInterval(refreshAll, 6000);
