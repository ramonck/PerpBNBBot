'use strict';
// PerpBNBBot project page. hero.json holds BNB/USD prices and the bot's EMA side for the
// hero animation; it carries no trading results. Text is inserted with textContent only.

const SVGNS = 'http://www.w3.org/2000/svg';
const LOCALES = { en: 'en-US', pt: 'pt-BR', es: 'es-ES' };
const T = {
  en: {
    'nav.github': 'View on GitHub', 'hero.eyebrow': 'Open source · Python · BNB Chain',
    'hero.title': 'Trend-following on the BNB/USD perpetual, on autopilot.',
    'hero.lede': 'PerpBNBBot reads closed 15-minute candles, follows an EMA trend rule, opens with a native stop already attached and flips sides only after the previous close is verified on chain.',
    'hero.cta': 'Get the code', 'hero.cta2': 'How it works', 'legend.long': 'EMA long', 'legend.short': 'EMA short',
    'hero.period': 'BNB/USD · {a} – {b}',
    'how.title': 'How it works',
    'how.1.t': 'Read the trend', 'how.1.d': '500 closed 15-min candles, Heikin-Ashi EMA bands with a slope filter and 1h confirmation.',
    'how.2.t': 'Enter protected', 'how.2.d': 'Each entry carries a native KiloEx stop at 1%, so the exit lives on chain, not on the server.',
    'how.3.t': 'Flip safely', 'how.3.d': 'On an opposite signal it closes, verifies the payout on chain, cancels the old stop, re-checks the signal and only then opens the other side.',
    'how.4.t': 'Report everything', 'how.4.d': 'A daily page in three languages shows trades, signals, unrealized P&L, fees and gas, with a one-click refresh.',
    'feat.title': 'Built to be trusted',
    'feat.1.t': 'Native stop on every entry', 'feat.1.d': 'The stop order is created in the same transaction as the entry.',
    'feat.2.t': 'Verified settlement', 'feat.2.d': 'A close only counts with a single USDT payout proven by the receipt; otherwise no P&L is shown.',
    'feat.3.t': 'Automatic gas', 'feat.3.d': 'While flat, it tops up BNB from USDT with exact approvals and an oracle price check.',
    'feat.4.t': 'Grows with the account', 'feat.4.d': 'Optional dynamic margin: a share of free USDT per entry, never below your minimum.',
    'feat.5.t': 'Transparent costs', 'feat.5.d': 'Opening fees and on-chain gas are recorded per transaction and summed per week.',
    'feat.6.t': 'Keys stay local', 'feat.6.d': 'Encrypted keystore via systemd credentials; no LLM, no browser, no third-party wallet service.',
    'disc.title': 'Know the risks',
    'disc.body': "Trading perpetual futures with leverage can lose your whole margin, and a stop does not cap the loss when price gaps. A trend-following rule loses in sideways markets and no strategy wins every trade. Run it in --check mode first, start with an amount you can afford to lose, and read the code: it is open source so you can verify exactly what it does. Not financial advice.",
    'foot.risk': 'Trading perpetuals can lose your margin. Not financial advice.',
  },
  pt: {
    'nav.github': 'Ver no GitHub', 'hero.eyebrow': 'Código aberto · Python · BNB Chain',
    'hero.title': 'Seguidor de tendência no perpétuo BNB/USD, no piloto automático.',
    'hero.lede': 'O PerpBNBBot lê velas fechadas de 15 minutos, segue uma regra de tendência EMA, abre já com stop nativo e só vira de lado depois que o fechamento anterior é verificado na rede.',
    'hero.cta': 'Pegar o código', 'hero.cta2': 'Como funciona', 'legend.long': 'EMA long', 'legend.short': 'EMA short',
    'hero.period': 'BNB/USD · {a} – {b}',
    'how.title': 'Como funciona',
    'how.1.t': 'Lê a tendência', 'how.1.d': '500 velas fechadas de 15 min, bandas EMA em Heikin-Ashi com filtro de inclinação e confirmação de 1h.',
    'how.2.t': 'Entra protegido', 'how.2.d': 'Cada entrada leva um stop nativo da KiloEx a 1%, então a saída fica na rede, não no servidor.',
    'how.3.t': 'Vira com segurança', 'how.3.d': 'Num sinal oposto ele fecha, verifica o pagamento na rede, cancela o stop antigo, confere o sinal de novo e só então abre o outro lado.',
    'how.4.t': 'Mostra tudo', 'how.4.d': 'Uma página diária em três idiomas mostra trades, sinais, P&L não realizado, taxas e gas, com atualização em um clique.',
    'feat.title': 'Feito para dar confiança',
    'feat.1.t': 'Stop nativo em toda entrada', 'feat.1.d': 'A ordem de stop é criada na mesma transação da entrada.',
    'feat.2.t': 'Liquidação verificada', 'feat.2.d': 'Um fechamento só conta com um único pagamento em USDT provado pelo recibo; senão nenhum P&L é exibido.',
    'feat.3.t': 'Gas automático', 'feat.3.d': 'Sem posição, ele recarrega BNB com USDT usando aprovação exata e checagem de preço pelo oráculo.',
    'feat.4.t': 'Cresce com a conta', 'feat.4.d': 'Margem dinâmica opcional: uma fatia do USDT livre por entrada, nunca abaixo do seu mínimo.',
    'feat.5.t': 'Custos transparentes', 'feat.5.d': 'Taxas de abertura e gas na rede são registrados por transação e somados por semana.',
    'feat.6.t': 'Chaves ficam locais', 'feat.6.d': 'Keystore criptografado via credenciais do systemd; sem LLM, sem navegador, sem serviço de carteira de terceiros.',
    'disc.title': 'Conheça os riscos',
    'disc.body': "Operar futuros perpétuos com alavancagem pode fazer você perder toda a margem, e o stop não limita a perda quando o preço salta. Uma regra de seguir tendência perde em mercado lateral, e nenhuma estratégia ganha em todos os trades. Rode primeiro no modo --check, comece com um valor que você aceita perder e leia o código: ele é aberto justamente para você verificar exatamente o que faz. Não é recomendação de investimento.",
    'foot.risk': 'Operar perpétuos pode fazer você perder a margem. Não é recomendação de investimento.',
  },
  es: {
    'nav.github': 'Ver en GitHub', 'hero.eyebrow': 'Código abierto · Python · BNB Chain',
    'hero.title': 'Seguimiento de tendencia en el perpetuo BNB/USD, en piloto automático.',
    'hero.lede': 'PerpBNBBot lee velas cerradas de 15 minutos, sigue una regla de tendencia EMA, abre con el stop nativo ya incluido y solo cambia de lado después de verificar en la red el cierre anterior.',
    'hero.cta': 'Obtener el código', 'hero.cta2': 'Cómo funciona', 'legend.long': 'EMA long', 'legend.short': 'EMA short',
    'hero.period': 'BNB/USD · {a} – {b}',
    'how.title': 'Cómo funciona',
    'how.1.t': 'Lee la tendencia', 'how.1.d': '500 velas cerradas de 15 min, bandas EMA en Heikin-Ashi con filtro de pendiente y confirmación de 1h.',
    'how.2.t': 'Entra protegido', 'how.2.d': 'Cada entrada lleva un stop nativo de KiloEx al 1%, así la salida vive en la red, no en el servidor.',
    'how.3.t': 'Gira con seguridad', 'how.3.d': 'Ante una señal opuesta cierra, verifica el pago en la red, cancela el stop anterior, revisa la señal de nuevo y solo entonces abre el otro lado.',
    'how.4.t': 'Lo muestra todo', 'how.4.d': 'Una página diaria en tres idiomas muestra operaciones, señales, P&L no realizado, comisiones y gas, con actualización en un clic.',
    'feat.title': 'Hecho para generar confianza',
    'feat.1.t': 'Stop nativo en cada entrada', 'feat.1.d': 'La orden de stop se crea en la misma transacción que la entrada.',
    'feat.2.t': 'Liquidación verificada', 'feat.2.d': 'Un cierre solo cuenta con un único pago en USDT probado por el recibo; si no, no se muestra P&L.',
    'feat.3.t': 'Gas automático', 'feat.3.d': 'Sin posición, recarga BNB con USDT usando aprobaciones exactas y control de precio con el oráculo.',
    'feat.4.t': 'Crece con la cuenta', 'feat.4.d': 'Margen dinámico opcional: una parte del USDT libre por entrada, nunca por debajo de tu mínimo.',
    'feat.5.t': 'Costos transparentes', 'feat.5.d': 'Las comisiones de apertura y el gas en la red se registran por transacción y se suman por semana.',
    'feat.6.t': 'Las claves quedan en local', 'feat.6.d': 'Keystore cifrado con credenciales de systemd; sin LLM, sin navegador, sin servicios de billetera de terceros.',
    'disc.title': 'Conoce los riesgos',
    'disc.body': "Operar futuros perpetuos con apalancamiento puede hacerte perder todo el margen, y el stop no limita la pérdida cuando el precio salta. Una regla de seguir la tendencia pierde en mercados laterales, y ninguna estrategia gana en todas las operaciones. Ejecútalo primero en modo --check, empieza con una cantidad que puedas permitirte perder y lee el código: es abierto precisamente para que verifiques exactamente lo que hace. No es asesoramiento financiero.",
    'foot.risk': 'Operar perpetuos puede hacerte perder el margen. No es asesoramiento financiero.',
  },
};

const $ = (id) => document.getElementById(id);
let lang = 'en';
try { lang = localStorage.getItem('perpbnbbot.site.lang') || ''; } catch (e) { lang = ''; }
if (!T[lang]) lang = T[(navigator.language || 'en').slice(0, 2)] ? (navigator.language || 'en').slice(0, 2) : 'en';
let data = null;

function t(key, vars = {}) {
  return (T[lang][key] ?? T.en[key] ?? key).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
}
function num(v, places = 2, sign = false) {
  const s = Math.abs(v).toLocaleString(LOCALES[lang], { minimumFractionDigits: places, maximumFractionDigits: places });
  return (sign ? (v > 0 ? '+' : v < 0 ? '−' : '') : (v < 0 ? '−' : '')) + s;
}
const day = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString(LOCALES[lang], { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' });
function svg(tag, attrs = {}) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
}
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---------- hero animation: the real BNB price over the period, EMA side bands, entries ----------
let heroTimer = null;
function hero() {
  const root = $('hero-svg');
  root.replaceChildren();
  cancelAnimationFrame(heroTimer);
  const pts = data.bnb_curve;
  const W = 640, H = 360, L = 44, R = 10, T0 = 12, B = 26;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  let lo = Math.min(...pts.map((p) => p.price)), hi = Math.max(...pts.map((p) => p.price));
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  const x = (ms) => L + ((ms - t0) / (t1 - t0)) * (W - L - R);
  const y = (v) => T0 + ((hi - v) / (hi - lo)) * (H - T0 - B);
  const bands = [];
  let run = null;
  const flush = () => { if (run && run.side) bands.push(run); };
  for (const p of pts) {
    if (run && run.side === p.side) run.to = p.t; else { flush(); run = { side: p.side, from: p.t, to: p.t }; }
  }
  flush();
  const bandNodes = bands.map((b) => {
    const n = svg('rect', { class: `h-band ${b.side > 0 ? 'long' : 'short'}`, x: x(b.from).toFixed(1), y: T0,
      width: Math.max(x(b.to) - x(b.from), 1.5).toFixed(1), height: H - T0 - B });
    root.append(n);
    return [b.from, n];
  });
  const tick = [5, 10, 20, 25, 50, 100].find((s) => (hi - lo) / s <= 5) || 100;
  for (let v = Math.ceil(lo / tick) * tick; v < hi; v += tick) {
    root.append(svg('line', { class: 'h-grid', x1: L, x2: W - R, y1: y(v).toFixed(1), y2: y(v).toFixed(1) }));
    const lab = svg('text', { class: 'h-axis', x: L - 6, y: (y(v) + 4).toFixed(1), 'text-anchor': 'end' });
    lab.textContent = num(v, 0);
    root.append(lab);
  }
  const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.price).toFixed(1)}`).join(' ');
  const line = svg('path', { class: 'h-line', d });
  root.append(line);
  const priceAt = (ms) => {
    let best = pts[0];
    for (const p of pts) if (Math.abs(p.t - ms) < Math.abs(best.t - ms)) best = p;
    return best.price;
  };
  // An entry marker at the start of each EMA side run (where the bot opened).
  const marks = bands.map((b) => {
    const px = x(b.from), py = y(priceAt(b.from));
    const pts3 = b.side > 0 ? [[px, py - 7], [px - 6, py + 4], [px + 6, py + 4]] : [[px, py + 7], [px - 6, py - 4], [px + 6, py - 4]];
    const n = svg('polygon', { class: `h-mark ${b.side > 0 ? 'long' : 'short'}`, points: pts3.map((q) => q.map((v) => v.toFixed(1)).join(',')).join(' ') });
    root.append(n);
    return [b.from, n];
  });
  const head = svg('circle', { class: 'h-head', r: 4, cx: x(pts[0].t), cy: y(pts[0].price) });
  const pulse = svg('circle', { class: 'h-pulse', r: 4, cx: x(pts[0].t), cy: y(pts[0].price), opacity: 0 });
  root.append(pulse, head);
  const length = line.getTotalLength();
  line.style.strokeDasharray = `${length}`;
  const finish = () => {
    line.style.strokeDashoffset = '0';
    for (const [, n] of bandNodes) n.classList.add('on');
    for (const [, n] of marks) n.classList.add('on');
    const last = pts[pts.length - 1];
    head.setAttribute('cx', x(last.t)); head.setAttribute('cy', y(last.price));
  };
  if (reduced) { finish(); return; }
  const DURATION = 6000, HOLD = 3500;
  let start = null;
  const frame = (now) => {
    if (start === null) start = now;
    const k = Math.min((now - start) / DURATION, 1);
    const eased = 1 - Math.pow(1 - k, 2);
    line.style.strokeDashoffset = `${length * (1 - eased)}`;
    const at = line.getPointAtLength(length * eased);
    head.setAttribute('cx', at.x); head.setAttribute('cy', at.y);
    const ms = t0 + ((at.x - L) / (W - L - R)) * (t1 - t0);
    for (const [from, n] of bandNodes) n.classList.toggle('on', from <= ms);
    for (const [from, n] of marks) n.classList.toggle('on', from <= ms);
    const ring = (now / 900) % 1;
    pulse.setAttribute('cx', at.x); pulse.setAttribute('cy', at.y);
    pulse.setAttribute('r', (4 + ring * 12).toFixed(1)); pulse.setAttribute('opacity', (0.8 * (1 - ring)).toFixed(2));
    if (k < 1) heroTimer = requestAnimationFrame(frame);
    else { finish(); pulse.setAttribute('opacity', 0); heroTimer = setTimeout(() => { heroTimer = requestAnimationFrame(hero); }, HOLD); }
  };
  heroTimer = requestAnimationFrame(frame);
}

// ---------- page ----------
function texts() {
  document.documentElement.lang = LOCALES[lang];
  for (const n of document.querySelectorAll('[data-i18n]')) n.textContent = t(n.dataset.i18n);
  for (const b of document.querySelectorAll('.lang button')) b.setAttribute('aria-pressed', String(b.dataset.lang === lang));
  $('disc-body').textContent = t('disc.body');
  if (!data) return;
  const p = data.period, vars = { days: p.days, a: day(p.start), b: day(p.end) };
  $('hero-period').textContent = t('hero.period', vars);
}
function render() { texts(); }

for (const b of document.querySelectorAll('.lang button')) {
  b.addEventListener('click', () => {
    lang = b.dataset.lang;
    try { localStorage.setItem('perpbnbbot.site.lang', lang); } catch (e) { /* ignore */ }
    if (data) render(); else texts();
  });
}
texts();
fetch('hero.json', { cache: 'no-cache' }).then((r) => r.json()).then((json) => {
  data = json;
  render();
  hero();
}).catch(() => { /* the page works without the animation */ });
