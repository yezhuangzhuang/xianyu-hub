"""注入页面的 JS 探测脚本（选择器为启发式，真实页面结构确认后可在本文件集中调整）。"""

# 提取左侧会话列表：返回 [{conv_id, peer_name, peer_avatar, item_title, last_preview, last_time, last_ts, unread}]
SCRAPE_CONVS_JS = r"""
() => {
  const timeRe = /^(\d{1,2}:\d{2}|昨天|前天|刚刚|\d+\s*分钟前|\d+\s*小时前|\d+\s*天前|\d{1,2}[-/]\d{1,2}|\d{4}[-/]\d{1,2}[-/]\d{1,2}|星期[一二三四五六日天])$/;
  const numRe = /^([1-9]\d{0,2}\+?)$/;
  const txt = (el) => (el.innerText || '').replace(/\u00a0/g, ' ').trim();
  const hash = (s) => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0).toString(36); };

  const rowsFrom = (sels) => {
    for (const sel of sels) {
      let els = [];
      try { els = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
      // 只保留“行级”节点：文本不太长，且有至少 2 行文本
      els = els.filter(el => {
        const t = txt(el); const r = el.getBoundingClientRect();
        return t.length >= 2 && t.length <= 300 && r.width >= 100 && r.width <= 520 && r.height >= 30 && r.height <= 160;
      });
      // 去掉包含其它候选行的父节点
      els = els.filter(el => !els.some(o => o !== el && el.contains(o)));
      if (els.length) return els;
    }
    return [];
  };

  let rows = rowsFrom([
    '[class*="session-item"]', '[class*="sessionItem"]', '[class*="conv-item"]', '[class*="conversation-item"]',
    '[class*="chat-item"]', '[class*="contact-item"]', '[class*="message-item"]',
    '[class*="session-list"] > *', '[class*="conversation-list"] > *', '[class*="conv-list"] > *',
    '[class*="sidebar"] li', '[class*="sidebar"] [class*="item"]'
  ]);

  // 兜底：在左侧区域按“行”找候选（有文本、有头像/图片或时间样式的元素）
  if (!rows.length) {
    const all = Array.from(document.querySelectorAll('div, li, a')).filter(el => {
      const r = el.getBoundingClientRect();
      if (r.left < 0 || r.left > 480 || r.width < 120 || r.width > 480 || r.height < 40 || r.height > 130) return false;
      const t = txt(el);
      if (t.length < 2 || t.length > 300) return false;
      const lines = t.split('\n').map(s => s.trim()).filter(Boolean);
      return lines.length >= 2 && (lines.some(l => timeRe.test(l)) || el.querySelector('img'));
    });
    rows = all.filter(el => !all.some(o => o !== el && el.contains(o)));
  }

  const out = [];
  for (const el of rows) {
    const lines = txt(el).split('\n').map(s => s.trim()).filter(Boolean);
    if (!lines.length) continue;

    // 时间
    let last_time = ''; let timeIdx = -1;
    for (let i = lines.length - 1; i >= 0; i--) {
      if (timeRe.test(lines[i])) { last_time = lines[i]; timeIdx = i; break; }
    }
    // 未读数
    let unread = 0;
    const badge = el.querySelector('[class*="unread"], [class*="badge"], [class*="count"], [class*="dot"]');
    if (badge) { const m = (txt(badge)).match(/\d+/); if (m) unread = parseInt(m[0], 10); }
    if (!unread) {
      for (let i = lines.length - 1; i >= 0; i--) {
        if (i !== timeIdx && numRe.test(lines[i]) && i >= lines.length - 2) { unread = parseInt(lines[i], 10); break; }
      }
    }
    // 头像
    const img = el.querySelector('img');
    const peer_avatar = img ? (img.getAttribute('src') || '') : '';
    // 名字 = 第一行非时间/非数字行；预览 = 其余较长的行
    const rest = lines.filter((l, i) => i !== timeIdx && l !== String(unread) && l !== peer_avatar);
    const peer_name = rest[0] || '';
    const last_preview = rest.slice(1).join(' ') || '';
    if (!peer_name) continue;

    // conv_id：优先从属性取
    let conv_id = '';
    const holders = [el, el.closest('[data-id]'), el.closest('[data-conv-id]'), el.closest('[data-session-id]'), el.closest('[data-user-id]')].filter(Boolean);
    for (const h of holders) {
      for (const a of ['data-conv-id', 'data-session-id', 'data-user-id', 'data-id']) {
        const v = h.getAttribute && h.getAttribute(a);
        if (v) { conv_id = v; break; }
      }
      if (conv_id) break;
    }
    if (!conv_id) { const a = el.querySelector('a[href]'); if (a) conv_id = a.getAttribute('href'); }
    if (!conv_id) conv_id = 'h_' + hash(peer_name + '|' + last_preview.slice(0, 40));

    out.push({ conv_id, peer_name, peer_avatar, item_title: '', last_preview, last_time,
               last_ts: null, unread });
  }
  // 去重
  const seen = new Set(); const uniq = [];
  for (const c of out) { if (seen.has(c.conv_id)) continue; seen.add(c.conv_id); uniq.push(c); }
  return uniq;
}
"""

# 点击某个会话行：按 conv_id 对应的元素文本匹配
CLICK_CONV_JS = r"""
(args) => {
  const { peer_name, conv_id } = args;
  const txt = (el) => (el.innerText || '').replace(/\u00a0/g, ' ').trim();
  const cand = Array.from(document.querySelectorAll('div, li, a')).filter(el => {
    const r = el.getBoundingClientRect();
    if (r.left < 0 || r.left > 480 || r.width < 100 || r.width > 520 || r.height < 30 || r.height > 160) return false;
    const t = txt(el);
    return t.length >= 2 && t.length <= 300 && t.split('\n').map(s => s.trim()).filter(Boolean).length >= 2;
  });
  const leaves = cand.filter(el => !cand.some(o => o !== el && el.contains(o)));
  // 属性匹配 conv_id 优先
  if (conv_id && !conv_id.startsWith('h_')) {
    for (const el of leaves) {
      const h = el.closest('[data-id]') || el;
      const v = (el.getAttribute('data-id') || el.getAttribute('data-conv-id') || el.getAttribute('data-session-id') || h.getAttribute('data-id') || '');
      if (v && String(v) === String(conv_id)) { el.click(); return true; }
    }
  }
  for (const el of leaves) {
    if (peer_name && txt(el).split('\n')[0].trim() === peer_name) { el.click(); return true; }
  }
  for (const el of leaves) {
    if (peer_name && txt(el).includes(peer_name)) { el.click(); return true; }
  }
  return false;
}
"""

# 提取当前打开的会话的聊天气泡（按 DOM 顺序，旧→新）
SCRAPE_MSGS_JS = r"""
() => {
  const txt = (el) => (el.innerText || '').replace(/\u00a0/g, ' ').trim();
  const hash = (s) => { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0).toString(36); };

  // 右侧聊天面板范围
  const panels = Array.from(document.querySelectorAll('[class*="chat-main"], [class*="message-list"], [class*="msg-list"], [class*="chat-content"], [class*="web-chat"]'));
  let panel = panels.sort((a, b) => b.getBoundingClientRect().width * b.getBoundingClientRect().height - a.getBoundingClientRect().width * a.getBoundingClientRect().height)[0];
  if (!panel) panel = document.body;

  // 候选气泡：class 含 message/msg/bubble/text 的叶子块
  let bubbles = Array.from(panel.querySelectorAll('[class*="message-item"], [class*="msg-item"], [class*="bubble"], [class*="message-text"], [class*="msg-text"], [class*="text-content"]'));
  bubbles = bubbles.filter(el => {
    const t = txt(el);
    if (!t || t.length > 2000) return false;
    return !bubbles.some(o => o !== el && el.contains(o));
  });

  // 兜底：右侧面板里所有“有文本、无文本子元素”的叶子块
  if (!bubbles.length) {
    const leaves = Array.from(panel.querySelectorAll('div, p, span')).filter(el => {
      const t = txt(el);
      if (!t || t.length > 2000) return false;
      if (el.closest('input, textarea')) return false;
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8) return false;
      return !Array.from(el.children).some(ch => txt(ch).length > 0);
    });
    bubbles = leaves;
  }

  const pr = panel.getBoundingClientRect();
  const mid = pr.left + pr.width / 2;
  const out = [];
  bubbles.forEach((el, i) => {
    const content = txt(el);
    if (!content) return;
    const r = el.getBoundingClientRect();
    const cx = r.left + r.width / 2;
    const cls = (el.className && el.className.toString) ? el.className.toString() : '';
    let direction = 'peer';
    if (/self|mine|my-|right|is-me|from-me|owner/i.test(cls)) direction = 'me';
    else if (cx > mid) direction = 'me';
    out.push({ msg_key: 'm_' + hash(direction + '|' + content + '|' + i), direction, content, ts: null });
  });
  return out;
}
"""

# 在输入框输入并发送
SEND_MSG_JS = r"""
(args) => {
  const { text } = args;
  const cands = Array.from(document.querySelectorAll('textarea, [contenteditable="true"], input[type="text"]'))
    .filter(el => {
      const r = el.getBoundingClientRect();
      return r.width > 60 && r.height > 16 && r.bottom > window.innerHeight * 0.55 && r.left > window.innerWidth * 0.25;
    });
  if (!cands.length) return { ok: false, err: '未找到输入框' };
  const box = cands[cands.length - 1];
  box.focus();
  if (box.tagName === 'TEXTAREA' || box.tagName === 'INPUT') {
    const proto = box.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(box, text);
    box.dispatchEvent(new Event('input', { bubbles: true }));
  } else {
    document.execCommand('insertText', false, text);
  }
  return { ok: true };
}
"""

FIND_SEND_BTN_JS = r"""
() => {
  const btns = Array.from(document.querySelectorAll('button, [class*="send"], [role="button"]')).filter(el => {
    const r = el.getBoundingClientRect();
    const t = (el.innerText || '').trim();
    const cls = (el.className && el.className.toString) ? el.className.toString() : '';
    return r.width > 20 && r.height > 16 && (t.includes('发送') || /send/i.test(cls));
  });
  if (!btns.length) return false;
  const b = btns[btns.length - 1];
  b.click();
  return true;
}
"""
