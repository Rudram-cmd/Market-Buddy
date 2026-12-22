const $ = (id) => document.getElementById(id);

const STORE_KEY = 'market_buddy_chats_v2';
const THEME_KEY = 'market_buddy_theme_v2';

let chats = loadChats();
let activeChatId = null;
let selectedMarket = 'all';
let selectedPeriod = '6mo';
let latestEventId = 0;
let isSending = false;
let notificationPermission = (typeof Notification !== 'undefined') ? Notification.permission : 'unsupported';

const sidebar = $('sidebar');
const backdrop = $('sidebarBackdrop');
const messagesEl = $('messages');
const viewport = $('messagesViewport');
const welcomeHero = $('welcomeHero');
const chatForm = $('chatForm');
const chatInput = $('chatInput');
const sendButton = $('sendButton');
const analysisWindow = $('analysisWindow');
if (analysisWindow) {
  selectedPeriod = analysisWindow.value || '6mo';
  analysisWindow.addEventListener('change', () => { selectedPeriod = analysisWindow.value; });
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[ch]));
}

function formatTime(iso) {
  if (!iso) return 'now';
  try { return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
  catch { return ''; }
}

function uid() {
  return 'c_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
}

/* ---------- Lightweight Safe Markdown Renderer ---------- */
function renderMarkdown(raw) {
  const escaped = escapeHtml(raw || '');
  const lines = escaped.split('\n');
  let html = '';
  let inList = null;
  let inTable = false;

  const inline = (s) => s
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer" style="color:var(--accent)">$1</a>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>');

  const closeList = () => {
    if (inList) { html += `</${inList}>`; inList = null; }
  };
  const closeTable = () => {
    if (inTable) { html += '</tbody></table></div>'; inTable = false; }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) {
      closeList();
      closeTable();
      continue;
    }
    if (line.startsWith('|') && line.endsWith('|')) {
      closeList();
      const cells = line.slice(1, -1).split('|').map((c) => c.trim());
      if (cells.every((c) => /^:?-+:?$/.test(c))) continue;
      if (!inTable) {
        inTable = true;
        html += '<div class="table-scroll"><table><thead><tr>' +
          cells.map((c) => `<th>${inline(c)}</th>`).join('') +
          '</tr></thead><tbody>';
      } else {
        html += '<tr>' + cells.map((c) => `<td>${inline(c)}</td>`).join('') + '</tr>';
      }
      continue;
    }
    closeTable();

    const ulMatch = line.match(/^[-•]\s+(.+)/);
    const olMatch = line.match(/^\d+\.\s+(.+)/);
    if (ulMatch) {
      if (inList !== 'ul') { closeList(); html += '<ul>'; inList = 'ul'; }
      html += `<li>${inline(ulMatch[1])}</li>`;
      continue;
    }
    if (olMatch) {
      if (inList !== 'ol') { closeList(); html += '<ol>'; inList = 'ol'; }
      html += `<li>${inline(olMatch[1])}</li>`;
      continue;
    }
    closeList();
    html += `<p>${inline(line)}</p>`;
  }
  closeList();
  closeTable();
  return html;
}

/* ---------- Sparkline SVG Builder ---------- */
function buildSparkline(values, positive = true) {
  if (!Array.isArray(values) || values.length < 2) return '';
  const w = 196, h = 56, pad = 6;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const coords = values.map((v, i) => {
    const x = pad + (i / (values.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - min) / span) * (h - pad * 2);
    return [x, y];
  });
  const pts = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`);
  const [lx, ly] = coords[coords.length - 1];
  const stroke = positive ? 'var(--green)' : 'var(--red)';
  const fill = positive ? 'rgba(52, 211, 153, 0.16)' : 'rgba(251, 113, 133, 0.16)';
  const area = `${pad},${h - pad} ${pts.join(' ')} ${w - pad},${h - pad}`;
  const fmt = (n) => Number(n).toLocaleString('en-US', { maximumFractionDigits: n < 10 ? 4 : 2 });
  return `
    <div class="spark-box">
      <svg class="sparkline-wrap" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="30-session trend">
        <polygon points="${area}" fill="${fill}"/>
        <polyline points="${pts.join(' ')}" fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
        <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.2" fill="${stroke}"/>
      </svg>
      <div class="spark-range">L ${fmt(min)} · H ${fmt(max)}</div>
    </div>`;
}

/* ---------- Rich Data Cards ---------- */
function renderGoldBanner(goldInr) {
  if (!goldInr) return '';
  const chgCls = Number(goldInr.gold_change_pct) >= 0 ? 'pos' : 'neg';
  return `
    <div class="gold-banner">
      <div class="gold-banner-main">
        <b>Est. Gold 24K: ₹${Number(goldInr.gold_inr_10g_est).toLocaleString('en-IN', { maximumFractionDigits: 0 })} / 10g</b>
        <span>XAU $${Number(goldInr.gold_usd_oz).toLocaleString('en-US', { minimumFractionDigits: 2 })} / oz <em class="${chgCls}">(${Number(goldInr.gold_change_pct) >= 0 ? '+' : ''}${goldInr.gold_change_pct}%)</em> · USD/INR ${Number(goldInr.usdinr).toFixed(4)}</span>
      </div>
      <div class="gold-banner-note">${escapeHtml(goldInr.note || '')}</div>
    </div>`;
}

function marketTag(market) {
  if (market === 'gold') return '<span class="tag-badge tag-gold">GOLD</span>';
  if (market === 'forex') return '<span class="tag-badge tag-fx">FX</span>';
  return '<span class="tag-badge tag-stock">NSE</span>';
}

function renderScoreMeter(score) {
  const s = Number(score || 0);
  const cls = s >= 4 ? 'on-high' : (s >= 3 ? 'on-mid' : 'on-low');
  const bars = [1, 2, 3, 4].map((i) => `<i class="${i <= s ? cls : ''}"></i>`).join('');
  return `<span class="score-meter"><span class="score-bars">${bars}</span><b>${s}/4</b></span>`;
}

function renderScanCard(scan) {
  const card = document.createElement('div');
  card.className = 'data-card';
  const rowsData = scan.results || [];
  const hasMultipleMarkets = new Set(rowsData.map((r) => r.market)).size > 1;

  const head = document.createElement('div');
  head.className = 'data-card-head';
  head.innerHTML = `<span>${escapeHtml((scan.market || 'all').toUpperCase())} SCAN · ${rowsData.length}/${scan.watchlist_count || rowsData.length} loaded</span>`;

  let currentFilter = 'all';
  const searchInput = document.createElement('input');
  searchInput.type = 'search';
  searchInput.className = 'table-filter-input';
  searchInput.placeholder = 'Filter ticker…';
  searchInput.addEventListener('input', () => drawRows());
  if (rowsData.length >= 4) head.append(searchInput);
  const tableWrap = document.createElement('div');
  tableWrap.className = 'table-scroll';

  const drawRows = () => {
    const q = (searchInput.value || '').trim().toLowerCase();
    const filtered = rowsData.filter((r) => {
      if (currentFilter !== 'all' && r.market !== currentFilter) return false;
      if (q && !`${r.display_symbol} ${r.company}`.toLowerCase().includes(q)) return false;
      return true;
    });
    const body = filtered.map((item) => {
      const chg = Number(item.change_pct || 0);
      const chgCls = chg >= 0 ? 'pos' : 'neg';
      return `
        <tr data-asset="${escapeHtml(item.display_symbol)}">
          <td><div class="asset-cell"><b>${escapeHtml(item.display_symbol)} ${marketTag(item.market)}</b><small>${escapeHtml(item.company)}</small></div></td>
          <td class="num"><b>${escapeHtml(item.formatted_price)}</b></td>
          <td class="num ${chgCls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</td>
          <td class="num">${renderScoreMeter(item.score)}</td>
          <td class="num">${item.rsi}</td>
          <td><span class="tag-badge ${item.signal ? 'tag-bull' : 'tag-wait'}">${item.signal ? 'BULLISH' : 'WAIT'}</span></td>
        </tr>`;
    }).join('');
    tableWrap.innerHTML = `
      <table class="market-table">
        <thead><tr><th>Asset</th><th class="num">Price</th><th class="num">Chg</th><th class="num">Score</th><th class="num">RSI</th><th>Signal</th></tr></thead>
        <tbody>${body || '<tr><td colspan="6">No assets in this filter.</td></tr>'}</tbody>
      </table>`;
    tableWrap.querySelectorAll('tr[data-asset]').forEach((tr) => {
      tr.addEventListener('click', () => sendMessage(`Analyse ${tr.dataset.asset}`));
    });
  };

  if (hasMultipleMarkets) {
    const tabs = document.createElement('div');
    tabs.className = 'card-filter-tabs';
    ['all', 'stocks', 'forex', 'gold'].forEach((f) => {
      const b = document.createElement('button');
      b.textContent = f === 'stocks' ? 'NSE' : f.charAt(0).toUpperCase() + f.slice(1);
      if (f === 'all') b.classList.add('active');
      b.addEventListener('click', () => {
        tabs.querySelectorAll('button').forEach((x) => x.classList.remove('active'));
        b.classList.add('active');
        currentFilter = f;
        drawRows();
      });
      tabs.append(b);
    });
    head.append(tabs);
  }

  card.append(head);
  if (scan.gold_inr) {
    const banner = document.createElement('div');
    banner.innerHTML = renderGoldBanner(scan.gold_inr);
    card.append(banner.firstElementChild);
  }
  drawRows();
  card.append(tableWrap);
  return card;
}

function renderAssetCard(asset, goldInr = null) {
  const card = document.createElement('div');
  card.className = 'data-card';
  const chg = Number(asset.change_pct || 0);
  const pos = chg >= 0;
  const conditions = (asset.conditions || []).map((c) => `
    <div class="cond-item">
      <span class="cond-dot ${c.passed ? 'cond-pass' : 'cond-fail'}">${c.passed ? '✓' : '○'}</span>
      <span>${escapeHtml(c.label)}</span>
    </div>`).join('');

  card.innerHTML = `
    <div class="data-card-head">
      <span>${escapeHtml(asset.company)} · ${escapeHtml(asset.display_symbol)} ${marketTag(asset.market)}</span>
      <span class="tag-badge ${asset.signal ? 'tag-bull' : 'tag-wait'}">${asset.score}/4 ${asset.signal ? 'BULLISH' : 'WAIT'}</span>
    </div>
    ${goldInr && asset.symbol === 'GC=F' ? renderGoldBanner(goldInr) : ''}
    <div class="asset-hero">
      <div>
        <span class="asset-price-big">${escapeHtml(asset.formatted_price)}</span>
        <span class="asset-change ${pos ? 'pos' : 'neg'}">${pos ? '+' : ''}${chg.toFixed(2)}%</span>
        <div style="font-size:11px;color:var(--muted);margin-top:4px">Session: ${escapeHtml(asset.session_date)} · 30-day trend</div>
      </div>
      ${buildSparkline(asset.history, pos)}
    </div>
    <div class="metrics-grid">
      <div class="metric-box"><small>EMA 20</small><b>${Number(asset.ema20).toLocaleString('en-US', { maximumFractionDigits: asset.market === 'forex' ? 4 : 2 })}</b></div>
      <div class="metric-box"><small>EMA 50</small><b>${Number(asset.ema50).toLocaleString('en-US', { maximumFractionDigits: asset.market === 'forex' ? 4 : 2 })}</b></div>
      <div class="metric-box"><small>RSI (14)</small><b>${asset.rsi}</b></div>
      <div class="metric-box"><small>MACD Hist</small><b>${Number(asset.macd_hist) >= 0 ? '+' : ''}${asset.macd_hist}</b></div>
    </div>
    ${conditions ? `<div class="cond-list">${conditions}</div>` : ''}`;
  return card;
}

function renderYouTubeCard(yt) {
  const card = document.createElement('div');
  card.className = 'yt-card';
  const sent = yt.sentiment || 'NEUTRAL';
  const sentCls = sent === 'BULLISH' ? 'tag-bull' : (sent === 'BEARISH' ? 'neg' : 'tag-wait');
  const chips = (yt.mentioned || []).map((sym) =>
    `<button type="button" class="yt-ticker-btn" data-sym="${escapeHtml(sym)}">${escapeHtml(sym)}</button>`
  ).join('');
  card.innerHTML = `
    <a class="yt-thumb-link" href="${escapeHtml(yt.url)}" target="_blank" rel="noopener noreferrer">
      <img src="${escapeHtml(yt.thumbnail)}" alt="${escapeHtml(yt.title)}" loading="lazy">
      <span class="yt-play-badge">▶ YouTube</span>
    </a>
    <div class="yt-body">
      <div class="yt-title">${escapeHtml(yt.title)}</div>
      <div class="yt-meta">${escapeHtml(yt.channel)} · ${yt.word_count ? yt.word_count.toLocaleString() + ' words' : escapeHtml(yt.transcript_status || 'metadata only')}</div>
      <div class="yt-chips">
        <span class="tag-badge ${sentCls}">${escapeHtml(sent)} (${yt.bull_pct}%)</span>
        ${chips}
      </div>
      <div class="yt-sent-bar" title="Bullish vs bearish keyword ratio"><div class="yt-sent-fill" style="width:${Number(yt.bull_pct || 50)}%"></div></div>
    </div>`;
  card.querySelectorAll('.yt-ticker-btn').forEach((btn) => {
    btn.addEventListener('click', () => sendMessage(`Analyse ${btn.dataset.sym}`));
  });
  return card;
}

function renderPositionCard(position) {
  const card = document.createElement('div');
  card.className = 'data-card';
  if (!position) {
    card.innerHTML = `<div class="data-card-head"><span>PAPER PORTFOLIO</span><span class="tag-badge tag-wait">IDLE</span></div>
      <div style="padding:14px;font-size:13px;color:var(--muted)">No open simulated position right now.</div>`;
    return card;
  }
  const pnl = position.price_available ? Number(position.pnl) : 0;
  const cls = pnl >= 0 ? 'pos' : 'neg';
  card.innerHTML = `
    <div class="data-card-head">
      <span>${escapeHtml(position.company)} · ${escapeHtml(position.symbol)}</span>
      <span class="tag-badge tag-gold">SIMULATED ₹1</span>
    </div>
    <div class="metrics-grid" style="padding-top:12px">
      <div class="metric-box"><small>Entry price</small><b>₹${Number(position.entry_price).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</b></div>
      <div class="metric-box"><small>Latest close</small><b>${position.price_available ? '₹' + Number(position.current_price).toLocaleString('en-IN', { maximumFractionDigits: 2 }) : 'Unavailable'}</b></div>
      <div class="metric-box"><small>Gross P/L</small><b class="${cls}">${position.price_available ? (pnl >= 0 ? '+' : '−') + '₹' + Math.abs(pnl).toFixed(4) : '—'}</b></div>
      <div class="metric-box"><small>Return</small><b class="${cls}">${position.price_available ? (Number(position.pnl_pct) >= 0 ? '+' : '') + position.pnl_pct + '%' : '—'}</b></div>
    </div>`;
  return card;
}

/* ---------- Chat Storage (localStorage) ---------- */
function loadChats() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) || '[]');
    return Array.isArray(raw) ? raw : [];
  } catch { return []; }
}
function saveChats() {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(chats.slice(0, 30))); } catch (_) {}
}
function getActiveChat() {
  return chats.find((c) => c.id === activeChatId) || null;
}
function ensureActiveChat(firstTitle = 'New chat') {
  let chat = getActiveChat();
  if (!chat) {
    chat = { id: uid(), title: firstTitle.slice(0, 42), createdAt: new Date().toISOString(), messages: [] };
    chats.unshift(chat);
    activeChatId = chat.id;
    saveChats();
    renderHistory();
  }
  return chat;
}

function renderHistory() {
  const list = $('historyList');
  if (!chats.length) {
    list.innerHTML = '<div class="mini-empty" style="padding:4px 6px">Your chats will appear here.</div>';
    return;
  }
  const todayStr = new Date().toDateString();
  const todayChats = chats.filter((c) => c.createdAt && new Date(c.createdAt).toDateString() === todayStr);
  const olderChats = chats.filter((c) => !c.createdAt || new Date(c.createdAt).toDateString() !== todayStr);
  const renderGroup = (label, arr) => !arr.length ? '' :
    `<div class="history-group-label">${label}</div>` + arr.map((c) => `
      <div class="history-item ${c.id === activeChatId ? 'active' : ''}" data-id="${escapeHtml(c.id)}">
        <span class="history-item-title">${escapeHtml(c.title)}</span>
        <button class="history-del" data-del="${escapeHtml(c.id)}" title="Delete chat">×</button>
      </div>`).join('');
  list.innerHTML = renderGroup('Today', todayChats) + renderGroup('Previous', olderChats);

  list.querySelectorAll('.history-item').forEach((item) => {
    item.addEventListener('click', (e) => {
      if (e.target.dataset.del) return;
      activeChatId = item.dataset.id;
      renderActiveChat();
      renderHistory();
      closeMobileSidebar();
    });
  });
  list.querySelectorAll('.history-del').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const id = btn.dataset.del;
      chats = chats.filter((c) => c.id !== id);
      if (activeChatId === id) activeChatId = null;
      saveChats();
      renderHistory();
      renderActiveChat();
    });
  });
}

function scrollToBottom() {
  viewport.scrollTop = viewport.scrollHeight;
}

function appendMessageDOM(msg, animate = false) {
  welcomeHero.classList.add('hidden');
  const row = document.createElement('div');
  row.className = `msg-row ${msg.role === 'user' ? 'msg-user' : 'msg-assistant'}`;

  if (msg.role === 'user') {
    const bubble = document.createElement('div');
    bubble.className = 'user-bubble';
    bubble.textContent = msg.content;
    row.append(bubble);
  } else {
    const av = document.createElement('div');
    av.className = 'assistant-avatar';
    av.textContent = '✦';
    const body = document.createElement('div');
    body.className = 'assistant-body';
    const textDiv = document.createElement('div');
    textDiv.className = 'assistant-text';
    if (animate && msg.content && msg.content.length < 1800) {
      let idx = 0;
      const full = msg.content;
      const step = Math.max(8, Math.ceil(full.length / 26));
      const timer = setInterval(() => {
        idx += step;
        if (idx >= full.length) {
          textDiv.innerHTML = renderMarkdown(full);
          clearInterval(timer);
        } else {
          textDiv.innerHTML = renderMarkdown(full.slice(0, idx));
        }
        scrollToBottom();
      }, 22);
    } else {
      textDiv.innerHTML = renderMarkdown(msg.content);
    }
    body.append(textDiv);

    const p = msg.payload;
    if (p) {
      if (p.kind === 'scan' && p.scan) body.append(renderScanCard(p.scan));
      else if (p.kind === 'asset' && p.asset) body.append(renderAssetCard(p.asset, p.gold_inr));
      else if (p.kind === 'compare' && Array.isArray(p.items)) {
        body.append(renderScanCard({ market: 'compare', watchlist_count: p.items.length, results: p.items, gold_inr: p.gold_inr }));
      } else if (p.kind === 'youtube' && p.youtube) body.append(renderYouTubeCard(p.youtube));
      else if (p.kind === 'status' && p.status) body.append(renderPositionCard(p.status.position));
    }

    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const copyBtn = document.createElement('button');
    copyBtn.className = 'msg-action-btn';
    copyBtn.textContent = 'Copy';
    copyBtn.addEventListener('click', () => {
      navigator.clipboard?.writeText(msg.content || '');
      copyBtn.textContent = 'Copied';
      setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1400);
    });
    actions.append(copyBtn);
    if (p && p.llm_provider) {
      const badge = document.createElement('span');
      badge.style.cssText = 'font-size:10.5px;color:var(--muted);margin-left:6px';
      badge.textContent = `via ${p.llm_provider.toUpperCase()}`;
      actions.append(badge);
    }
    body.append(actions);
    if (p && (p.kind === 'scan' || p.kind === 'asset')) {
      const fups = document.createElement('div');
      fups.className = 'followup-chips';
      const suggestions = p.kind === 'scan'
        ? (p.scan && p.scan.market === 'forex' ? ['Scan next Forex batch', 'Gold price', 'Scan NSE stocks'] : ['Scan next NSE stock batch', 'Gold price', 'Scan forex'])
        : [`Compare ${p.asset.display_symbol} and gold`, 'Scan all markets', 'Explain the strategy'];
      suggestions.forEach((s) => {
        const b = document.createElement('button');
        b.className = 'followup-chip';
        b.textContent = s;
        b.addEventListener('click', () => sendMessage(s));
        fups.append(b);
      });
      body.append(fups);
    }
    row.append(av, body);
  }
  messagesEl.append(row);
  scrollToBottom();
  return row;
}

function renderActiveChat() {
  Array.from(messagesEl.children).forEach((el) => {
    if (el !== welcomeHero) el.remove();
  });
  const chat = getActiveChat();
  if (!chat || !chat.messages.length) {
    welcomeHero.classList.remove('hidden');
    return;
  }
  welcomeHero.classList.add('hidden');
  chat.messages.forEach(appendMessageDOM);
}

function addThinkingRow() {
  const row = document.createElement('div');
  row.className = 'msg-row msg-assistant';
  row.id = 'thinkingRow';
  row.innerHTML = `<div class="assistant-avatar">✦</div><div class="assistant-body"><div class="thinking-dots"><i></i><i></i><i></i><span>Checking live market data…</span></div></div>`;
  messagesEl.append(row);
  scrollToBottom();
  return row;
}

/* ---------- Sending Messages ---------- */
async function sendMessage(rawText) {
  const text = String(rawText || '').trim();
  if (!text || isSending) return;
  isSending = true;
  sendButton.disabled = true;

  const chat = ensureActiveChat(text);
  if (chat.messages.length === 0) {
    chat.title = text.slice(0, 44);
    renderHistory();
  }

  const userMsg = { role: 'user', content: text };
  chat.messages.push(userMsg);
  appendMessageDOM(userMsg);
  saveChats();

  chatInput.value = '';
  autoResize();
  const thinking = addThinkingRow();

  try {
    const historyForApi = chat.messages.slice(-10, -1).map((m) => ({ role: m.role, content: m.content }));
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text, history: historyForApi, market: selectedMarket, lang: currentLang, period: selectedPeriod }),
    });
    const data = await res.json();
    thinking.remove();
    if (!res.ok) throw new Error(data.detail || 'Request failed');

    const assistantMsg = { role: 'assistant', content: data.reply || 'Done.', payload: data };
    chat.messages.push(assistantMsg);
    saveChats();
    appendMessageDOM(assistantMsg, true);

    if (data.kind === 'status' && data.status) updatePosition(data.status.position);
    if (data.kind === 'scan' && data.scan) showToast('Scan complete', `${data.scan.count} assets analysed (${data.scan.market}).`);
  } catch (err) {
    thinking.remove();
    const errMsg = { role: 'assistant', content: `Couldn't complete that request: ${err.message}` };
    chat.messages.push(errMsg);
    saveChats();
    appendMessageDOM(errMsg);
  } finally {
    isSending = false;
    sendButton.disabled = !chatInput.value.trim();
    chatInput.focus();
  }
}

/* ---------- Sidebar Status & Alerts ---------- */
function updatePosition(position) {
  const empty = $('positionEmpty');
  const sum = $('positionSummary');
  if (!position) {
    empty.classList.remove('hidden');
    sum.classList.add('hidden');
    return;
  }
  empty.classList.add('hidden');
  sum.classList.remove('hidden');
  const pnlCls = position.price_available && Number(position.pnl) < 0 ? 'neg' : 'pos';
  sum.innerHTML = `
    <div class="mini-pos-row"><b>${escapeHtml(position.symbol)}</b><span class="${pnlCls}">${position.price_available ? (Number(position.pnl) >= 0 ? '+' : '−') + '₹' + Math.abs(Number(position.pnl)).toFixed(4) : '—'}</span></div>
    <div class="mini-pos-row" style="color:var(--muted)"><span>Entry ${escapeHtml(position.entry_date)}</span><span>${position.price_available ? '₹' + Number(position.current_price).toLocaleString('en-IN', { maximumFractionDigits: 2 }) : ''}</span></div>`;
}

function updateAlerts(events) {
  const list = $('alertList');
  if (!events || !events.length) {
    list.innerHTML = '<div class="mini-empty">No alerts yet</div>';
    $('alertCount').textContent = '0';
    return;
  }
  $('alertCount').textContent = String(events.length);
  list.innerHTML = events.slice(0, 4).map((e) => `
    <div class="mini-alert"><span>${escapeHtml(e.title)}</span><small>${escapeHtml(formatTime(e.created_at))}</small></div>`).join('');
}

function showToast(title, body) {
  const el = document.createElement('div');
  el.className = 'toast';
  el.innerHTML = `<b>${escapeHtml(title)}</b>${escapeHtml(body)}`;
  $('toastStack').append(el);
  setTimeout(() => el.remove(), 5500);
}

async function refreshStatus() {
  try {
    const res = await fetch('/api/status');
    if (!res.ok) throw new Error('offline');
    const data = await res.json();
    $('connectionText').textContent = 'Live';
    $('connDot').classList.remove('offline');
    $('aiModePill').textContent = data.llm_provider ? `${data.llm_provider.toUpperCase()} AI` : 'Local Engine';
    if (data.watchlists) {
      const sub = document.querySelector('.model-sub');
      if (sub) sub.textContent = `${Number(data.watchlists.stocks || 0).toLocaleString()} NSE · ${Number(data.watchlists.forex || 0)} FX · Gold`;
      if ($('pulseNse')) $('pulseNse').textContent = Number(data.watchlists.stocks || 0).toLocaleString();
      if ($('pulseFx')) $('pulseFx').textContent = Number(data.watchlists.forex || 0);
    }
    updatePosition(data.position);
    updateAlerts(data.events || []);
  } catch {
    $('connectionText').textContent = 'Offline';
    $('connDot').classList.add('offline');
  }
}

async function pollEvents() {
  try {
    const res = await fetch(`/api/events?since=${latestEventId}`);
    const data = await res.json();
    if (data.events && data.events.length) {
      data.events.forEach((ev) => {
        latestEventId = Math.max(latestEventId, Number(ev.id));
        showToast(ev.title, (ev.message || '').split('\n')[0]);
        if (notificationPermission === 'granted' && typeof Notification !== 'undefined') {
          try { new Notification(ev.title, { body: ev.message.split('\n').slice(0, 2).join(' · '), icon: '/static/icon.svg' }); } catch (_) {}
        }
      });
      refreshStatus();
    }
  } catch (_) {}
}

async function runPaperCycle() {
  try {
    const res = await fetch('/api/paper-cycle', { method: 'POST' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Cycle failed');
    showToast('Paper cycle', data.processed ? 'Daily cycle processed.' : 'Waiting for fresh session data.');
    await refreshStatus();
  } catch (err) {
    showToast('Paper cycle unavailable', err.message);
  }
}



/* ---------- Virtual trading desk ---------- */
const vtMoney = (value) => '₹' + Number(value || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function vtSetMessage(message, error = false) {
  const el = $('vtMessage');
  if (!el) return;
  el.textContent = message;
  el.classList.toggle('error', !!error);
}
function vtRenderPortfolio(data) {
  $('vtCash').textContent = vtMoney(data.cash);
  $('vtMarketValue').textContent = vtMoney(data.market_value);
  $('vtTotalPnl').textContent = (Number(data.total_pnl) >= 0 ? '+' : '−') + vtMoney(Math.abs(Number(data.total_pnl || 0)));
  $('vtTotalPnl').classList.toggle('neg', Number(data.total_pnl) < 0);
  $('vtTotalPnl').classList.toggle('pos', Number(data.total_pnl) >= 0);
  const holdings = data.holdings || [];
  $('vtHoldingCount').textContent = `${holdings.length} position${holdings.length === 1 ? '' : 's'}`;
  $('vtHoldings').innerHTML = holdings.length ? holdings.map((h) => {
    const pnl = Number(h.unrealized_pnl_inr || 0);
    return `<tr class="vt-holding-row" data-symbol="${escapeHtml(h.symbol)}" title="Click to view chart"><td><button class="vt-asset-link" type="button" data-vt-chart="${escapeHtml(h.symbol)}"><b>${escapeHtml(h.display_symbol)}</b><small>${escapeHtml(h.company || '')}</small></button></td><td>${Number(h.quantity).toLocaleString('en-IN', { maximumFractionDigits: 6 })}</td><td>${vtMoney(h.avg_cost_inr)}</td><td>${vtMoney(h.last_price_inr)}</td><td>${vtMoney(h.market_value_inr)}</td><td class="${pnl >= 0 ? 'pos' : 'neg'}">${pnl >= 0 ? '+' : '−'}${vtMoney(Math.abs(pnl))}<small>${Number(h.unrealized_pnl_pct || 0).toFixed(2)}%</small></td></tr>`;
  }).join('') : '<tr><td colspan="6" class="vt-empty">No virtual positions yet. Place your first BUY order above.</td></tr>';
  const trades = data.trades || [];
  $('vtTrades').innerHTML = trades.length ? trades.slice(0, 25).map((t) => {
    const dt = t.created_at ? new Date(t.created_at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
    return `<tr><td><span class="vt-side ${t.side === 'BUY' ? 'buy' : 'sell'}">${escapeHtml(t.side)}</span></td><td>${escapeHtml(t.display_symbol || t.symbol)}</td><td>${Number(t.quantity).toLocaleString('en-IN', { maximumFractionDigits: 6 })}</td><td>${vtMoney(t.price_inr)}</td><td>${escapeHtml(dt)}</td></tr>`;
  }).join('') : '<tr><td colspan="5" class="vt-empty">No orders yet.</td></tr>';
}
let vtChartRequest = 0;
let vtCurrentChartSymbol = '';
function vtDrawChart(data) {
  const canvas = $('vtChartCanvas');
  const bars = (data.bars || []).filter(b => [b.open,b.high,b.low,b.close].every(v => Number.isFinite(Number(v))));
  if (!bars.length) { canvas.innerHTML = '<div class="vt-chart-placeholder">No OHLC candle data available for this selection.</div>'; return; }
  const shown = bars.slice(-100);
  const prices = shown.flatMap(b => [Number(b.high), Number(b.low)]);
  const min = Math.min(...prices), max = Math.max(...prices);
  const pad = (max-min)*.09 || Math.max(Math.abs(max)*.008,.01);
  const lo=min-pad, hi=max+pad;
  const W=1000,H=360,L=78,R=22,T=18,B=36;
  const plotW=W-L-R, plotH=H-T-B;
  const y=v=>T+((hi-v)/(hi-lo))*plotH;
  const slot=plotW/shown.length, bodyW=Math.max(3,Math.min(11,slot*.62));
  const grid=Array.from({length:6},(_,i)=>{const val=hi-(hi-lo)*i/5, yy=y(val);return `<line x1="${L}" y1="${yy}" x2="${W-R}" y2="${yy}" class="vt-gridline"/><text x="${L-10}" y="${yy+4}" text-anchor="end" class="vt-axis-label">${val.toLocaleString('en-IN',{maximumFractionDigits:2})}</text>`}).join('');
  const candles=shown.map((b,i)=>{
    const o=Number(b.open),h=Number(b.high),l=Number(b.low),c=Number(b.close);
    const up=c>=o, xx=L+(i+.5)*slot, top=Math.min(y(o),y(c)), bodyH=Math.max(1.5,Math.abs(y(o)-y(c)));
    const cls=up?'vt-candle-up':'vt-candle-down';
    return `<g class="vt-candle ${i===shown.length-1?'vt-candle-latest':''}"><line x1="${xx}" y1="${y(h)}" x2="${xx}" y2="${y(l)}" class="${cls}-wick"/><rect x="${xx-bodyW/2}" y="${top}" width="${bodyW}" height="${bodyH}" rx="1" class="${cls}"/></g>`;
  }).join('');
  const labels=[0,Math.floor((shown.length-1)/2),shown.length-1].map(i=>{const stamp=shown[i].time?new Date(shown[i].time):null;const label=stamp&&!isNaN(stamp)?stamp.toLocaleDateString(undefined,{month:'short',day:'numeric'}):'';return `<text x="${L+(i+.5)*slot}" y="${H-10}" text-anchor="middle" class="vt-axis-label">${label}</text>`}).join('');
  const last=shown[shown.length-1], current=Number(last.close), lastY=y(current);
  canvas.innerHTML=`<svg class="vt-candle-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeHtml(data.display_symbol)} candlestick price chart">${grid}${candles}<line x1="${L}" y1="${lastY}" x2="${W-R}" y2="${lastY}" class="vt-last-price-line"/><rect x="${W-R-66}" y="${lastY-11}" width="66" height="22" rx="4" class="vt-last-price-tag"/><text x="${W-R-33}" y="${lastY+4}" text-anchor="middle" class="vt-last-price-text">${current.toLocaleString('en-IN',{maximumFractionDigits:2})}</text>${labels}</svg>`;
  $('vtChartTitle').textContent=`${data.display_symbol} · Candlestick chart`;
  $('vtChartMeta').textContent=`${data.company||data.display_symbol} · ${shown.length} candles · ${data.interval} · auto-refresh every 30s`;
  $('vtChartPrice').textContent=Number(data.price).toLocaleString('en-IN',{maximumFractionDigits:4});
  const change=Number(data.change_pct||0);
  $('vtChartChange').textContent=`${change>=0?'+':''}${change.toFixed(2)}% across selected window`;
  $('vtChartChange').className=change>=0?'pos':'neg';
}
async function vtLoadChart(symbol, silent=false) {
  const selected=(symbol||vtCurrentChartSymbol||$('vtSymbol').value||'RELIANCE').trim();
  if(!selected)return;
  vtCurrentChartSymbol=selected;
  if($('vtChartSymbol'))$('vtChartSymbol').value=selected;
  if($('vtSymbol'))$('vtSymbol').value=selected;
  const [period,interval]=$('vtChartPeriod').value.split('|');
  const requestId=++vtChartRequest;
  if(!silent)$('vtChartCanvas').innerHTML='<div class="vt-chart-placeholder">Loading market candles…</div>';
  try{
    const res=await fetch(`/api/virtual/chart?symbol=${encodeURIComponent(selected)}&period=${encodeURIComponent(period)}&interval=${encodeURIComponent(interval)}&_=${Date.now()}`,{cache:'no-store'});
    const data=await res.json();
    if(!res.ok)throw new Error(data.detail||'Chart data unavailable');
    if(requestId!==vtChartRequest)return;
    vtDrawChart(data);
  }catch(err){if(requestId===vtChartRequest&&!silent)$('vtChartCanvas').innerHTML=`<div class="vt-chart-placeholder">${escapeHtml(err.message)}</div>`;}
}
// Refresh the latest provider candles while the trading desk is open.
// This is a data refresh, not a fabricated tick-by-tick price animation.
setInterval(()=>{
  const overlay=$('virtualTradingOverlay');
  if(!document.hidden&&overlay&&!overlay.classList.contains('hidden')&&vtCurrentChartSymbol){vtLoadChart(vtCurrentChartSymbol,true);}
},30000);

async function vtRefresh() {
  try {
    const res = await fetch('/api/virtual/portfolio');
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Could not load portfolio');
    vtRenderPortfolio(data);
  } catch (err) { vtSetMessage(err.message, true); }
}
async function vtPlaceOrder(side) {
  const symbol = $('vtSymbol').value.trim();
  const quantity = Number($('vtQuantity').value);
  if (!symbol) return vtSetMessage('Enter a stock, Forex pair, Gold or Silver symbol.', true);
  if (!Number.isFinite(quantity) || quantity <= 0) return vtSetMessage('Enter a quantity greater than zero.', true);
  const button = side === 'BUY' ? $('vtBuy') : $('vtSell');
  button.disabled = true;
  vtSetMessage(`Fetching latest quote and placing virtual ${side}…`);
  try {
    const res = await fetch(`/api/virtual/${side.toLowerCase()}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol, quantity })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Order failed');
    vtSetMessage(data.message || 'Virtual order completed.');
    vtRenderPortfolio(data.portfolio);
    showToast(`Virtual ${side} completed`, data.message || symbol);
  } catch (err) { vtSetMessage(err.message, true); }
  finally { button.disabled = false; }
}
function vtOpen() {
  $('virtualTradingOverlay').classList.remove('hidden');
  document.body.classList.add('vt-open');
  vtSetMessage('Orders use the latest available market quote and are simulated locally.');
  vtRefresh();
  vtLoadChart($('vtSymbol').value || 'RELIANCE');
}
function vtClose() {
  $('virtualTradingOverlay').classList.add('hidden');
  document.body.classList.remove('vt-open');
}

/* ---------- UI Controls ---------- */
function autoResize() {
  chatInput.style.height = 'auto';
  chatInput.style.height = Math.min(chatInput.scrollHeight, 140) + 'px';
  sendButton.disabled = isSending || !chatInput.value.trim();
}

function isMobile() { return window.innerWidth <= 820; }
function closeMobileSidebar() {
  sidebar.classList.remove('mobile-open');
  backdrop.classList.add('hidden');
}

$('openSidebarBtn').addEventListener('click', () => {
  if (isMobile()) {
    sidebar.classList.add('mobile-open');
    backdrop.classList.remove('hidden');
  } else {
    sidebar.classList.toggle('collapsed');
  }
});
$('closeSidebarBtn').addEventListener('click', () => {
  if (isMobile()) closeMobileSidebar();
  else sidebar.classList.add('collapsed');
});
backdrop.addEventListener('click', closeMobileSidebar);

$('newChatBtn').addEventListener('click', () => {
  activeChatId = null;
  renderActiveChat();
  renderHistory();
  closeMobileSidebar();
  chatInput.focus();
});
$('brandHome').addEventListener('click', () => {
  activeChatId = null;
  renderActiveChat();
  renderHistory();
});

$('scopePills').querySelectorAll('.scope-pill').forEach((pill) => {
  pill.addEventListener('click', () => {
    $('scopePills').querySelectorAll('.scope-pill').forEach((p) => p.classList.remove('active'));
    pill.classList.add('active');
    selectedMarket = pill.dataset.market;
  });
});

document.querySelectorAll('[data-prompt]').forEach((btn) => {
  btn.addEventListener('click', () => sendMessage(btn.dataset.prompt));
});

$('paperCycleButton').addEventListener('click', runPaperCycle);
$('virtualTradingButton').addEventListener('click', vtOpen);
$('vtLoadChart').addEventListener('click', () => vtLoadChart());
$('vtChartPeriod').addEventListener('change', () => vtLoadChart());
$('vtChartSymbol').addEventListener('change', () => { const symbol=$('vtChartSymbol').value.trim(); if(symbol){$('vtSymbol').value=symbol;vtLoadChart(symbol);} });
$('vtChartSymbol').addEventListener('keydown', (event) => { if(event.key==='Enter'){event.preventDefault();const symbol=$('vtChartSymbol').value.trim();if(symbol){$('vtSymbol').value=symbol;vtLoadChart(symbol);}} });
$('vtSymbol').addEventListener('change', () => vtLoadChart());
$('vtHoldings').addEventListener('click', (event) => {
  const button = event.target.closest('[data-vt-chart]');
  if (!button) return;
  const symbol = button.getAttribute('data-vt-chart');
  $('vtSymbol').value = symbol;
  vtLoadChart(symbol);
});
$('vtClose').addEventListener('click', vtClose);
$('virtualTradingOverlay').addEventListener('click', (event) => { if (event.target === $('virtualTradingOverlay')) vtClose(); });
$('vtBuy').addEventListener('click', () => vtPlaceOrder('BUY'));
$('vtSell').addEventListener('click', () => vtPlaceOrder('SELL'));
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !$('virtualTradingOverlay').classList.contains('hidden')) vtClose(); });


$('enableAlerts').addEventListener('click', async () => {
  if (!('Notification' in window)) {
    showToast('Unavailable', 'Browser notifications are not supported here.');
    return;
  }
  notificationPermission = await Notification.requestPermission();
  showToast(notificationPermission === 'granted' ? 'Alerts enabled' : 'Permission blocked',
    notificationPermission === 'granted' ? 'Notifications will pop up when events arrive.' : 'Enable notifications in browser settings.');
});

/* Theme */
function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  $('themeLabel').textContent = theme === 'light' ? 'Dark mode' : 'Light mode';
  localStorage.setItem(THEME_KEY, theme);
}
$('themeToggle').addEventListener('click', () => {
  const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  applyTheme(next);
});

chatInput.addEventListener('input', autoResize);
chatInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendMessage(chatInput.value);
  }
});
chatForm.addEventListener('submit', (e) => {
  e.preventDefault();
  sendMessage(chatInput.value);
});

async function init() {
  applyTheme(localStorage.getItem(THEME_KEY) || 'dark');
  if ('serviceWorker' in navigator && (location.hostname === 'localhost' || location.hostname === '127.0.0.1' || location.protocol === 'https:')) {
    try { await navigator.serviceWorker.register('/sw.js'); } catch (_) {}
  }
  renderHistory();
  renderActiveChat();
  await refreshStatus();
  const initial = await fetch('/api/events?since=0').then((r) => r.json()).catch(() => ({ events: [] }));
  latestEventId = Number(initial.latest_id || 0);
  setInterval(refreshStatus, 30000);
  setInterval(pollEvents, 8000);
  loadTicker();
  setInterval(loadTicker, 300000);
}
init();

/* ---------- Live Ticker Strip ---------- */
async function loadTicker() {
  const bar = $('tickerBar');
  if (!bar) return;
  try {
    const res = await fetch('/api/ticker');
    if (!res.ok) return;
    const data = await res.json();
    const items = data.items || [];
    if (!items.length) return;
    bar.innerHTML = items.map((item) => {
      const chg = Number(item.change_pct || 0);
      const cls = chg >= 0 ? 'pos' : 'neg';
      return `<button class="ticker-chip" data-sym="${escapeHtml(item.display_symbol)}">
        <b>${escapeHtml(item.display_symbol)}</b>
        <span>${escapeHtml(item.formatted_price)}</span>
        <em class="${cls}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</em>
      </button>`;
    }).join('');
    bar.querySelectorAll('.ticker-chip').forEach((btn) => {
      btn.addEventListener('click', () => sendMessage(`Analyse ${btn.dataset.sym}`));
    });
    const goldItem = items.find((x) => x.symbol === 'GC=F');
    if (goldItem && $('pulseGold')) {
      $('pulseGold').textContent = goldItem.formatted_price;
      const gChg = Number(goldItem.change_pct || 0);
      if ($('pulseGoldSub')) {
        $('pulseGoldSub').textContent = `${gChg >= 0 ? '+' : ''}${gChg.toFixed(2)}% session`;
        $('pulseGoldSub').className = `pulse-sub ${gChg >= 0 ? 'pos' : 'neg'}`;
      }
    }
    bar.classList.remove('hidden');
  } catch (_) {}
}

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    activeChatId = null;
    renderActiveChat();
    renderHistory();
    chatInput.focus();
  }
});


/* ---------- 20-Language i18n ---------- */
const LANG_KEY = 'market_buddy_lang_v5';
const TOKEN_KEY = 'market_buddy_token_v5';
const GUEST_KEY = 'market_buddy_guest_v5';
let currentLang = localStorage.getItem(LANG_KEY) || 'en';
let authMode = 'signup';

function t(key) {
  const dict = (window.MB_I18N && window.MB_I18N[currentLang]) || (window.MB_I18N && window.MB_I18N.en) || {};
  return dict[key] || (window.MB_I18N && window.MB_I18N.en && window.MB_I18N.en[key]) || key;
}

function populateLanguageSelects() {
  const langs = window.MB_LANGUAGES || [{ code: 'en', name: 'English', native: 'English', dir: 'ltr' }];
  const optionsHtml = langs.map((l) => `<option value="${l.code}">${l.native} (${l.name})</option>`).join('');
  ['langSelect', 'authLangSelect'].forEach((id) => {
    const sel = $(id);
    if (!sel) return;
    sel.innerHTML = optionsHtml;
    sel.value = currentLang;
    sel.addEventListener('change', () => applyLanguage(sel.value));
  });
}

function applyLanguage(code) {
  const langs = window.MB_LANGUAGES || [];
  const meta = langs.find((l) => l.code === code) || { code: 'en', dir: 'ltr' };
  currentLang = meta.code;
  localStorage.setItem(LANG_KEY, currentLang);
  document.documentElement.lang = currentLang;
  document.documentElement.dir = meta.dir || 'ltr';
  if ($('langSelect')) $('langSelect').value = currentLang;
  if ($('authLangSelect')) $('authLangSelect').value = currentLang;
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    const val = t(el.dataset.i18n);
    if (val) el.textContent = val;
  });
  if ($('chatInput')) $('chatInput').placeholder = t('placeholder');
  if ($('themeLabel')) {
    const isLight = document.documentElement.getAttribute('data-theme') === 'light';
    $('themeLabel').textContent = isLight ? t('dark_mode') : t('light_mode');
  }
  updateAuthModeUI();
}

/* ---------- Sign Up / Sign In Flow ---------- */
function updateAuthModeUI() {
  const isSignup = authMode === 'signup';
  if ($('tabSignup')) $('tabSignup').classList.toggle('active', isSignup);
  if ($('tabLogin')) $('tabLogin').classList.toggle('active', !isSignup);
  if ($('authNameWrap')) $('authNameWrap').classList.toggle('hidden', !isSignup);
  if ($('authPassHint')) $('authPassHint').classList.toggle('hidden', !isSignup);
  if ($('authName')) $('authName').required = isSignup;
  if ($('authSubmitBtn')) $('authSubmitBtn').textContent = isSignup ? t('auth_signup') : t('auth_login');
  if ($('authSwitchBtn')) $('authSwitchBtn').textContent = isSignup ? t('auth_switch_login') : t('auth_switch_signup');
  if ($('authPassword')) $('authPassword').autocomplete = isSignup ? 'new-password' : 'current-password';
}

function showAuthOverlay(mode = 'signup') {
  authMode = mode;
  updateAuthModeUI();
  if ($('authError')) $('authError').classList.add('hidden');
  if ($('authOverlay')) $('authOverlay').classList.remove('hidden');
}

function hideAuthOverlay() {
  if ($('authOverlay')) $('authOverlay').classList.add('hidden');
}

function setSidebarUser(user) {
  if (user) {
    $('sidebarUser')?.classList.remove('hidden');
    $('openAuthBtn')?.classList.add('hidden');
    if ($('userNameLabel')) $('userNameLabel').textContent = user.name || 'User';
    if ($('userEmailLabel')) $('userEmailLabel').textContent = user.email || '';
    if ($('userAvatarDot')) $('userAvatarDot').textContent = (user.name || 'U').trim().charAt(0).toUpperCase();
  } else {
    $('sidebarUser')?.classList.add('hidden');
    $('openAuthBtn')?.classList.remove('hidden');
  }
}

async function initAuth() {
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) {
    try {
      const res = await fetch('/api/auth/me', { headers: { Authorization: `Bearer ${token}` } });
      if (res.ok) {
        const data = await res.json();
        setSidebarUser(data.user);
        hideAuthOverlay();
        return;
      }
      localStorage.removeItem(TOKEN_KEY);
    } catch (_) {}
  }
  if (localStorage.getItem(GUEST_KEY) === '1') {
    setSidebarUser(null);
    hideAuthOverlay();
  } else {
    setSidebarUser(null);
    showAuthOverlay('signup');
  }
}

$('tabSignup')?.addEventListener('click', () => { authMode = 'signup'; updateAuthModeUI(); });
$('tabLogin')?.addEventListener('click', () => { authMode = 'login'; updateAuthModeUI(); });
$('authSwitchBtn')?.addEventListener('click', () => { authMode = authMode === 'signup' ? 'login' : 'signup'; updateAuthModeUI(); });
$('openAuthBtn')?.addEventListener('click', () => showAuthOverlay('login'));
$('authGuestBtn')?.addEventListener('click', () => {
  localStorage.setItem(GUEST_KEY, '1');
  hideAuthOverlay();
});

$('signOutBtn')?.addEventListener('click', async () => {
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) {
    try { await fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${token}` } }); } catch (_) {}
  }
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(GUEST_KEY);
  setSidebarUser(null);
  showAuthOverlay('login');
});

$('authForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const errEl = $('authError');
  errEl.classList.add('hidden');
  const btn = $('authSubmitBtn');
  btn.disabled = true;
  try {
    const endpoint = authMode === 'signup' ? '/api/auth/signup' : '/api/auth/login';
    const payload = authMode === 'signup'
      ? { name: $('authName').value.trim(), email: $('authEmail').value.trim(), password: $('authPassword').value }
      : { email: $('authEmail').value.trim(), password: $('authPassword').value };
    const res = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Authentication failed.');
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.removeItem(GUEST_KEY);
    setSidebarUser(data.user);
    hideAuthOverlay();
    showToast(`Welcome, ${data.user.name}!`, 'Your preferences are saved.');
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove('hidden');
  } finally {
    btn.disabled = false;
  }
});

populateLanguageSelects();
applyLanguage(currentLang);
initAuth();
