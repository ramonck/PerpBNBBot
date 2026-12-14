'use strict';
// perpbnbbot daily report: a static page that renders summary.json and day/YYYY-MM-DD.json.
// Data is only ever inserted as text (textContent / SVG attributes), never as HTML.

const SVGNS = 'http://www.w3.org/2000/svg';
const WEEKDAYS = ['domingo', 'segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado'];
const MONTHS = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
  'setembro', 'outubro', 'novembro', 'dezembro'];
const SIDE = { '1': 'LONG', '-1': 'SHORT' };
const ACTIONS = {
  'AL': 'abrir LONG', 'AS': 'abrir SHORT', 'FS / AL': 'fechar SHORT e abrir LONG',
  'FL / AS': 'fechar LONG e abrir SHORT', 'FS': 'fechar SHORT (entrada LONG adiada)',
  'FL': 'fechar LONG (entrada SHORT adiada)',
};
const STEPS = {
  'open': 'Ordem de abertura', 'close': 'Ordem de fechamento enviada', 'cancel_stop': 'Cancelamento do stop nativo',
  'gas_approve': 'Aprovação de USDT para o top-up', 'gas_swap': 'Top-up de gas', 'revoke_gas_allowance': 'Revogação da aprovação',
  'approve': 'Aprovação de USDT', 'swap': 'Troca BNB → USDT',
};
const TZ = 'America/Sao_Paulo';
// " · rede 0,00012 BNB (≈ 0,05 USD)" for an event whose on-chain cost is known.
function network(e) {
  if (e.net_bnb === null || e.net_bnb === undefined) return '';
  return ` · rede ${num(e.net_bnb, 5)} BNB` + (e.net_usd ? ` (≈ ${num(e.net_usd)} USD)` : '');
}
const $ = (id) => document.getElementById(id);
let summary = null;

// ---------- helpers ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v; else if (v !== undefined && v !== null) node.setAttribute(k, v);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}
function num(value, places = 2, sign = false) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  const text = Math.abs(value).toLocaleString('pt-BR', { minimumFractionDigits: places, maximumFractionDigits: places });
  if (sign) return (value > 0 ? '+' : value < 0 ? '−' : '') + text;
  return (value < 0 ? '−' : '') + text;
}
const tone = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : 'flat');
const hm = (date) => date.toLocaleTimeString('pt-BR', { timeZone: TZ, hour: '2-digit', minute: '2-digit' });
// A São Paulo calendar day as a [start, end) pair of epoch ms (no DST in Brazil since 2019: UTC−3).
function dayRange(day) {
  const start = Date.parse(`${day}T00:00:00-03:00`);
  return [start, start + 86400000];
}
function dayTitle(day) {
  const [y, m, d] = day.split('-').map(Number);
  const wd = new Date(Date.UTC(y, m - 1, d, 12)).getUTCDay();
  return `${WEEKDAYS[wd]}, ${d} de ${MONTHS[m - 1]} de ${y}`;
}
const short = (day) => `${day.slice(8, 10)}/${day.slice(5, 7)}`;
function txLink(tx) {
  if (!tx || !/^0x[0-9a-fA-F]{64}$/.test(tx)) return null;
  return el('a', { class: 'tx', href: `https://bscscan.com/tx/${tx}`, rel: 'noreferrer', target: '_blank' }, tx.slice(0, 10) + '…');
}
const tip = $('tip');
function showTip(text, event) {
  tip.textContent = text;
  tip.hidden = false;
  const x = Math.min(event.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = `${x}px`;
  tip.style.top = `${event.clientY + 14}px`;
}
const hideTip = () => { tip.hidden = true; };

async function getJSON(path) {
  const response = await fetch(path, { cache: 'no-store' });
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

// ---------- tiles ----------
function tile(label, value, unit, detail, cls = '') {
  const v = el('div', { class: `v ${cls}` }, value);
  if (unit) v.append(' ', el('small', {}, unit));
  return el('div', { class: 'tile' }, el('div', { class: 'k' }, label), v, el('div', { class: 'd' }, ...[].concat(detail)));
}

function renderTiles(row, isToday) {
  const box = $('tiles');
  box.replaceChildren();
  const now = summary.now;
  const p = isToday && now ? now.position : null;
  if (isToday && now) {
    if (p) {
      box.append(tile('Posição aberta agora', p.long ? 'LONG' : 'SHORT', `${num(p.margin)} USDT · ${p.leverage}x`,
        `entrada ${num(p.entry)} · agora ${num(now.price)}` + (now.stop ? ` · stop ${num(now.stop)}` : ''),
        p.long ? 'long-t' : 'short-t'));
      const shown = now.estimate ?? now.unrealized;
      const detail = [`pelo preço: ${num(now.unrealized, 2, true)} USDT (${num(100 * now.unrealized / p.margin, 1, true)}% da margem)`];
      if (now.estimate !== null && now.estimate !== undefined) {
        detail.push(el('br'), `menos taxas de abertura e fechamento: −${num(2 * now.open_fee)} USDT`);
      }
      box.append(tile('P&L não realizado (estimado)', num(shown, 2, true), 'USDT', detail, tone(shown)));
    } else {
      box.append(tile('Posição aberta agora', 'Nenhuma', '', 'carteira sem posição BNB na KiloEx'));
    }
  }
  const closes = `${row.closes} fechamento(s) verificado(s)` + (row.unverified ? ` · ${row.unverified} não verificado(s)` : '');
  const open = p ? (now.estimate ?? now.unrealized) : null;
  const costDetail = [`${num(row.net_bnb, 5)} BNB em ${row.txs} transação(ões)`];
  if (row.fees) costDetail.push(el('br'), `taxas de abertura: ${num(row.fees)} USDT (já no resultado)`);
  if (row.gas) costDetail.push(el('br'), `${row.gas} top-up(s): ${num(row.gas_usdt)} USDT → BNB`);
  if (row.costs_partial) costDetail.push(el('br'), 'parcial: antes do registro completo de custos');
  box.append(
    tile('Resultado realizado no dia', num(row.pnl, 2, true), 'USDT', closes, tone(row.pnl)),
    tile('Acumulado até este dia', num(row.cumulative, 2, true), 'USDT',
      open === null ? 'soma dos fechamentos verificados'
        : ['soma dos fechamentos verificados', el('br'), 'com a posição aberta: ',
          el('span', { class: tone(row.cumulative + open) }, `${num(row.cumulative + open, 2, true)} USDT`)],
      tone(row.cumulative)),
    tile('Custo de rede no dia', row.net_usd ? `−${num(row.net_usd)}` : num(0), 'USD', costDetail),
    tile('Sinais EMA', String(row.flips), '',
      row.has_signals ? `lado no fim do dia: ${SIDE[row.end_side] || '—'}` : 'sem sinais arquivados'));
}

function renderNow(isToday) {
  const card = $('now');
  const now = summary.now;
  card.hidden = !(isToday && now);
  if (card.hidden) return;
  const parts = [el('b', {}, now.phase || ''), `Saldo USDT: ${num(now.usdt)}`, `EMA agora: ${SIDE[now.trend] || '—'}`,
    now.margin_pct
      ? `Margem: ${num(now.margin_pct, 0)}% do USDT livre, mínimo ${num(now.margin)} USDT · ${now.leverage}x`
        + (now.next_margin ? ` · próxima entrada: ${num(now.next_margin)} USDT` : '')
      : `Configuração: ${num(now.margin)} USDT · ${now.leverage}x`];
  if (now.error) parts.push(el('span', { class: 'neg' }, `Atenção: ${now.error}`));
  if (now.updated) parts.push(`Atualizado pelo bot às ${hm(new Date(now.updated))}`);
  const body = $('now-body');
  body.replaceChildren();
  parts.forEach((p, i) => { if (i) body.append(' · '); body.append(p); });
}

// ---------- price chart ----------
function renderPrice(day, data) {
  const wrap = $('price');
  wrap.replaceChildren();
  const candles = data.candles || [];
  if (candles.length < 2) {
    wrap.append(el('p', { class: 'empty' }, 'Sem velas de 15 min arquivadas para este dia.'));
    return;
  }
  const [start, end] = dayRange(day);
  const W = 920, H = 300, L = 58, R = 14, T = 14, B = 30;
  const marks = (data.events || []).filter((e) => (e.kind === 'open' || e.kind === 'close') && e.price);
  const prices = candles.flatMap((c) => [c.close]).concat(marks.map((e) => e.price));
  let lo = Math.min(...prices), hi = Math.max(...prices);
  const pad = Math.max((hi - lo) * 0.08, 0.5);
  lo -= pad; hi += pad;
  const x = (ms) => L + ((ms - start) / (end - start)) * (W - L - R);
  const y = (p) => T + ((hi - p) / (hi - lo)) * (H - T - B);
  const step = (W - L - R) / 96;
  const root = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img',
    'aria-label': 'Preço BNB em velas de 15 minutos com o lado do sinal EMA' });
  // EMA side bands: merge consecutive candles with the same side
  let run = null;
  const flush = () => {
    if (run && run.side) root.append(svg('rect', { class: `band ${run.side === 1 ? 'long' : 'short'}`,
      x: (x(run.from) - step).toFixed(1), y: T, width: (x(run.to) - x(run.from) + step).toFixed(1), height: H - T - B }));
  };
  for (const c of candles) {
    if (run && run.side === c.side) run.to = c.t; else { flush(); run = { side: c.side, from: c.t, to: c.t }; }
  }
  flush();
  // grid
  const span = hi - lo;
  const tick = [0.5, 1, 2, 2.5, 5, 10, 20, 25, 50, 100].find((t) => span / t <= 6) || 100;
  for (let v = Math.ceil(lo / tick) * tick; v < hi; v += tick) {
    root.append(svg('line', { class: 'grid', x1: L, x2: W - R, y1: y(v).toFixed(1), y2: y(v).toFixed(1) }));
    const label = svg('text', { class: 'axis', x: L - 8, y: (y(v) + 4).toFixed(1), 'text-anchor': 'end' });
    label.textContent = num(v, tick < 1 ? 1 : 0);
    root.append(label);
  }
  for (let h = 0; h <= 24; h += 3) {
    const label = svg('text', { class: 'axis', x: x(start + h * 3600000).toFixed(1), y: H - 10, 'text-anchor': 'middle' });
    label.textContent = `${String(h).padStart(2, '0')}h`;
    root.append(label);
  }
  root.append(svg('path', { class: 'price',
    d: candles.map((c, i) => `${i ? 'L' : 'M'}${x(c.t).toFixed(1)},${y(c.close).toFixed(1)}`).join(' ') }));
  // trade markers
  for (const e of marks) {
    const t = Date.parse(e.t), px = x(t), py = y(e.price);
    let node, text;
    if (e.kind === 'open') {
      const pts = e.long ? [[px, py - 8], [px - 7, py + 5], [px + 7, py + 5]] : [[px, py + 8], [px - 7, py - 5], [px + 7, py - 5]];
      node = svg('polygon', { class: `mark ${e.long ? 'long' : 'short'}`, points: pts.map((p) => p.map((n) => n.toFixed(1)).join(',')).join(' ') });
      text = `${hm(new Date(t))} · abriu ${e.long ? 'LONG' : 'SHORT'} a ${num(e.price)}`;
    } else {
      node = svg('circle', { class: `mark close ${tone(e.pnl)}`, cx: px.toFixed(1), cy: py.toFixed(1), r: 6 });
      text = `${hm(new Date(t))} · fechou a ${num(e.price)} · ${e.reason || ''}` + (e.verified ? ` · ${num(e.pnl, 2, true)} USDT` : '');
    }
    node.addEventListener('mousemove', (ev) => { ev.stopPropagation(); showTip(text, ev); });
    node.addEventListener('mouseleave', hideTip);
    root.append(node);
  }
  // crosshair + tooltip
  const cross = svg('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' });
  const cursor = svg('circle', { class: 'cursor', r: 4, visibility: 'hidden' });
  root.insertBefore(cross, root.querySelector('.mark'));
  root.insertBefore(cursor, root.querySelector('.mark'));
  root.addEventListener('mousemove', (ev) => {
    const box = root.getBoundingClientRect();
    const mx = ((ev.clientX - box.left) / box.width) * W;
    const t = start + ((mx - L) / (W - L - R)) * (end - start);
    let best = candles[0];
    for (const c of candles) if (Math.abs(c.t - t) < Math.abs(best.t - t)) best = c;
    cross.setAttribute('x1', x(best.t)); cross.setAttribute('x2', x(best.t));
    cursor.setAttribute('cx', x(best.t)); cursor.setAttribute('cy', y(best.close));
    cross.setAttribute('visibility', 'visible'); cursor.setAttribute('visibility', 'visible');
    showTip(`${hm(new Date(best.t))} · fechamento ${num(best.close)} · EMA ${SIDE[best.side] || '—'}`
      + (best.action ? ` · sinal: ${ACTIONS[best.action] || best.action}` : ''), ev);
  });
  root.addEventListener('mouseleave', () => {
    cross.setAttribute('visibility', 'hidden'); cursor.setAttribute('visibility', 'hidden'); hideTip();
  });
  wrap.append(root);
}

// ---------- timeline ----------
function renderTimeline(data) {
  const box = $('timeline');
  box.replaceChildren();
  const rows = [];
  for (const c of data.candles || []) {
    if (!c.action) continue;
    const cls = c.action.includes('AL') ? 'long' : c.action.includes('AS') ? 'short' : '';
    rows.push([c.t, [el('span', { class: `chip ${cls}` }, 'Sinal EMA')],
      [`Vela de 15 min fechou: ${ACTIONS[c.action] || c.action} (preço ${num(c.close)})`
        + (c.allow === false ? ' · entrada adiada pelo filtro de reversão' : '')], null]);
  }
  for (const e of data.events || []) {
    const t = Date.parse(e.t);
    if (e.kind === 'open') {
      rows.push([t, [el('span', { class: `chip ${e.long ? 'long' : 'short'}` }, e.long ? 'LONG' : 'SHORT'), el('span', { class: 'chip' }, 'Abertura')],
        [`Margem ${num(e.margin)} USDT · ${e.leverage}x · entrada ${num(e.price)}`
          + (e.fee !== null && e.fee !== undefined ? ` · taxa ${num(e.fee)} USDT` : '') + network(e), txLink(e.tx)], null]);
    } else if (e.kind === 'close') {
      let text = e.reason || 'Fechamento';
      if (e.price) text += ` · saída ${num(e.price)}`;
      text += e.verified ? ` · devolvido ${num(e.credit)} USDT` : ' · pagamento não verificado';
      rows.push([t, [el('span', { class: 'chip' }, 'Fechamento')], [text, txLink(e.tx)],
        e.verified ? el('span', { class: tone(e.pnl) }, num(e.pnl, 2, true)) : '—']);
    } else if (e.kind === 'gas') {
      rows.push([t, [el('span', { class: 'chip' }, 'Top-up de gas')],
        [(e.bnb ? `+${num(e.bnb, 4)} BNB por ${num(e.usdt)} USDT` : 'Troca USDT → BNB') + network(e), txLink(e.tx)], null]);
    } else if (e.kind === 'cost') {
      rows.push([t, [el('span', { class: 'chip' }, 'Rede')],
        [(STEPS[e.step] || e.step || 'Transação') + (e.ok === false ? ' (revertida)' : '') + network(e), txLink(e.tx)], null]);
    }
  }
  if (!rows.length) {
    box.append(el('p', { class: 'empty' }, 'Nenhuma operação, sinal ou top-up neste dia.'));
    return;
  }
  rows.sort((a, b) => b[0] - a[0]);
  const body = el('tbody');
  for (const [t, kind, detail, result] of rows) {
    body.append(el('tr', {}, el('td', { class: 'n' }, hm(new Date(t))), el('td', {}, ...kind),
      el('td', {}, ...detail), el('td', { class: 'n' }, result ?? '')));
  }
  box.append(el('table', {}, el('thead', {}, el('tr', {}, el('th', {}, 'Hora'), el('th', {}, 'Evento'),
    el('th', {}, 'Detalhe'), el('th', { class: 'n' }, 'Resultado (USDT)'))), body));
}

// ---------- P&L bars + history ----------
function renderBars(day) {
  const wrap = $('bars');
  wrap.replaceChildren();
  const days = summary.days.slice(-21);
  const W = 920, H = 170, L = 58, R = 14, T = 16, B = 30;
  const top = Math.max(1, ...days.map((d) => Math.abs(d.pnl)));
  const mid = T + (H - T - B) / 2, scale = (H - T - B) / 2 / top;
  const slot = (W - L - R) / days.length, bw = Math.min(28, slot - 6);
  const root = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Resultado realizado por dia' });
  root.append(svg('line', { class: 'zero', x1: L, x2: W - R, y1: mid, y2: mid }));
  for (const [label, yy] of [['0', mid + 4], [`+${num(top, 1)}`, T + 8], [`−${num(top, 1)}`, H - B]]) {
    const t = svg('text', { class: 'axis', x: L - 8, y: yy, 'text-anchor': 'end' });
    t.textContent = label;
    root.append(t);
  }
  days.forEach((d, i) => {
    const cx = L + slot * i + slot / 2;
    const h = d.pnl === 0 ? 0 : Math.max(Math.abs(d.pnl) * scale, 2);
    const sel = d.day === day ? ' sel' : '';
    root.append(svg('rect', { class: `bar ${tone(d.pnl)}${sel}`, x: (cx - bw / 2).toFixed(1),
      y: (d.pnl > 0 ? mid - h : mid).toFixed(1), width: bw.toFixed(1), height: h.toFixed(1), rx: 3 }));
    if (days.length <= 14 || i % 2 === 0 || sel) {
      const t = svg('text', { class: `axis${sel}`, x: cx.toFixed(1), y: H - 10, 'text-anchor': 'middle' });
      t.textContent = short(d.day);
      root.append(t);
    }
    const hit = svg('rect', { class: 'hitbar', x: (cx - slot / 2 + 1).toFixed(1), y: T, width: (slot - 2).toFixed(1), height: H - T - B });
    const text = `${short(d.day)} · ${num(d.pnl, 2, true)} USDT · ${d.closes} fechamento(s) · ${d.gas} top-up(s)`;
    hit.addEventListener('mousemove', (ev) => showTip(text, ev));
    hit.addEventListener('mouseleave', hideTip);
    hit.addEventListener('click', () => { location.hash = d.day; });
    root.append(hit);
  });
  wrap.append(root);
}

function renderWeeks(day) {
  const body = $('weeks');
  body.replaceChildren();
  const [y, m, d] = day.split('-').map(Number);
  const sel = new Date(Date.UTC(y, m - 1, d));
  sel.setUTCDate(sel.getUTCDate() - ((sel.getUTCDay() + 6) % 7));
  const selStart = sel.toISOString().slice(0, 10);
  for (const w of [...(summary.weeks || [])].reverse()) {
    const [ys, ms, ds] = w.start.split('-').map(Number);
    const end = new Date(Date.UTC(ys, ms - 1, ds + 6)).toISOString().slice(0, 10);
    const label = `${short(w.start)} a ${short(end)}` + (w.start === summary.weeks.at(-1).start ? ' (em andamento)' : '');
    body.append(el('tr', { class: w.start === selStart ? 'sel' : '' },
      el('td', {}, el('a', { href: `#${w.start < summary.days[0].day ? summary.days[0].day : w.start}` }, label),
        w.costs_partial ? el('span', { class: 'hint' }, ' · custos parciais') : null),
      el('td', { class: `n ${tone(w.pnl)}` }, num(w.pnl, 2, true)),
      el('td', { class: 'n' }, num(w.fees)),
      el('td', { class: 'n' }, `${num(w.net_bnb, 5)} BNB`, el('br'), el('span', { class: 'hint' }, `${w.txs} tx`)),
      el('td', { class: 'n' }, w.net_usd ? `−${num(w.net_usd)}` : num(0)),
      el('td', { class: 'n' }, w.gas ? `${w.gas} · ${num(w.gas_usdt)} USDT` : '—'),
      el('td', { class: `n ${tone(w.after_network)}` }, el('b', {}, num(w.after_network, 2, true)))));
  }
}

function renderHistory(day) {
  const body = $('history');
  body.replaceChildren();
  for (const d of [...summary.days].reverse()) {
    body.append(el('tr', { class: d.day === day ? 'sel' : '' },
      el('td', {}, el('a', { href: `#${d.day}` }, `${short(d.day)}/${d.day.slice(0, 4)}`)),
      el('td', { class: `n ${tone(d.pnl)}` }, num(d.pnl, 2, true)),
      el('td', { class: `n ${tone(d.cumulative)}` }, num(d.cumulative, 2, true)),
      el('td', { class: 'n' }, String(d.closes + d.unverified)),
      el('td', { class: 'n' }, d.net_usd ? `−${num(d.net_usd)}` : num(0)),
      el('td', { class: 'n' }, String(d.gas)),
      el('td', { class: 'n' }, String(d.flips)),
      el('td', {}, d.has_signals ? (SIDE[d.end_side] || '—') : '—')));
  }
}

// ---------- page ----------
async function show() {
  const days = summary.days.map((d) => d.day);
  let day = decodeURIComponent(location.hash.slice(1));
  if (!days.includes(day)) day = summary.today;
  const i = days.indexOf(day);
  const isToday = day === summary.today;
  $('title').textContent = dayTitle(day);
  document.title = `perpbnbbot · ${short(day)}/${day.slice(0, 4)}`;
  $('generated').textContent = `Dados de ${new Date(summary.generated).toLocaleString('pt-BR', { timeZone: TZ })} (horário de São Paulo)`
    + (isToday ? ' · dia em andamento' : '');
  for (const [id, target] of [['prev', days[i - 1]], ['next', days[i + 1]], ['today', summary.today]]) {
    $(id).href = target ? `#${target}` : '#';
    $(id).classList.toggle('off', !target || (id === 'today' && isToday));
  }
  $('note').hidden = !summary.note;
  $('note').textContent = summary.note ? `⚠ ${summary.note}` : '';
  renderTiles(summary.days[i], isToday);
  renderNow(isToday);
  renderBars(day);
  renderWeeks(day);
  renderHistory(day);
  let data = { candles: [], events: [] };
  try { data = await getJSON(`day/${day}.json`); } catch (error) { $('note').hidden = false; $('note').textContent = `⚠ ${error.message}`; }
  renderPrice(day, data);
  renderTimeline(data);
}

async function load() {
  try {
    summary = await getJSON('summary.json');
  } catch (error) {
    $('title').textContent = 'Não foi possível carregar os dados';
    $('generated').textContent = error.message;
    return;
  }
  await show();
}

window.addEventListener('hashchange', () => { if (summary) show(); });
load();
setInterval(() => { if (document.visibilityState === 'visible') load(); }, 5 * 60 * 1000);
