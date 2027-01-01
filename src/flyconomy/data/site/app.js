// The frame every page shares, and every page that is not a game. games.js
// holds the games and loads after this. Reads /api/overview and /api/casino.
"use strict";

const $ = id => document.getElementById(id);
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const ms = n => REDUCED ? 1 : n;
const sleep = n => new Promise(done => setTimeout(done, n));
// A season ends in the billions. Numbers are exact up to a trillion, `short` where
// there is no room for that, and `fit` is both: exact, but short on a phone.
const COMPACT = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 3 });
const whole = n => Math.abs(n) >= 1e12 ? COMPACT.format(n) : Math.round(n).toLocaleString("en-US");
const money = n => (n < 0 ? "-$" : "$") + whole(Math.abs(n));
const short = n => Math.abs(n) >= 1e4 ? (n < 0 ? "-$" : "$") + COMPACT.format(Math.abs(n)) : money(n);
const fit = n => html`<span class="full">${money(n)}</span><span class="brief">${short(n)}</span>`;
const plural = (n, one, many = one + "s") => `${whole(n)} ${n === 1 ? one : many}`;
const cap = s => s[0].toUpperCase() + s.slice(1);

// What the last polls said. `busy` counts animations running: nothing is
// redrawn under one, or the wallet would give the result away before the
// wheel stopped. `turn` goes up with every action, so a poll that set off
// before it cannot land after it and put the old balance back.
const S = { overview: null, casino: null, rules: null, history: {}, hours: 24, busy: 0, turn: 0, at: {} };

// ----------------------------------------------------------------- markup
//
// Names come from Discord, so everything put in a page goes through html``,
// which escapes whatever is not itself html``.
const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
class Markup { constructor(text) { this.text = text; } }
const markup = v => v instanceof Markup ? v.text : Array.isArray(v) ? v.map(markup).join("") : v === null || v === undefined || v === false ? "" : String(v).replace(/[&<>"']/g, c => ESCAPES[c]);
const html = (parts, ...values) => new Markup(parts.reduce((out, part, i) => out + markup(values[i - 1]) + part));

// Redraws only what changed, and gives the focus back to the control that had
// it if that control was redrawn. Mark one with data-k to be found again.
function put(node, content) {
  const text = markup(content);
  if (!node || node._drawn === text) return;
  const held = node.contains(document.activeElement) ? document.activeElement.dataset.k : null;
  const shots = [...node.querySelectorAll(".shot")].map(shot => [shot, shot.querySelector("video")?.paused === false]);
  const was = new Map(REDUCED ? [] : [...node.querySelectorAll("[data-f]")].map(n => [n.dataset.f, n.offsetTop]));
  node.innerHTML = node._drawn = text;
  // A picture stays the one it was, so that one on the move carries on.
  for (const [shot, moving] of shots) {
    node.querySelector(`.shot[data-shot="${shot.dataset.shot}"]`)?.replaceWith(shot);
    if (moving) shot.querySelector("video").play().catch(() => {});
  }
  node.querySelectorAll(".shot").forEach(fill);
  // A list keeps its rows: one that moved slides there, and a new one drops in.
  if (was.size) for (const n of node.querySelectorAll("[data-f]")) {
    const top = was.get(n.dataset.f), by = top === undefined ? -20 : top - n.offsetTop;
    if (by) n.animate([{ translate: `0 ${by}px`, opacity: top === undefined ? 0 : 1 }, { translate: "0 0", opacity: 1 }], { duration: 600, easing: "cubic-bezier(.2, .8, .3, 1)" });
  }
  if (held) node.querySelector(`[data-k="${CSS.escape(held)}"]`)?.focus();
}

// ----------------------------------------------------------------- motion
//
// Runs a number from what it said to what it says now.
const COUNTED = {};
function count(id, value, format = money) {
  const node = $(id), key = `${id} ${param ?? ""}`;
  if (!node || node._to === value) return;
  const from = node._shown ?? COUNTED[key] ?? 0, start = performance.now(), time = from ? 800 : 1500;
  COUNTED[key] = node._to = value;
  const step = now => {
    if (node._to !== value) return;
    const t = REDUCED || document.hidden || from === value ? 1 : Math.min(1, Math.max(0, now - start) / time);
    node._shown = t < 1 ? from + (value - from) * (1 - (1 - t) ** 4) : value;
    node.textContent = format(node._shown);
    node.style.setProperty("--n", node.textContent.length);
    if (t < 1) requestAnimationFrame(step);
  };
  step(start);
}
// Moves the lit part of every choice to the one picked.
function slide() {
  for (const box of document.querySelectorAll(".seg, .tabs, .links")) {
    const on = box.querySelector('[aria-pressed="true"], [aria-current]');
    for (const [key, size] of [["x", on?.offsetLeft], ["y", on?.offsetTop], ["w", on?.offsetWidth], ["h", on?.offsetHeight]]) box.style.setProperty(`--${key}`, `${size ?? 0}px`);
    // The first time it is just there, rather than flying in from the corner.
    if (on?.offsetWidth) requestAnimationFrame(() => box.classList.add("slid"));
  }
}
// Light in the city for whatever members have done since the last look.
let heard = null;
function shine() {
  const rows = S.overview.activity, last = heard;
  heard = Math.max(heard ?? 0, ...rows.map(a => a.at));
  if (last === null) return;
  const fresh = rows.filter(a => a.at > last), big = fresh.find(a => ["jackpot", "lottery"].includes(a.kind) || isMe(a.id) && a.kind === "won");
  if (big ?? fresh[0]) CITY.shine((big ?? fresh[0]).id, Boolean(big));
}

// ----------------------------------------------------------------- server
async function api(path, options) {
  const response = await fetch(path, options);
  // The session ran out or the bot restarted: sign in again.
  if (response.status === 401) location.assign("/login");
  const text = await response.text();
  // Refusals are the same sentences Discord sends, so drop Discord's markup.
  if (!response.ok) throw new Error((text || response.statusText).replace(/[`*]/g, ""));
  return JSON.parse(text);
}
async function post(path, body) {
  S.turn++;
  try {
    return await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } finally { S.turn++; }
}

async function poll() {
  const turn = S.turn;
  const [overview, casino] = await Promise.all([api("/api/overview"), api("/api/casino")]);
  if (S.busy || turn !== S.turn) return;
  if (casino.rules) S.rules = casino.rules;
  S.overview = overview;
  timeMe(overview.me);
  shine();
  apply(casino);
}
async function pollCasino() {
  const turn = S.turn, casino = await api("/api/casino");
  if (!S.busy && turn === S.turn) apply(casino);
}

// Takes in a casino response, from a poll or an action, and redraws.
function apply(casino) {
  S.casino = { ...S.casino, ...casino };
  const now = Date.now(), { derby, heist, jackpot, lottery } = S.casino;
  S.at.slots = now + (S.casino.slots_wait ?? 0) * 1000;
  S.at.derby = now + (derby?.seconds_left ?? 0) * 1000;
  S.at.heist = now + (heist?.seconds_left ?? 0) * 1000;
  S.at.jackpot = jackpot?.open ? now + jackpot.seconds_left * 1000 : 0;
  S.at.lottery = (lottery?.draws_at ?? 0) * 1000;
  const account = S.overview?.me.account;
  if (account) { account.wallet = S.casino.wallet; account.bank = S.casino.bank; }
  celebrate(casino.unlocked);
  draw();
}
function timeMe(me) {
  S.at.mine = Date.now() + (me.mine_wait ?? 0) * 1000;
  S.at.beg = Date.now() + (me.beg_wait ?? 0) * 1000;
}
const roundLive = () => ["derby", "heist"].some(k => S.casino?.[k] && S.casino[k].phase !== "over") || S.casino?.jackpot?.open;

const me = () => S.overview.me;
const price = () => S.overview.market.price;
const worth = () => { const a = me().account; return a ? a.wallet + a.bank + a.crypto * price() : 0; };

async function past(hours) {
  const have = S.history[hours];
  if (have && Date.now() - have.at < 60_000) return have.body;
  const body = await api(`/api/history?hours=${hours}`);
  S.history[hours] = { at: Date.now(), body };
  return body;
}

// ---------------------------------------------------------------- telling
let toastTimer = 0;
function toast(text, long = false) {
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), long ? 7000 : 4200);
}
function celebrate(unlocked, after = "") {
  if (unlocked?.length) toast([after, ...unlocked.map(a => `${a.emoji} ${a.name} unlocked. ${a.description}`)].join(" ").trim(), true);
}
function clock(until) {
  const s = Math.max(0, Math.ceil((until - Date.now()) / 1000));
  const d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
  return d ? `${plural(d, "day")} ${h}h` : h ? `${h}h ${m}m` : `${m}:${String(s % 60).padStart(2, "0")}`;
}

// Any button with data-act does that and says how it went.
document.addEventListener("click", async e => {
  const button = e.target.closest("[data-act]");
  if (!button || button.disabled) return;
  button.disabled = true;
  roll(shotIn(button), true, true);
  try { await act(button.dataset.act); }
  catch (error) { toast(error.message); }
  finally { button.disabled = false; draw(); }
});
async function act(action, more = {}) {
  const body = await post("/api/act", { action, ...more });
  S.overview.me = body.me;
  timeMe(body.me);
  if (body.me.account) Object.assign(S.casino, { wallet: body.me.account.wallet, bank: body.me.account.bank });
  toast(body.message);
  celebrate(body.unlocked, body.message);
  draw();
  return body;
}

// ------------------------------------------------------------ small pieces
const COLOURS = ["--brass", "--clay", "--slate", "--moss", "--bone"];
const colourOf = id => COLOURS[[...String(id)].reduce((sum, c) => (sum * 31 + c.charCodeAt(0)) % 997, 7) % COLOURS.length];
// The letter stays underneath, for a member whose picture will not load.
const avatar = (id, name, big = "") => html`<i class="avatar ${big}" style="--c: var(${colourOf(id)})" aria-hidden="true">${[...String(name)][0]?.toUpperCase() ?? "?"}<img src="/avatar/${id}" alt="" onerror="this.remove()"></i>`;
// The pictures are rendered: a still and a clip for each game and section, plus
// a few cut-outs the games play with. They are decoration: the words are beside them.
const VERSION = new URL(document.currentScript.src).search;
const picture = (name, size = "") => `/site/${name}${size}.webp${VERSION}`;
const POINTS = matchMedia("(hover: hover)").matches;
const MOVES = !REDUCED && !navigator.connection?.saveData;
const shot = name => html`<figure class="shot" data-shot="${name}" aria-hidden="true"><img alt="" width="1200" height="750" decoding="sync">${MOVES ? html`<video muted playsinline preload="none"></video>` : ""}</figure>`;
// Gives a picture the smallest file that fills its box. Browsers shrink a big one
// badly, and every edge in it comes out in steps.
function fill(shot) {
  const [img, video] = shot.children, need = (Math.max(shot.clientWidth, shot.clientHeight * 1.6) || 600) * devicePixelRatio;
  const size = need <= 320 ? "-320" : need <= 640 ? "-640" : "", clip = need <= 480 ? "-480" : "", name = shot.dataset.shot;
  if (shot._size === size + clip) return;
  shot._size = size + clip;
  img.src = picture(name, size);
  if (video) video.src = picture(name, clip).replace(".webp", ".mp4");
}
addEventListener("resize", () => document.querySelectorAll(".shot").forEach(fill));
const poster = (to, name, title, sub, live = false, wide = false) => html`<a class="poster ${wide ? "wide-one" : ""}" href="${to}" data-k="poster${to}">${shot(name)}<span><b>${title}</b><small class="${live ? "live" : ""}">${sub}</small></span></a>`;
// A clip is its movement, a pause of HOLD seconds, and the movement backwards. So
// it plays to the pause and waits there, and turning round at any point is a jump
// to the same frame in the other half.
const HOLD = .5;
const turn = video => (video.duration - HOLD) / 2;
function roll(shot, on, again = false) {
  const video = shot?.querySelector("video");
  if (!video || (video.on === on && !again)) return;
  video.on = on;
  const at = video.currentTime;
  if (!on && !at) return video.pause();  // It never got going.
  if (again || video.ended) video.currentTime = 0;
  else if (on ? at > turn(video) + HOLD : at <= turn(video) + HOLD) video.currentTime = video.duration - Math.min(at, on ? at : turn(video));
  video.play().catch(() => {});
}
// These do not bubble, so they are caught on the way down.
const watch = (event, does) => document.addEventListener(event, e => { if (e.target.matches?.(".shot video")) does(e.target); }, true);
// The clip waits for its still, or a page of them would load ahead of the pictures.
if (POINTS && MOVES) document.addEventListener("load", e => { if (e.target.matches?.(".shot img")) e.target.nextElementSibling.preload = "auto"; }, true);
watch("playing", video => video.classList.add("on"));
watch("timeupdate", video => { if (video.on && video.currentTime >= turn(video)) video.pause(); });
watch("ended", video => video.classList.remove("on"));
const FRAMED = ".poster, .offer, .banner";
const shotIn = target => target.closest?.(FRAMED)?.querySelector(".shot");
if (POINTS) {
  document.addEventListener("pointerover", e => roll(shotIn(e.target), true));
  document.addEventListener("pointerout", e => { if (!e.target.closest?.(FRAMED)?.contains(e.relatedTarget)) roll(shotIn(e.target), false); });
} else {
  // Nothing to point with, so it is the picture nearest the middle of the screen.
  let middle = null, waiting = 0;
  const look = () => {
    const far = shot => { const r = shot.getBoundingClientRect(); return Math.abs(r.top + r.height / 2 - innerHeight / 2); };
    const next = [...document.querySelectorAll(".shot")].filter(shot => far(shot) < innerHeight / 3).sort((a, b) => far(a) - far(b))[0];
    if (next !== middle) roll(middle, false);
    roll(middle = next, true);
  };
  addEventListener("scroll", () => { clearTimeout(waiting); waiting = setTimeout(look, 180); }, { passive: true });
}
document.addEventListener("focusin", e => { if (e.target.matches(":focus-visible")) roll(shotIn(e.target), true); });
document.addEventListener("focusout", e => roll(shotIn(e.target), false));
// The top of a page, in the sky: its name, a line about it, and whatever goes opposite.
const hero = (title, about = "", side = "") => put($("hero"), html`<div class="hero"><div><h1>${title}</h1><p id="odds">${about}</p></div>${side}</div>`);
const isMe = id => id === me().id;
const nameOf = (id, name) => isMe(id) ? "You" : name;
const doing = id => { const game = S.overview.playing[id]; return game ? `Playing ${gameName(game)}` : S.overview.titles[id] ?? ""; };
const person = (id, name, sub, value) => html`<li class="${isMe(id) ? "me" : ""}" data-f="${id}"><a href="/profile/${id}">${avatar(id, name)}<span class="name"><b>${nameOf(id, name)}</b>${sub ? html`<small>${sub}</small>` : ""}</span><b>${value}</b></a></li>`;
const people = rows => html`<ul class="people">${rows}</ul>`;
const change = (now, before, format = money) => {
  const d = now - before, share = before > 0 ? ` (${Math.abs(d / before * 100).toFixed(1)}%)` : "";
  return Math.round(d) === 0 ? html`<span>No change</span>` : html`<span class="${d > 0 ? "up" : "down"}">${d > 0 ? "Up" : "Down"} ${format(Math.abs(d))}${share}</span>`;
};

const DEEDS = {
  won: a => html`won ${money(a.amount)} on ${gameName(a.detail)}`,
  lost: a => html`lost ${money(a.amount)} on ${gameName(a.detail)}`,
  robbed: a => html`robbed <b>${a.other}</b> for ${money(a.amount)}`,
  paid: a => html`paid <b>${a.other}</b> ${money(a.amount)}`,
  bought: a => html`bought ${whole(a.amount)} FLX`,
  sold: a => html`sold ${whole(a.amount)} FLX`,
  badge: a => html`earned ${a.detail}`,
  jackpot: a => html`won the jackpot, ${money(a.amount)}`,
  lottery: a => html`won the lottery, ${money(a.amount)}`,
};
const feed = (rows, none) => rows.length
  ? html`<ul class="feed">${rows.map(a => html`<li data-f="${a.at} ${a.id} ${a.kind}"><b>${nameOf(a.id, a.who)}</b> ${DEEDS[a.kind](a)}</li>`)}</ul>`
  : html`<p class="empty">${none}</p>`;
const around = (n = 8) => html`<h2>Around the server</h2>${feed(S.overview.activity.slice(0, n), "Quiet so far. Whatever anyone plays, trades or robs turns up here.")}`;

const RANGES = [[24, "Day", "in the last day"], [168, "Week", "in the last week"], [744, "Month", "in the last month"], [8784, "Season", "this season"]];
const ranges = () => RANGES.map(([h, name]) => html`<button data-hours="${h}" data-k="h${h}" aria-pressed="${S.hours === h}">${name}</button>`);
const rangeBox = html`<div class="tabs" id="ranges" role="group" aria-label="How far back"></div>`;
const rangeWords = () => RANGES.find(r => r[0] === S.hours)[2];
document.addEventListener("click", e => {
  const button = e.target.closest("[data-hours]");
  if (!button) return;
  S.hours = Number(button.dataset.hours);
  draw();
});

// ------------------------------------------------------------------ charts
//
// One chart for every page: a line, or a stack of areas that add up. Point at
// it, or focus it and use the arrow keys, to read any moment.
const when = (seconds, hours) => new Date(seconds * 1000).toLocaleString("en-US", hours <= 24 ? { hour: "numeric", minute: "2-digit" } : hours <= 168 ? { weekday: "short", hour: "numeric" } : { month: "short", day: "numeric" });
function chart(box, { series, label, format = money, height = 200, stacked = false, axis = false, from = null }) {
  if (!box) return;
  const points = series[0]?.points.length ?? 0, width = box.clientWidth;
  if (points < 2) { put(box, html`<div class="none" style="height: ${height}px">The bot keeps a point every hour. The line starts once there are two.</div>`); box._key = null; return; }
  const key = JSON.stringify([width, height, label, points, series.map(s => [s.colour, s.points[0], s.points.at(-1)])]);
  if (box._key === key) return;
  box._key = key;
  const times = series[0].points.map(p => p[0]);
  const values = series.map(s => s.points.map(p => p[1]));
  const tops = stacked ? values.map((_, i) => times.map((_, t) => values.slice(0, i + 1).reduce((sum, v) => sum + v[t], 0))) : values;
  let low = stacked ? 0 : Math.min(...tops.flat(), from ?? Infinity), high = Math.max(...tops.flat(), from ?? -Infinity);
  if (high === low) { high += 1; low -= 1; }
  const foot = axis ? 22 : 0, right = axis ? 62 : 8, left = 0;
  const x = t => left + (times[t] - times[0]) / (times.at(-1) - times[0]) * (width - left - right);
  const y = v => 8 + (1 - (v - low) / (high - low)) * (height - 16 - foot);
  const path = v => v.map((n, t) => `${t ? "L" : "M"}${x(t).toFixed(1)} ${y(n).toFixed(1)}`).join("");
  // Drawn in only when it is a different stretch of time, not on every poll.
  const fresh = box._span !== S.hours, shade = `${box.id}-shade`;
  box._span = S.hours;
  let shapes = "";
  if (axis) for (const n of [low + (high - low) / 3, low + (high - low) * 2 / 3, high]) shapes += `<path d="M0 ${y(n)}H${width - right}" stroke="var(--on)"/><text x="${width}" y="${y(n) + 4}" text-anchor="end">${format === money ? short(n) : format(n)}</text>`;
  if (from !== null) shapes += `<path d="M0 ${y(from)}H${width}" stroke="var(--bar)" stroke-dasharray="2 6"/>`;
  tops.forEach((v, i) => {
    if (!stacked) { shapes += `<defs><linearGradient id="${shade}" x2="0" y2="1"><stop stop-color="${series[i].colour}" stop-opacity=".3"/><stop offset="1" stop-color="${series[i].colour}" stop-opacity="0"/></linearGradient></defs><path class="${fresh ? "shade" : ""}" d="${path(v)}V${height - foot}H0Z" fill="url(#${shade})"/><path class="${fresh ? "trace" : ""}" ${fresh ? 'pathLength="1"' : ""} d="${path(v)}" fill="none" stroke="${series[i].colour}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/><circle class="now" cx="${x(points - 1)}" cy="${y(v.at(-1))}" r="5" fill="${series[i].colour}"/><circle cx="${x(points - 1)}" cy="${y(v.at(-1))}" r="5" fill="${series[i].colour}"/>`; return; }
    const under = i ? tops[i - 1] : v.map(() => 0);
    const back = under.map((n, t) => `L${x(t).toFixed(1)} ${y(n).toFixed(1)}`).reverse().join("");
    shapes = `<path d="${path(v)}${back}Z" fill="${series[i].colour}" stroke="var(--panel)" stroke-width="2"/>` + shapes;
  });
  if (axis) shapes += `<text x="0" y="${height - 4}">${when(times[0], S.hours)}</text><text x="${width - right}" y="${height - 4}" text-anchor="end">now</text>`;
  box._drawn = null;
  box.innerHTML = `<svg viewBox="0 0 ${width} ${height}" height="${height}" tabindex="0" role="img"><title></title>${shapes}<g class="at" hidden></g></svg><div class="tip" hidden></div>`;
  const svg = box.firstChild, tip = box.lastChild, mark = svg.querySelector(".at");
  svg.setAttribute("aria-label", label);
  svg.querySelector("title").remove();
  const show = t => {
    box._at = t;
    tip.hidden = t === null;
    mark.innerHTML = "";
    if (t === null) return;
    mark.removeAttribute("hidden");
    mark.innerHTML = `<path d="M${x(t)} 0V${height - foot}" stroke="var(--bar)"/>` + tops.map((v, i) => `<circle cx="${x(t)}" cy="${y(v[t])}" r="4.5" fill="${series[i].colour}" stroke="var(--panel)" stroke-width="2"/>`).join("");
    tip.innerHTML = markup(html`${series.length > 1 ? [...series].reverse().map(s => html`<span><i class="swatch" style="--c: ${s.colour}"></i>${s.name} <b>${format(s.points[t][1])}</b></span>`) : html`<b>${format(values[0][t])}</b><br>`}${t === points - 1 ? "Now" : when(times[t], S.hours)}`);
    tip.style.left = Math.min(Math.max(0, x(t) - tip.offsetWidth / 2), width - tip.offsetWidth) + "px";
  };
  const nearest = e => {
    const at = (e.clientX - svg.getBoundingClientRect().left) / svg.clientWidth * width;
    let best = 0;
    for (let t = 1; t < points; t++) if (Math.abs(x(t) - at) < Math.abs(x(best) - at)) best = t;
    show(best);
  };
  svg.onpointermove = svg.onpointerdown = nearest;
  svg.onpointerleave = svg.onblur = () => show(null);
  svg.onkeydown = e => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    show(Math.min(points - 1, Math.max(0, (box._at ?? points) + step)));
  };
}
const trend = points => points.at(-1)[1] >= points[0][1] ? "var(--up)" : "var(--down)";
const live = (points, value) => [...points.filter(p => p[1] !== null), [Date.now() / 1000, value]];

// Draws a page's charts once its history is in, if the page is still open.
async function drawHistory(then) {
  const hours = S.hours, name = page;
  try {
    const body = await past(hours);
    if (hours === S.hours && name === page) then(body);
  } catch (error) { toast(error.message); }
}

// -------------------------------------------------------------------- home
const PAGES = {};
PAGES.home = {
  title: "Home",
  mount(main) {
    put(main, html`<div id="notice"></div><div id="hello"></div><div id="round"></div><section class="section"><div class="head"><h2>What's on</h2><a href="/play">All games</a></div><div class="wall" id="wall"></div></section><section class="section" id="earn"></section>`);
  },
  draw() {
    const o = S.overview, c = S.casino, account = me().account;
    put($("notice"), eventNotice());
    if (!account) {
      hero(`Hi ${me().name}`, html`You have no account yet. Opening one puts $1,000 in your bank, and a tower of your own in the city.<span class="row"><button class="primary" data-act="open">Open an account</button></span>`);
    } else {
      if (!$("worth")) {
        put($("hero"), html`<div class="hero"><div><h1 class="worth" id="worth"></h1><p id="worth-change">Your net worth</p><div class="row"><button class="primary" data-cash="deposit">Deposit</button><button data-cash="withdraw">Withdraw</button></div></div></div>`);
        put($("hello"), html`<div class="chart" id="worth-chart"></div>${rangeBox}`);
      }
      count("worth", worth());
      put($("ranges"), ranges());
      drawHistory(body => {
        const points = live(body.members.find(m => m.id === me().id)?.points ?? [], worth());
        put($("worth-change"), html`Your net worth. ${change(worth(), points[0][1])} ${rangeWords()}`);
        chart($("worth-chart"), { label: `Your net worth ${rangeWords()}, now ${money(worth())}`, height: 220, from: points[0][1], series: [{ colour: trend(points), points }] });
      });
    }
    drawRacePanel($("round"));
    const { derby, heist, lottery, jackpot } = c, a = account, t = o.tournament;
    const crew = heist && heist.phase !== "over" ? heist : null, race = derby && derby.phase !== "over" ? derby : null;
    put($("wall"), html`
      ${poster("/play/heist", "heist", "Heist", crew ? crew.phase === "lobby" ? `Crew gathering, ${crew.crew.length} of ${S.rules.heist_crew}` : "A crew is inside" : "Five rooms, one crew. Pick quiet or loud, and when to run", crew, true)}
      ${poster("/play/derby", "derby", "Derby", race ? race.phase === "betting" ? "Betting is open" : "They're running" : "Six runners, one winner", race)}
      ${poster("/play/lottery", "lottery", "Lottery", html`${money(lottery.pot)}${lottery.draws_at ? html`, draws in <span data-clock="lottery"></span>` : ""}`)}
      ${poster("/play/jackpot", "jackpot", "Jackpot", jackpot?.open ? `${money(jackpot.pot)}, ${plural(jackpot.entrants.length, "player")} in` : "One pot, one winner", jackpot?.open)}
      ${poster("/economy#tournament", "hall", "Weekly tournament", t.entrants ? `${money(t.winner_takes)} to the winner${me().in_tournament ? ". You're in" : ""}` : "Nobody in yet this week")}`);
    put($("earn"), a ? html`<h2>Earn</h2><div class="duo">
      <div class="offer">${shot("miner")}<div><h3>Mine</h3><p>${a.miner ? `A ${me().mine_chance}% chance of a coin, once an hour` : "A miner digs for Flyxcoin, once an hour"}</p>${a.miner ? html`<button data-act="mine" data-k="mine" data-ready="mine" data-says="Mine now">Mine now</button>` : html`<button data-act="miner" data-k="miner">Buy a miner for ${money(me().miner_cost ?? 100)}</button>`}</div></div>
      <div class="offer">${shot("coinflip")}<div><h3>Beg</h3><p>A little free money, once a minute</p><button data-act="beg" data-k="beg" data-ready="beg" data-says="Beg">Beg</button></div></div></div>` : "");
  },
  aside(node) {
    const rows = S.overview.leaderboards.net_worth, top = rows.slice(0, 6), mine = rows.slice(6).find(r => isMe(r.id)), badge = me().next_badge;
    put(node, html`<section><h2>Leaderboard</h2>${people([...top, ...(mine ? [mine] : [])].map(r => person(r.id, r.name, doing(r.id), short(r.amount))))}</section>
      <section>${around()}</section>
      ${badge ? html`<section><h2>Next badge</h2><div class="pad"><div class="kv" style="padding: 0"><b>${badge.name}</b><span>${short(badge.progress).replace("$", "")} of ${short(badge.goal).replace("$", "")}</span></div><p>${badge.description}</p><div class="meter"><i style="width: ${badge.progress / badge.goal * 100}%"></i></div></div></section>` : ""}`);
  },
};
function eventNotice() {
  const event = S.overview.event;
  return event ? html`<p class="notice"><b>${event.emoji} ${event.name}</b> until ${when(event.ends, 24)}. ${event.blurb.replace(/[`*]/g, "")}</p>` : "";
}

// ---------------------------------------------------------------- flyxcoin
let trade = "buy";
PAGES.flyxcoin = {
  title: "Flyxcoin",
  mount(main, aside) {
    put($("hero"), html`<div class="hero"><div><h1 class="ticker">Flyxcoin</h1><div class="price" id="price"></div><p id="price-change"></p></div></div>`);
    put(main, html`<div class="chart" id="price-chart"></div>${rangeBox}<section class="section" id="position"></section><section class="section" id="market"></section>`);
    put(aside, html`<section class="ticket"><h2>Trade</h2><div class="seg" role="group" aria-label="Buy or sell"><button data-trade="buy">Buy</button><button data-trade="sell">Sell</button></div>
      <label class="field" style="margin-top: 14px">Coins <input id="coins" type="number" min="1" step="1" inputmode="numeric" value="1"></label>
      <div class="kv">Price<b id="t-price"></b></div><div class="kv line">Total<b id="t-total"></b></div>
      <div class="row"><button id="t-max">Max</button><button class="primary" id="t-go" style="flex: 2"></button></div>
      <p id="t-note" style="margin-top: 12px; font-size: 14px"></p><p class="said" id="t-said" role="status"></p></section><section id="holders"></section>`);
    aside.onclick = async e => {
      const side = e.target.closest("[data-trade]")?.dataset.trade;
      if (side) { trade = side; $("t-said").textContent = ""; this.ticket(); }
      if (e.target.id === "t-max") { $("coins").value = Math.max(1, this.most()); this.ticket(); }
      if (e.target.id !== "t-go" || $("t-go").disabled) return;
      $("t-go").disabled = true;
      try { const body = await act(trade, { coins: Number($("coins").value) }); $("t-said").className = "said"; $("t-said").textContent = body.message; }
      catch (error) { $("t-said").className = "said error"; $("t-said").textContent = error.message; }
      this.ticket();
    };
    $("coins").oninput = () => this.ticket();
  },
  unmount() { $("aside").onclick = null; },
  most() {
    const a = me().account;
    return !a ? 0 : trade === "sell" ? a.crypto : Math.min(me().flx_left, Math.floor(a.bank / price()));
  },
  ticket() {
    const coins = Number($("coins").value), a = me().account, ok = Number.isInteger(coins) && coins > 0;
    for (const b of $("aside").querySelectorAll("[data-trade]")) b.setAttribute("aria-pressed", b.dataset.trade === trade);
    $("t-price").textContent = money(price());
    $("t-total").textContent = ok ? money(coins * price()) : "–";
    $("t-go").textContent = `${cap(trade)} ${ok ? whole(coins) : ""} FLX`;
    $("t-go").disabled = !ok || coins > this.most();
    $("t-note").textContent = !a ? "Open an account on Home first."
      : trade === "sell" ? `Paid into your bank. You hold ${whole(a.crypto)}.`
      : `Paid from your bank, which holds ${money(a.bank)}. ${whole(me().flx_left)} of today's ${whole(me().flx_cap)} left.`;
  },
  draw() {
    const o = S.overview, a = me().account, now = price();
    count("price", now);
    put($("ranges"), ranges());
    drawHistory(body => {
      const points = live(body.prices, now);
      put($("price-change"), html`${change(now, points[0][1])} ${rangeWords()}`);
      chart($("price-chart"), { label: `Flyxcoin price ${rangeWords()}, now ${money(now)}`, height: 300, from: points[0][1], series: [{ colour: trend(points), points }] });
    });
    const made = n => html`<b class="${n ? n > 0 ? "up" : "down" : ""}">${n > 0 ? "+" : ""}${money(n)}</b>`;
    put($("position"), html`<h2>Your position</h2><div class="offer">${shot("flyxcoin")}${a?.crypto ? html`<div class="stats"><div>Coins<b>${whole(a.crypto)}</b></div><div>Worth<b>${money(a.crypto * now)}</b></div><div>Of your net worth<b>${worth() ? Math.round(a.crypto * now / worth() * 100) : 0}%</b></div><div>Buys left today<b>${whole(me().flx_left)}</b></div></div>` : html`<p class="empty">You hold no coins. Buy some, or mine for them.</p>`}</div>
      ${a && (a.crypto || me().flx_realized) ? html`<div class="stats" style="margin-top: 18px">${a.crypto ? html`<div>Average cost<b>${money(me().flx_basis / a.crypto)}</b></div><div>Profit if sold now${made(a.crypto * now - me().flx_basis)}</div>` : ""}<div>Profit from sales${made(me().flx_realized)}</div></div><p style="margin-top: 12px; font-size: 14px">Mined coins cost nothing. Coins sent to you keep what the sender paid.</p>` : ""}`);
    put($("market"), html`<h2>Market</h2><div class="stats"><div>High in 24 hours<b>${money(o.day.high)}</b></div><div>Low in 24 hours<b>${money(o.day.low)}</b></div><div>In circulation<b>${plural(o.circulating, "coin")}</b></div><div>All coins worth<b>${money(o.circulating * now)}</b></div><div>Next price in<b data-clock="tick"></b></div></div>`);
  },
  aside() {
    this.ticket();
    const rows = S.overview.leaderboards.crypto.filter(r => r.amount > 0).slice(0, 8);
    put($("holders"), html`<h2>Top holders</h2>${rows.length ? people(rows.map(r => person(r.id, r.name, "", whole(r.amount)))) : html`<p class="empty">Nobody holds any yet.</p>`}`);
  },
};

// ----------------------------------------------------------------- economy
const PARTS = [["Banks", "var(--banks)", 1], ["Wallets", "var(--wallets)", 2], ["Flyxcoin", "var(--coins)", 3]];
const BOARDS = { net_worth: "Net worth", wallet: "Wallets", crypto: "Flyxcoin" };
let ranked = "net_worth";
PAGES.economy = {
  title: "Economy",
  mount(main) {
    hero("Economy", "Every dollar and coin on the server.");
    put(main, html`<div id="notice"></div>${rangeBox}
      <section class="panel"><div class="head"><div><h2>All money</h2><p id="supply-change"></p></div><b class="big sum" id="supply-total"></b></div><div class="legend" id="supply-legend"></div><div class="chart" id="supply-chart"></div><details><summary>Show as a table</summary><div class="scroll" id="supply-table"></div></details></section>
      <section class="panel"><div class="head"><div><h2>Richest 10%</h2><p id="share-note"></p></div><b class="big sum" id="share"></b></div><div class="chart" id="share-chart"></div></section>
      <section class="panel"><div class="head"><h2>Ranking</h2><div class="tabs" id="boards" role="group" aria-label="Rank by"></div></div><div class="scroll" id="ranking"></div></section>
      <section class="panel" id="tournament"></section>
      <section class="panel" id="bounties"></section>`);
    main.onclick = e => {
      const to = e.target.closest("[data-board]")?.dataset.board;
      if (to) { ranked = to; draw(); }
    };
    if (location.hash) requestAnimationFrame(() => document.getElementById(location.hash.slice(1))?.scrollIntoView());
  },
  unmount() { $("main").onclick = null; },
  draw() {
    const o = S.overview, e = o.economy, total = e.banks + e.wallets + e.coins;
    put($("notice"), eventNotice());
    put($("ranges"), ranges());
    count("supply-total", total);
    put($("supply-legend"), PARTS.map(([name, colour], i) => html`<div><i class="swatch" style="--c: ${colour}"></i>${name}<b>${money([e.banks, e.wallets, e.coins][i])}</b></div>`));
    $("share").textContent = e.top_share.toFixed(1) + "%";
    $("share-note").textContent = `of all money is held by ${e.top_count === 1 ? "one member" : plural(e.top_count, "member")} of ${whole(e.accounts)}.`;
    put($("boards"), Object.entries(BOARDS).map(([key, name]) => html`<button data-board="${key}" data-k="${key}" aria-pressed="${ranked === key}">${name}</button>`));
    drawHistory(body => {
      const rows = [...body.supply, [Date.now() / 1000, e.banks, e.wallets, e.coins]], sum = r => r[1] + r[2] + r[3];
      put($("supply-change"), html`${change(total, sum(rows[0]))} ${rangeWords()}`);
      chart($("supply-chart"), { label: `All money ${rangeWords()}, now ${money(total)}`, height: 240, stacked: true, axis: true, series: PARTS.map(([name, colour, i]) => ({ name, colour, points: rows.map(r => [r[0], r[i]]) })) });
      const few = rows.filter((_, i) => i === rows.length - 1 || i % Math.ceil(rows.length / 10) === 0).reverse();
      put($("supply-table"), html`<table><tr><th>When</th>${PARTS.map(p => html`<th class="num">${p[0]}</th>`)}<th class="num">Total</th></tr>${few.map((r, i) => html`<tr><td>${i ? when(r[0], S.hours) : "Now"}</td>${PARTS.map(p => html`<td class="num">${fit(r[p[2]])}</td>`)}<td class="num"><b>${fit(sum(r))}</b></td></tr>`)}</table>`);
      const share = live(body.concentration.map(r => [r[0], r[1]]), e.top_share);
      chart($("share-chart"), { label: `Share held by the richest tenth ${rangeWords()}, now ${e.top_share.toFixed(1)}%`, height: 160, axis: true, format: v => v.toFixed(1) + "%", series: [{ colour: "var(--banks)", points: share }] });
      this.ranking(body);
    });
    const t = o.tournament;
    put($("tournament"), html`<div class="head"><div><h2>Weekly tournament</h2><p>Winner takes ${money(t.winner_takes)}. Stake ${money(t.min_wagered)} over the week to qualify.</p></div>${me().in_tournament ? html`<b>You're in</b>` : html`<button data-act="tournament" data-k="enter">Enter for ${money(S.rules.tournament_fee)}</button>`}</div>
      ${t.standings.length ? html`<div class="scroll"><table><tr><th>Member</th><th class="num">Staked</th><th class="num">Up or down</th></tr>${t.standings.map(r => html`<tr class="${isMe(r.id) ? "me" : ""}"><td>${memberLink(r)}</td><td class="num">${fit(r.wagered)}${r.qualified ? "" : html`<br><small>not qualified yet</small>`}</td><td class="num"><b>${r.net > 0 ? "+" : ""}${fit(r.net)}</b></td></tr>`)}</table></div>` : html`<p class="empty">Nobody has entered this week.</p>`}
      ${t.last ? html`<p style="margin-top: 14px">${t.last.winner ? html`Last week <b>${t.last.winner}</b> took ${money(t.last.paid)}.` : "Nobody qualified last week."}</p>` : ""}`);
    put($("bounties"), html`<h2>Bounties</h2>${o.bounties.open.length ? html`<p>Rob one of these members and collect what is on them. Post one with <b>/bounty</b> in Discord.</p><div class="scroll"><table>${o.bounties.open.map(r => html`<tr><td>${memberLink(r)}</td><td class="num"><b>${fit(r.amount)}</b></td></tr>`)}</table></div>` : html`<p class="empty">Nobody has a price on them. Post one with <b>/bounty</b> in Discord.</p>`}`);
  },
  ranking(body) {
    const rows = S.overview.leaderboards[ranked], net = ranked === "net_worth";
    const past = new Map(body.members.map(m => [m.id, m.points]));
    put($("ranking"), html`<table><tr><th>Place</th><th>Member</th>${net ? html`<th class="hide-small">${cap(rangeWords())}</th><th class="num hide-small">Change</th>` : ""}<th class="num">${ranked === "crypto" ? "Coins" : "Amount"}</th></tr>${rows.map((r, i) => {
      const points = past.get(r.id), line = points && live(points, r.amount);
      return html`<tr class="${isMe(r.id) ? "me" : ""}"><td>${i + 1}</td><td>${memberLink(r)}</td>${net ? html`<td class="hide-small">${line ? spark(line) : ""}</td><td class="num hide-small">${line ? delta(r.amount - line[0][1]) : ""}</td>` : ""}<td class="num"><b>${ranked === "crypto" ? whole(r.amount) : fit(r.amount)}</b></td></tr>`;
    })}</table>`);
  },
  aside(node) {
    put(node, html`<section><h2>Coming up</h2><div class="pad">${[["tick", "Next price"], ["interest", "Daily interest"], ["lottery", "Lottery draw"], ["tournament", "Tournament ends"]].map(([key, name], i) => html`<div class="kv ${i ? "line" : ""}">${name}<b data-clock="${key}"></b></div>`)}</div></section><section>${around(14)}</section>`);
  },
};
const memberLink = r => html`<a href="/profile/${r.id}">${avatar(r.id, r.name)}<b>${nameOf(r.id, r.name)}</b></a>`;
const delta = d => Math.round(d) === 0 ? "–" : html`<span class="${d > 0 ? "up" : "down"}">${d > 0 ? "+" : ""}${short(Math.abs(d)).replace("$", d > 0 ? "$" : "-$")}</span>`;
function spark(points) {
  const v = points.map(p => p[1]), low = Math.min(...v), high = Math.max(...v), t0 = points[0][0], span = points.at(-1)[0] - t0 || 1;
  const d = points.map((p, i) => `${i ? "L" : "M"}${((p[0] - t0) / span * 96).toFixed(1)} ${(22 - (high > low ? (p[1] - low) / (high - low) : .5) * 18).toFixed(1)}`).join("");
  return new Markup(`<svg width="96" height="26" aria-hidden="true"><path d="${d}" fill="none" stroke="${trend(points)}" stroke-width="2" stroke-linejoin="round"/></svg>`);
}

// ------------------------------------------------------------------- owner
// The server sends none of what this page needs to anyone else.
const RUNS = { bull: "bull run", bear: "bear run", calm: "calm market" };
const EVENTS = { goldrush: "Gold Rush", charity: "Charity Drive", crimewave: "Crime Wave", drop: "Supply Drop" };
let armed = null, ownerSaid = ["", ""];
PAGES.owner = {
  title: "Owner",
  mount(main) { hero("Owner", "Only you can open this page."); main.onclick = ownerClick; },
  unmount() { $("main").onclick = null; armed = null; ownerSaid = ["", ""]; },
  draw() { put($("main"), ownerTools()); },
};
function ownerTools() {
  const { market, mines, event } = S.overview;
  return html`<section class="panel owner"><h2>Steer the market</h2><p>${market.regime === "calm" ? "The market is calm." : `A ${RUNS[market.regime]} is on, with ${plural(market.ticks_left, "tick")} left.`}</p>
      ${armed ? html`<div class="row" style="margin-top: 14px"><button data-k="cancel" data-disarm>Cancel</button><button class="primary" data-k="fire" data-fire>${armed === "calm" ? "Call off the run" : `Start a ${RUNS[armed]}`}</button></div>`
        : html`<div class="row" style="margin-top: 14px">${["bull", "bear", "calm"].map(run => html`<button data-arm="${run}" data-k="${run}" ${new Markup(market.regime === run ? "disabled" : "")}>${cap(RUNS[run])}</button>`)}</div>`}
      <h2 style="margin: 26px 0 8px">Start an event</h2><p>${event ? `${event.name} is on until ${when(event.ends, 24)}.` : "Nothing is on. It goes out in the announcement channel."}</p>
      <div class="row" style="margin-top: 14px">${Object.entries(EVENTS).map(([key, name]) => html`<button data-event="${key}" data-k="${key}">${name}</button>`)}</div>
      <p class="said ${ownerSaid[1]}" role="status">${ownerSaid[0]}</p></section>
    <section class="panel owner"><h2>Live mines boards</h2>${mines.games.length ? html`<div class="boards">${mines.games.map(g => html`<div><b>${g.player}</b><br>${money(g.stake)}, ${g.multiplier.toFixed(2)}x<div class="mini" role="img" aria-label="Mines at ${g.mines.map(t => t + 1).join(", ")}" style="grid-template-columns: repeat(${mines.columns}, 1fr)">${Array.from({ length: mines.tiles }, (_, t) => g.mines.includes(t) ? html`<i class="bad">x</i>` : g.revealed.includes(t) ? html`<i class="ok">${g.revealed.indexOf(t) + 1}</i>` : html`<i></i>`)}</div></div>`)}</div>` : html`<p class="empty">Nobody has a board open.</p>`}</section>`;
}
async function ownerClick(e) {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.arm) { armed = b.dataset.arm; ownerSaid = ["", ""]; return draw(); }
  if ("disarm" in b.dataset) { armed = null; return draw(); }
  const run = "fire" in b.dataset ? post("/api/market", { direction: armed === "calm" ? "neutral" : armed }) : b.dataset.event ? post("/api/event", { event: b.dataset.event }) : null;
  if (!run) return;
  try { ownerSaid = [(await run).message.replace(/[`*]/g, ""), ""]; } catch (error) { ownerSaid = [error.message, "error"]; }
  armed = null;
  await poll().catch(() => {});
  draw();
}

// ------------------------------------------------------------ hall of fame
let hall = null, season = null;
PAGES.hall = {
  title: "Hall of Fame",
  mount(main) {
    hero("Hall of Fame", "Every season ends with the year. Balances start over, and the final standings stay here for good.");
    put(main, html`<div id="hall"></div>`);
    main.onclick = e => { const to = e.target.closest("[data-season]")?.dataset.season; if (to) { season = Number(to); draw(); } };
    hall = null;
    api("/api/hall").then(body => { hall = body.seasons; season = hall[0]?.year ?? null; draw(); }).catch(error => toast(error.message));
  },
  unmount() { $("main").onclick = null; },
  draw() {
    if (!hall || page !== "hall") return;
    const shown = hall.find(s => s.year === season);
    if (!shown) return put($("hall"), html`<section class="panel"><h2>No season has closed yet</h2><p>This one is still being played. Here is who would win it today.</p></section>${podium(S.overview.leaderboards.net_worth)}`);
    put($("hall"), html`<div class="tabs" style="margin-top: 18px" role="group" aria-label="Season">${hall.map(s => html`<button data-season="${s.year}" data-k="s${s.year}" aria-pressed="${s.year === season}">${s.year}</button>`)}</div>
      ${podium(shown.standings)}${shown.standings.length > 3 ? html`<section class="panel"><div class="scroll"><table>${shown.standings.slice(3).map((r, i) => html`<tr class="${isMe(r.id) ? "me" : ""}"><td>${i + 4}</td><td>${memberLink(r)}</td><td class="num"><b>${fit(r.amount)}</b></td></tr>`)}</table></div></section>` : ""}`);
  },
  aside(node) {
    put(node, html`<section><h2>This season so far</h2>${people(S.overview.leaderboards.net_worth.slice(0, 10).map(r => person(r.id, r.name, S.overview.titles[r.id] ?? "", short(r.amount))))}</section>`);
  },
};
const podium = rows => html`<div class="podium">${[[1, "second", "2nd"], [0, "first", "1st"], [2, "third", "3rd"]].map(([i, kind, place]) => rows[i] ? html`<a class="${kind}" href="/profile/${rows[i].id}" style="order: ${{ 0: 2, 1: 1, 2: 3 }[i]}">${avatar(rows[i].id, rows[i].name, i ? "" : "big")}<span class="place">${place}</span><b>${nameOf(rows[i].id, rows[i].name)}</b><span>${short(rows[i].amount)}</span></a>` : html`<span></span>`)}</div>`;

// -------------------------------------------------------------------- shop
const LOOT = 100000; // The wallet the robbery examples are worked out on.
PAGES.shop = {
  title: "Shop",
  mount(main) {
    hero("Shop", "Upgrades are paid for from your bank, bought one level at a time, and last until the season ends.");
    put(main, html`<div id="notice"></div><div id="shop"></div>`);
  },
  draw() {
    const a = me().account, { miners, security } = S.rules, coin = chance => chance / 100 * price();
    put($("notice"), eventNotice());
    put($("shop"), html`${a ? "" : html`<section class="panel"><div class="head"><p>You need an account before you can buy anything.</p><button class="primary" data-act="open">Open an account</button></div></section>`}
      ${shelf("miner", "Miner", miners, "Mine once an hour, from Home or with /mine in Discord. A better miner finds a coin more often.", "chance of a coin",
        (t, below) => `About ${money(coin(t.chance))} each time you mine.${t.level > (a?.miner ?? 0) ? ` Pays for itself after ${plural(Math.ceil(t.cost / coin(t.chance - (below?.chance ?? 0))), "hour")} of mining.` : ""}`)}
      ${shelf("security", "Wallet security", security, `Makes a robbery against you less likely to work. It never pays anything back. The examples assume ${money(LOOT)} in your wallet. Money in the bank can't be robbed at all.`, "of robberies work",
        t => `Each attempt costs you ${money(t.chance / 100 * LOOT / 2)} on average.`)}`);
  },
  aside(node) {
    const a = me().account;
    put(node, html`${a ? html`<section class="ticket"><h2>Your money</h2><div class="kv">Bank<b>${money(a.bank)}</b></div><div class="kv line">Wallet<b>${money(a.wallet)}</b></div><button class="wide" data-cash="deposit" style="margin-top: 8px">Deposit</button></section>` : ""}<section>${around()}</section>`);
  },
};
function shelf(what, name, tiers, about, unit, worth) {
  const a = me().account, have = a?.[what] ?? 0, most = Math.max(...tiers.map(t => t.chance));
  const left = tiers.reduce((sum, t) => sum + (t.level > have ? t.cost : 0), 0);
  // The key names the level, so a held Enter cannot run on and buy the next.
  const deal = t => t.level === have ? html`<b>Your level</b>` : t.level < have ? t.level ? "Owned" : "" : t.level > have + 1 || !a ? money(t.cost)
    : html`<button class="primary" data-act="${what}" data-k="${what}${t.level}" ${new Markup(a.bank < t.cost ? "disabled" : "")}>Buy for ${money(t.cost)}</button>${a.bank < t.cost ? html`<small>${money(t.cost - a.bank)} short</small>` : ""}`;
  return html`<section class="panel shelf"><div class="banner">${shot(what)}<div><h2>${name}</h2><p>${about}</p><b>${left ? `${money(left)} to max out` : "Maxed out"}</b></div></div>
    <ol class="tiers">${tiers.map((t, i) => html`<li class="${t.level === have ? "me" : t.level > have ? "ahead" : ""}"><b>${t.level ? `Level ${t.level}` : "None"}</b><div><span><b>${t.chance}%</b> ${unit}</span><div class="meter"><i style="width: ${t.chance / most * 100}%"></i></div><small>${worth(t, tiers[i - 1])}</small></div><div class="deal">${deal(t)}</div></li>`)}</ol></section>`;
}

// ----------------------------------------------------------------- profile
let profile = null;
PAGES.profile = {
  title: "Profile",
  mount(main, _aside, id) {
    profile = null;
    put(main, html`<div id="who"></div>`);
    this.load(id);
    $("hero").onchange = async e => {
      if (e.target.id !== "title") return;
      try { await act("title", { title: e.target.value || null }); } catch (error) { toast(error.message); }
      this.load(id);
    };
  },
  unmount() { $("hero").onchange = null; },
  async load(id) {
    const path = location.pathname;
    try { profile = await api(`/api/profile${id ? `?id=${encodeURIComponent(id)}` : ""}`); }
    catch (error) { if (path === location.pathname) hero("No profile", `${cap(error.message)}.`); return; }
    if (path === location.pathname) draw();
  },
  draw() {
    const p = profile;
    if (!p) return;
    const a = p.own ? me().account : p.account, id = p.own ? me().id : location.pathname.split("/").pop();
    const earned = p.achievements.filter(b => b.earned_at), ahead = p.achievements.filter(b => !b.earned_at);
    put($("hero"), html`<div class="hero"><div class="who">${avatar(id, p.name, "big")}<span><h1>${p.name}</h1>${p.own && p.titles.length ? html`<label class="titles">Title <select id="title" data-k="title"><option value="">None</option>${p.titles.map(t => html`<option value="${t.key}" ${new Markup(p.title === t.name ? "selected" : "")}>${t.name}</option>`)}</select></label>` : html`<p>${p.title ?? (a ? "No title" : "")}</p>`}</span></div></div>`);
    CITY.scene("page", id);
    put($("who"), html`${a ? html`<div class="stats"><div>Net worth<b>${money(a.wallet + a.bank + a.crypto * price())}</b></div><div>Rank<b>${a.rank} of ${a.accounts}</b></div><div>Wallet<b>${money(a.wallet)}</b></div><div>Bank<b>${money(a.bank)}</b></div><div>Flyxcoin<b>${whole(a.crypto)}</b></div></div>` : html`<p class="section">${p.own ? "You have no account yet. Open one on Home." : ""}</p>`}
      ${a ? html`<div class="stats"><div>Miner<b>Level ${a.miner}</b></div><div>Wallet security<b>Level ${a.security}</b></div><div>Robberies work<b>${a.rob_chance}%</b></div></div>` : ""}
      ${p.own && a ? html`<a class="button" href="/shop">Upgrade in the shop</a>` : ""}
      ${p.trophies.length ? html`<section class="section"><h2>Trophies</h2><div class="badges">${p.trophies.map(t => html`<div class="badge"><span aria-hidden="true">${t.emoji}</span><h3>${t.name}</h3><p>${money(t.net_worth)}, of ${plural(t.accounts, "member")}</p></div>`)}</div></section>` : ""}
      ${p.career ? html`<section class="section"><h2>Career</h2><div class="stats"><div>Bets settled<b>${whole(p.career.plays)}</b></div><div>Total staked<b>${money(p.career.wagered)}</b></div><div>Best multiple<b>${p.career.best_multiple}x</b></div><div>Best single profit<b>${money(p.career.best_profit)}</b></div><div>Robberies<b>${whole(p.career.robberies)}</b></div></div></section>` : ""}
      <section class="section"><h2>Badges, ${p.own ? `${earned.length} of ${p.achievements.length}` : earned.length}</h2>${earned.length ? "" : html`<p class="empty" style="margin-bottom: 14px">None yet.</p>`}<div class="badges">${[...earned.sort((x, y) => x.held_by - y.held_by), ...ahead.sort((x, y) => (x.secret ?? false) - (y.secret ?? false) || y.progress / y.goal - x.progress / x.goal)].map(badge)}</div></section>`);
  },
  aside(node) {
    put(node, html`<section>${around(12)}</section>${profile?.own ? html`<section class="pad"><form method="post" action="/logout"><button class="wide">Sign out</button></form></section>` : ""}`);
  },
};
const badge = b => html`<div class="badge ${b.earned_at ? "" : "locked"}"><span aria-hidden="true">${b.emoji}</span><h3>${b.name}</h3><p>${b.description}</p>${b.earned_at ? html`<small>Held by ${b.held_by}% of badge holders</small>` : b.secret ? "" : html`<div><small>${whole(b.progress)} of ${whole(b.goal)}</small><div class="meter"><i style="width: ${b.progress / b.goal * 100}%"></i></div></div>`}</div>`;

// ----------------------------------------------------------------- cashier
let way = "deposit";
function cashier(to) {
  way = to;
  const a = me().account;
  $("cashier-title").textContent = $("cash-go").textContent = cap(way);
  $("cashier-from").textContent = !a ? "Open an account on Home first." : way === "deposit" ? `Your wallet holds ${money(a.wallet)}. Money in the bank is safe and earns interest.` : `Your bank holds ${money(a.bank)}. A wallet can be robbed.`;
  for (const b of $("cashier").querySelectorAll("[data-way]")) b.setAttribute("aria-pressed", b.dataset.way === way);
}
document.addEventListener("click", e => {
  const to = e.target.closest("[data-cash]")?.dataset.cash;
  if (!to) return;
  $("cash").value = $("cash-said").textContent = "";
  cashier(to);
  $("cashier").showModal();
  $("cash").focus();
});
$("cashier").addEventListener("click", async e => {
  if (e.target === $("cashier")) return $("cashier").close();
  const to = e.target.closest("[data-way]")?.dataset.way;
  if (to) return cashier(to);
  const a = me().account;
  if (e.target.id === "cash-all" && a) $("cash").value = way === "deposit" ? a.wallet : a.bank;
  if (e.target.id !== "cash-go") return;
  const amount = Number($("cash").value), said = $("cash-said");
  if (!Number.isInteger(amount) || amount < 1) { said.className = "said error"; said.textContent = "Enter a whole number of dollars."; return; }
  try {
    apply(await post("/api/casino/bank", { move: way, amount }));
    $("cashier").close();
    toast(`${way === "deposit" ? "Deposited" : "Withdrew"} ${money(amount)}.`);
  } catch (error) { said.className = "said error"; said.textContent = error.message; }
});
$("cash").addEventListener("keydown", e => { if (e.key === "Enter") $("cash-go").click(); });

// ------------------------------------------------------------- finding pages
let page = null, param = null;
function route() {
  const [, first, second] = location.pathname.split("/");
  if (first === "play") return GAMES[second] ? ["play", second] : ["games", null];
  if (first === "profile") return ["profile", second ?? null];
  if (first === "owner" && !S.overview.viewer.admin) return ["home", null];
  return [PAGES[first] && first !== "home" ? first : "home", null];
}
// Changes page under a crossfade where the browser has one.
function visit() {
  if (REDUCED || document.hidden || !document.startViewTransition) return go();
  document.startViewTransition(() => go()).finished.catch(() => {});
}
function go(focus = true) {
  const [name, value] = route();
  if (page) PAGES[page].unmount?.();
  for (const part of ["hero", "main", "aside"]) { $(part)._drawn = null; $(part).replaceChildren(); }
  [page, param] = [name, value];
  document.body.classList.remove("menu");
  $("menu").setAttribute("aria-expanded", "false");
  document.title = `${name === "play" ? GAMES[value].name : PAGES[name].title} | Flyconomy`;
  document.body.classList.toggle("at-home", name === "home");
  CITY.scene(name === "home" ? "home" : name === "play" ? "game" : "page");
  if (focus) scrollTo(0, 0);
  PAGES[name].mount($("main"), $("aside"), value);
  draw();
  if (focus) $("page").focus({ preventScroll: true });
}
document.addEventListener("click", e => {
  const link = e.target.closest("a[href^='/']");
  if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button || link.target) return;
  e.preventDefault();
  if (link.getAttribute("href") !== location.pathname) window.history.pushState(null, "", link.href);
  visit();
});
addEventListener("popstate", visit);
// Pressing someone's tower opens their profile.
document.addEventListener("tower", e => { window.history.pushState(null, "", `/profile/${e.detail}`); visit(); });
addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 24), { passive: true });
$("menu").addEventListener("click", () => $("menu").setAttribute("aria-expanded", document.body.classList.toggle("menu")));
document.addEventListener("keydown", e => { if (e.key === "Escape") { document.body.classList.remove("menu"); $("menu").setAttribute("aria-expanded", "false"); } });

function drawFrame() {
  const day = S.overview.day.open, moved = (price() - day) / day * 100, a = me().account;
  const link = (to, name, on, side = "") => html`<a href="${to}" data-k="${to}" ${new Markup(on ? 'aria-current="page"' : "")}>${name}${side}</a>`;
  const waiting = Object.keys(GAMES).filter(playingNow).length;
  put($("links"), html`${link("/", "Home", page === "home")}${link("/play", "Games", page === "games" || page === "play", waiting ? html` <span class="live">Your turn</span>` : "")}${link("/flyxcoin", "Flyxcoin", page === "flyxcoin", html` <span class="${moved < 0 ? "down" : "up"}">${moved < 0 ? "" : "+"}${moved.toFixed(1)}%</span>`)}${link("/economy", "Economy", page === "economy")}${link("/shop", "Shop", page === "shop")}${link("/hall", "Hall of Fame", page === "hall")}${S.overview.viewer.admin ? link("/owner", "Owner", page === "owner") : ""}`);
  put($("card"), html`${a ? html`<span class="purse"><small>Wallet</small><b class="full" id="purse"></b><b class="brief" id="purse-short"></b></span><button data-cash="deposit" data-k="bar-deposit">Deposit</button>` : ""}<a class="face-link" href="/profile" data-k="me" aria-label="Your profile, ${me().name}" title="${me().name}">${avatar(me().id, me().name)}</a>`);
  if (a) { count("purse", a.wallet); count("purse-short", a.wallet, short); }
  CITY.people(S.overview.leaderboards.net_worth, me().id);
}

// Draws whatever the last polls said. Cheap to call: nothing that has not
// changed is touched.
function draw() {
  if (!S.overview || !S.casino || !page) return;
  drawFrame();
  PAGES[page].draw();
  PAGES[page].aside?.($("aside"));
  slide();
  tick();
}
function tick() {
  const schedule = S.overview.schedule;
  for (const node of document.querySelectorAll("[data-clock]")) {
    const key = node.dataset.clock, at = schedule[key]?.at ? schedule[key].at * 1000 : S.at[key];
    node.textContent = at ? clock(at) : "–";
  }
  for (const button of document.querySelectorAll("[data-ready]")) {
    const waiting = S.at[button.dataset.ready] > Date.now();
    button.disabled = waiting;
    button.textContent = waiting ? `Ready in ${clock(S.at[button.dataset.ready])}` : button.dataset.says;
  }
  PAGES[page].tick?.();
}

let resizing = 0;
addEventListener("resize", () => { cancelAnimationFrame(resizing); resizing = requestAnimationFrame(draw); });

document.addEventListener("DOMContentLoaded", async () => {
  CITY.money = short;
  CITY.start();
  let lost = false, last = 0, working = false;
  const look = async all => {
    working = true;
    try { await (all ? poll() : pollCasino()); if (lost) toast("Back in touch with the bot."); lost = false; }
    catch (error) { if (!lost) toast(S.overview ? "Lost touch with the bot. Trying again." : error.message, true); lost = true; }
    working = false;
  };
  await look(true);
  if (S.overview) go(false);
  last = Date.now();
  // Everything every five seconds, and the casino every second while a round
  // that several people are watching is on.
  setInterval(() => {
    if (S.overview && page) tick();
    if (document.hidden || S.busy || working) return;
    const all = Date.now() - last >= 5000;
    if (all) last = Date.now();
    if (all || roundLive()) look(all).then(() => { if (S.overview && !page) go(false); });
  }, 1000);
});
