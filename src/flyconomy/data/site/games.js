// Every game. Each one is the bot's own: a page asks, the bot rolls, and the
// animation is made to land on what it said. Loads after app.js.
"use strict";

// ---------------------------------------------------------- shared by games
S.bet = Number(localStorage.getItem("flyconomy.bet")) || 100;
const bet = () => S.bet;
const table = game => S.casino.table?.game === game ? S.casino.table : null;
const playingNow = game => { const t = table(game); return t && !t.finished ? t : null; };
const results = game => S.overview.activity.filter(a => a.detail === game && (a.kind === "won" || a.kind === "lost")).slice(0, 6);
const gameName = key => GAMES[key]?.name ?? "the house";

function say(text = "", kind = "") {
  const node = $("verdict");
  if (node) { node.textContent = text; node.className = "verdict " + kind; }
}
// One play at a time. A failed one redraws what is really there.
async function play(fn) {
  if (S.busy) return;
  S.busy++;
  say();
  hold(true);
  try { await fn(); }
  catch (error) { S.busy--; say(error.message, "error"); await poll().catch(() => {}); S.busy++; }
  finally { S.busy--; hold(false); draw(); }
}
// Buttons wait while a play is running, so a second press cannot be lost.
function hold(on) { $("main").querySelector("#acts")?.toggleAttribute("inert", on); }
// Tells the result once the animation has shown it.
function finish(body, text) {
  const r = body.result;
  apply(body);
  say(text, r.paid > r.stake ? "win" : "lose");
  if (r.paid > r.stake) cheer();
}
// A win lights the table, and then the city from your tower outwards.
function cheer() {
  CITY.shine(me().id, true);
  $("stage")?.classList.remove("won");
  requestAnimationFrame(() => $("stage")?.classList.add("won"));
}
// A table with turns: draws it, and says how it went if that ended it.
async function settle(body) {
  const t = body.table;
  if (param === t.game) await GAMES[t.game].show(t);
  apply(body);
  if (t.finished && param === t.game) say(t.result ?? "", t.paid > t.stake ? "win" : t.paid === t.stake ? "" : "lose");
  if (t.finished && t.paid > t.stake) cheer();
}
const deal = (game, more = {}) => play(async () => settle(await post("/api/casino/deal", { game, bet: bet(), ...more })));
const move = (name, more = {}) => play(async () => settle(await post("/api/casino/move", { move: name, ...more })));
const quick = (game, pick, show) => play(async () => {
  const body = await post("/api/casino/bet", { game, bet: bet(), pick });
  finish(body, await show(body.result));
});
const won = r => r.paid ? `You win ${money(r.paid)}.` : `You lose ${money(r.stake)}.`;

function setBet(value) {
  S.bet = Math.max(0, Math.floor(value) || 0);
  localStorage.setItem("flyconomy.bet", S.bet);
  draw();
}
const mostBet = () => Math.max(1, Math.min(S.casino.wallet, S.casino.max_bet));
document.addEventListener("input", e => { if (e.target.id === "bet") setBet(Number(e.target.value)); });
document.addEventListener("click", e => {
  const by = e.target.closest("[data-bet]")?.dataset.bet;
  if (!by) return;
  setBet(by === "max" ? mostBet() : Math.min(S.casino.max_bet, Math.max(1, S.bet * Number(by))));
  $("bet").value = S.bet;
});

// The lobby. Grouped by who you play with, which is what decides the choice.
const ROOMS = [["With everyone", ["heist", "derby", "jackpot", "lottery", "tictactoe"]], ["At a table", ["blackjack", "crash", "mines", "roulette"]], ["One press", ["slots", "coinflip", "dice", "war", "rps"]]];
PAGES.games = {
  title: "Games",
  mount(main) { hero("Games", "Every game here is the same one you play in Discord, on the same wallet."); put(main, html`<div id="rooms"></div>`); },
  draw() {
    put($("rooms"), ROOMS.map(([name, keys], i) => html`<section class="section"><h2>${name}</h2><div class="wall ${i === 1 ? "four" : ""}">${keys.map((key, at) => {
      const g = GAMES[key], side = g.side();
      return poster(`/play/${key}`, key, g.name, side ? `${side}${key === "lottery" || key === "jackpot" ? " in the pot" : ""}` : g.pays, side && key !== "lottery", !at && i !== 1);
    })}</div></section>`));
  },
  aside(node) {
    const rows = S.overview.activity.filter(a => a.kind === "won" || a.kind === "lost").slice(0, 10), t = S.overview.tournament;
    put(node, html`<section class="ticket"><h2>Weekly tournament</h2><div class="kv">Winner takes<b>${money(t.winner_takes)}</b></div><div class="kv line">Ends in<b data-clock="tournament"></b></div>${me().in_tournament ? html`<a class="button wide" href="/economy#tournament">Standings</a>` : html`<button class="wide" data-act="tournament" data-k="enter">Enter for ${money(S.rules.tournament_fee)}</button>`}</section><section><h2>Last results</h2>${feed(rows, "No one has played lately.")}</section>`);
  },
};

PAGES.play = {
  mount(main, aside, key) {
    const g = GAMES[key];
    hero(g.name, g.odds, html`<div id="top"></div>`);
    put(main, html`<section class="table"><div class="stage" id="stage">${g.stage?.() ?? ""}</div>
      <div class="controls">${g.stakes === false ? "" : html`<div class="bet" id="betbox"><label class="field">Bet <input id="bet" type="number" min="1" step="1" inputmode="numeric" value="${S.bet}"></label><button data-bet="0.5">Half</button><button data-bet="2">Double</button><button data-bet="max">Max</button></div>`}
      <div class="act" id="acts">${g.acts?.() ?? ""}</div><p class="verdict" id="verdict" role="status"></p><p id="wallet-note"></p></div></section>`);
    g.mount?.();
    const t = playingNow(key);
    if (t) g.show(t, true);
  },
  unmount() { GAMES[param].unmount?.(); },
  draw() {
    const g = GAMES[param];
    if (g.stakes !== false) put($("wallet-note"), me().account ? html`Bets come from your wallet, which holds ${money(S.casino.wallet)}. The table limit is ${money(S.casino.max_bet)}.${S.casino.wallet < bet() && S.casino.bank ? html` <button class="plain" data-cash="withdraw" data-k="topup">Withdraw from your bank</button>` : ""}` : html`<a href="/">Open an account on Home</a> to play.`);
    if (!S.busy) g.draw?.();
  },
  tick() { GAMES[param].tick?.(); },
  aside(node) {
    const g = GAMES[param], recent = results(param);
    put(node, html`${g.aside ? html`<section>${g.aside()}</section>` : ""}${g.stakes === false ? "" : html`<section><h2>Recent results</h2>${feed(recent, "No one has played this lately.")}</section>`}<section>${around()}</section>`);
  },
};

// ------------------------------------------------------------- the derby
let backing = null;
const bettors = (bets, chance) => {
  const mine = bets.find(b => b.me), others = bets.filter(b => !b.me);
  const names = [mine && `You, ${money(mine.stake)}`, others.length === 1 ? others[0].name : others.length ? `${others[0].name} and ${others.length - 1} more` : null].filter(Boolean).join(", ");
  return [chance, names].filter(Boolean).join(". ");
};
// Draws the runners. The nodes stay put for a whole race so a runner slides
// from where it was to where it is, instead of jumping.
function lanes(box, race, pickable) {
  const key = race.runners.map(r => r.name).join() + pickable;
  if (box._race !== key) {
    box._race = key;
    box._drawn = null;
    put(box, race.runners.map((r, i) => {
      const inside = html`<span>${r.name}</span><div class="track"><div class="run"></div><span class="tag"></span></div><b>${r.odds.toFixed(2)}x</b>`;
      return pickable ? html`<button class="lane" data-lane="${i}" data-k="lane${i}">${inside}</button>` : html`<div class="lane">${inside}</div>`;
    }));
  }
  race.runners.forEach((r, i) => {
    const node = box.children[i], at = race.phase === "betting" ? 0 : r.position * 100, tag = node.querySelector(".tag"), mine = r.bets.some(b => b.me);
    node.classList.toggle("mine", mine);
    node.classList.toggle("won", race.winner === i);
    node.querySelector(".run").style.width = at + "%";
    tag.textContent = bettors(r.bets, race.phase === "betting" ? `${r.chance}% chance` : null);
    tag.style.left = at > 50 ? "8px" : `calc(${at}% + 10px)`;
    tag.style.color = at > 50 && (mine || race.winner === i) ? "var(--ink)" : "";
    if (pickable) {
      node.setAttribute("aria-pressed", backing === i);
      node.disabled = race.phase !== "betting" || race.in;
    }
  });
}
const raceStatus = race => race.phase === "betting" ? `Betting closes in ${Math.ceil(race.seconds_left)}s` : race.phase === "running" ? `Racing, ${Math.ceil(race.seconds_left)}s left` : race.winner === null ? "Called off, nobody bet" : `${race.runners[race.winner].name} wins`;
function drawRacePanel(node) {
  const race = S.casino.derby;
  node.hidden = !race;
  if (!node.firstChild) node.innerHTML = `<section class="panel"><div class="head"><h2>Derby</h2><b id="race-status" class="live"></b></div><div id="race-lanes"></div><div id="race-foot"></div></section>`;
  $("race-status").textContent = race ? raceStatus(race) : "";
  if (race) lanes($("race-lanes"), race, false);
  put($("race-foot"), race?.phase === "betting" && !race.in ? html`<div class="row" style="margin-top: 14px"><a class="button primary" href="/play/derby">Pick a runner</a></div>` : "");
}
const GAMES = {};
GAMES.derby = {
  name: "Derby", pays: "Six runners, one winner",
  odds: "Six runners, one winner, everyone watching the same race. Every runner is as good a bet as any other: the favourite just wins more often and pays less.",
  side: () => { const race = S.casino.derby; return race && race.phase !== "over" ? race.phase === "betting" ? "Open" : "Racing" : ""; },
  stage: () => html`<div id="lanes" style="width: 100%"></div>`,
  mount() { $("stage").onclick = e => { const b = e.target.closest("[data-lane]"); if (b) { backing = Number(b.dataset.lane); draw(); } }; $("acts").onclick = e => { const b = e.target.closest("button"); if (b) this.press(b.dataset.do); }; },
  press(what) {
    play(async () => {
      const body = await post("/api/casino/derby", what === "back" ? { bet: bet(), lane: backing } : { bet: bet() });
      if (what === "call") backing = null;
      apply(body);
    });
  },
  draw() {
    const race = S.casino.derby, open = race?.phase === "betting";
    put($("top"), race ? html`<b class="live">${raceStatus(race)}</b>` : "");
    if (race) lanes($("lanes"), race, true);
    else put($("lanes"), html`<p style="text-align: center">No race on. Call one and it goes up here and in Discord, with 40 seconds to bet.</p>`);
    $("betbox").hidden = Boolean(race) && race.phase !== "over" && (race.in || !open);
    put($("acts"), !race || race.phase === "over" ? html`<button class="primary" data-do="call" data-k="call">Call a race</button>`
      : open && !race.in ? html`<button class="primary" data-do="back" data-k="back" ${new Markup(backing === null || !bet() ? "disabled" : "")}>${backing === null ? "Pick a runner above" : `Put ${money(bet())} on ${race.runners[backing].name}`}</button>` : "");
    const mine = race?.runners.flatMap(r => r.bets).find(b => b.me);
    if (race?.phase === "over" && mine && mine.paid !== null) say(mine.paid ? `You win ${money(mine.paid)}.` : `You lose ${money(mine.stake)}.`, mine.paid ? "win" : "lose");
    else if (mine && race.phase !== "over") say(open ? "Your bet is in." : "");
  },
  aside: () => {
    const bets = S.casino.derby?.runners.flatMap(r => r.bets.map(b => ({ ...b, runner: r.name }))) ?? [];
    return html`<h2>Bets on this race</h2>${bets.length ? people(bets.map(b => person(b.id, b.name, b.runner, short(b.paid || b.stake)))) : html`<p class="empty">None yet.</p>`}`;
  },
};

// -------------------------------------------------------------- the heist
GAMES.heist = {
  name: "Heist", pays: "Five rooms, one crew",
  odds: "Five rooms. Before each one the crew picks quiet or loud, and anyone can walk out with what they have. If the alarm goes, everyone still inside loses.",
  side: () => { const h = S.casino.heist; return h && h.phase !== "over" ? `${h.crew.length} in` : ""; },
  stage: () => html`<div class="rooms" id="rooms"></div><div class="fuse" id="fuse"><i></i></div><p id="heist-note" role="status" style="font-weight: 600"></p><ul class="crew" id="crew"></ul>`,
  mount() {
    $("acts").onclick = e => {
      const what = e.target.closest("button")?.dataset.do;
      if (what) play(async () => apply(await post("/api/casino/heist", what === "join" ? { bet: bet() } : { move: what })));
    };
  },
  draw() {
    const h = S.casino.heist, { heist_rooms: rooms, heist_routes: routes, heist_crew: most } = S.rules;
    const path = h?.path ?? [], mine = h?.crew.find(c => c.me), over = !h || h.phase === "over", next = h && !over && h.phase === "inside" ? path.length : -1;
    put($("top"), h && path.length ? html`<div class="big">${h.multiplier.toFixed(2)}x</div>${h.inside ? "for walking out now" : over ? "" : "so far"}` : "");
    put($("rooms"), rooms.map((room, i) => html`<div class="room ${i < path.length ? "clear" : i === next ? "next" : h?.tripped && i === path.length ? "tripped" : ""}"><b>${room}</b><span>${i < path.length ? cap(path[i]) : h?.tripped && i === path.length ? `Alarm, ${h.tripped}` : i === next ? "Next" : ""}</span></div>`));
    put($("crew"), h ? h.crew.map(c => html`<li class="${c.me ? "me" : ""} ${c.paid !== null ? "gone" : ""}">${avatar(c.id, c.name)}<span><b>${c.me ? "You" : c.name}</b><br><small>${c.paid === null ? `${money(c.stake)}${c.ready ? ", ready" : ""}` : c.paid ? `out with ${money(c.paid)}` : "caught"}</small></span></li>`) : html`<li>Nobody is gathering. Start a crew and it goes up in Discord too.</li>`);
    $("betbox").hidden = !over && (h.phase === "inside" || h.in);
    const gain = route => `${routes[route]}% safe, pays ${(100 / routes[route]).toFixed(2)}x more`;
    put($("acts"), over ? html`<button class="primary" data-do="join" data-k="join">Start a crew with ${money(bet())}</button>`
      : h.phase === "lobby" ? h.in ? "" : html`<button class="primary" data-do="join" data-k="join" ${new Markup(h.crew.length >= most ? "disabled" : "")}>Join with ${money(bet())}</button>`
      : h.inside ? html`${["quiet", "loud"].map(r => html`<button data-do="${r}" data-k="${r}" aria-pressed="${h.vote === r}" class="${h.vote === r ? "primary" : ""}" style="flex-direction: column; gap: 0; min-height: 64px">${cap(r)}<small style="font-weight: 500">${gain(r)}</small></button>`)}${path.length ? html`<button data-do="leave" data-k="leave">Walk out with ${money(Math.floor(mine.stake * h.multiplier))}</button>` : ""}` : "");
    $("heist-note").textContent = over ? !h ? "" : mine?.paid ? `You got out with ${money(mine.paid)}.` : mine ? `The alarm went off. You lose ${money(mine.stake)}.` : h.cracked ? "The last crew cracked the vault." : h.tripped ? "The last crew set off the alarm." : ""
      : h.phase === "lobby" ? h.in ? "You're in. The crew goes in when the bar runs out." : ""
      : h.inside ? h.vote ? `You picked ${h.vote}. Waiting for the rest.` : path.length ? "Pick a route or walk out. Doing nothing walks you out." : "Pick a route. The crew takes the most votes."
      : mine ? `You are out with ${money(mine.paid ?? 0)}.` : "A crew is inside. You can join the next one.";
    this.tick();
  },
  tick() {
    const h = S.casino.heist, on = h && h.phase !== "over";
    $("fuse").hidden = !on;
    if (on) $("fuse").firstChild.style.width = Math.max(0, (S.at.heist - Date.now()) / (h.phase === "lobby" ? 400 : 200)) + "%";
  },
  aside: () => html`<h2>What each room pays</h2>${Object.entries(S.rules.heist_routes).map(([r, chance]) => html`<div class="kv rung"><span>${cap(r)}</span><b>${(100 / chance).toFixed(2)}x, ${chance}% safe</b></div>`)}<p class="empty" style="margin-top: 8px">Every plan pays back 96% on average. Loud is not better, only wilder.</p>`,
};

// ------------------------------------------------------------------ cards
function cardNode(text, down = false) {
  const card = document.createElement("div");
  card.className = "playing" + (down ? " face-down" : "");
  card.setAttribute("role", "img");
  card.innerHTML = `<div class="face"></div><div class="back"></div>`;
  card.setAttribute("aria-label", "Face-down card");
  if (text) paint(card, text);
  if (down) card.setAttribute("aria-label", "Face-down card");
  return card;
}
function paint(card, text) {
  const suit = text.slice(-1), rank = text.slice(0, -1), face = card.querySelector(".face");
  face.className = "face" + ("♥♦".includes(suit) ? " red" : "");
  face.innerHTML = `<small></small>`;
  face.firstChild.textContent = rank;
  face.append(suit);
  card.dataset.text = text;
  card.setAttribute("aria-label", text);
}
function turnUp(card, text) { paint(card, text); card.classList.remove("face-down"); }
const dealIn = (card, delay) => card.animate([{ translate: "180px -120px", opacity: 0 }, { translate: "0 0", opacity: 1 }], { duration: ms(380), delay: ms(delay), easing: "cubic-bezier(.2, .8, .3, 1)", fill: "backwards" });
// Brings a hand up to `cards`, dealing new ones and turning over a face-down
// one once its value is known.
async function sync(hand, cards, hidden = 0) {
  const want = [...cards, ...Array(hidden).fill(null)];
  let delay = 0;
  [...hand.children].slice(want.length).forEach(c => c.remove());
  for (const [i, text] of want.entries()) {
    const have = hand.children[i];
    if (!have) { const card = cardNode(text, text === null); hand.append(card); dealIn(card, delay); delay += 220; }
    else if (text !== null && have.classList.contains("face-down")) { await sleep(ms(delay)); turnUp(have, text); delay = 380; }
    else if (text !== null && have.dataset.text !== text) paint(have, text);
  }
  await sleep(ms(delay + 250));
}

GAMES.blackjack = {
  name: "Blackjack", pays: "A natural pays 3 to 2",
  odds: "Closest to 21 without going over. The dealer stands on 17, and a natural pays 3 to 2.",
  stage: () => html`<div class="seat"><span>Dealer <b id="dealer-value"></b></span><div class="hand" id="dealer"></div></div><div class="seat"><div class="hand" id="player"></div><span>You <b id="player-value"></b></span></div>`,
  acts: () => html`<button class="primary" data-do="deal">Deal</button><button data-do="hit">Hit</button><button data-do="stand">Stand</button><button data-do="double">Double down</button>`,
  mount() {
    $("acts").onclick = e => {
      const what = e.target.closest("button")?.dataset.do;
      if (what === "deal") { $("dealer").replaceChildren(); $("player").replaceChildren(); $("player-value").textContent = $("dealer-value").textContent = ""; deal("blackjack"); }
      else if (what) move(what);
    };
  },
  async show(t) {
    if (!$("player").childElementCount) await Promise.all([sync($("player"), t.player), sync($("dealer"), t.finished ? t.dealer.slice(0, 1) : t.dealer, 1)]);
    else await sync($("player"), t.player);
    $("player-value").textContent = t.player_value;
    if (t.finished) await sync($("dealer"), t.dealer);
    $("dealer-value").textContent = t.dealer_value ?? "";
  },
  draw() {
    const t = playingNow("blackjack");
    for (const b of $("acts").children) {
      b.hidden = (b.dataset.do === "deal") === Boolean(t);
      b.disabled = b.dataset.do === "double" && !t?.can_double;
    }
    $("betbox").hidden = Boolean(t);
  },
};

// ------------------------------------------------------------------ mines
let mineCount = null;
GAMES.mines = {
  name: "Mines", pays: "Up to 100x",
  odds: "Turn over safe tiles and the payout climbs, up to 100x. Turn over a mine and the bet is gone.",
  stage: () => html`<div class="grid" id="grid" style="grid-template-columns: repeat(${S.rules.mine_columns}, 1fr)">${Array.from({ length: S.rules.mine_tiles }, (_, i) => html`<button data-tile="${i}" disabled aria-label="Tile ${i + 1}, face down"></button>`)}</div>`,
  acts: () => { const [low, high, usual] = S.rules.mine_range; mineCount ??= usual; return html`<label class="field" id="count-field">Mines <select id="count">${Array.from({ length: high - low + 1 }, (_, i) => html`<option ${new Markup(low + i === mineCount ? "selected" : "")}>${low + i}</option>`)}</select></label><button class="primary" data-do="deal">Deal</button><button class="primary" data-do="cashout"></button>`; },
  mount() {
    $("count").onchange = e => { mineCount = Number(e.target.value); draw(); };
    $("grid").onclick = e => { const b = e.target.closest("[data-tile]"); if (b && !b.disabled) move("reveal", { tile: Number(b.dataset.tile) }); };
    $("acts").onclick = e => {
      const what = e.target.closest("button")?.dataset.do;
      if (what === "deal") deal("mines", { mines: mineCount });
      if (what === "cashout") move("cashout");
    };
  },
  show(t) {
    this.last = t;
    [...$("grid").children].forEach((tile, i) => {
      const state = t.tiles[i], open = state !== "hidden", fresh = open && !tile.classList.contains(state);
      tile.className = open ? state + (fresh ? " pop" : "") : t.finished ? "left" : "";
      put(tile, state === "safe" ? "Safe" : open ? html`<img src="${picture("mine")}" alt="">` : "");
      tile.disabled = t.finished || open;
      tile.setAttribute("aria-label", `Tile ${i + 1}, ${{ hidden: "face down", safe: "safe", busted: "the mine you hit", mine: "a mine" }[state]}`);
    });
    $("grid").classList.toggle("shake", t.tiles.includes("busted"));
  },
  draw() {
    const t = playingNow("mines"), last = t ?? this.last;
    if (t) mineCount = t.mines;
    put($("top"), t ? html`<div class="big">${t.multiplier.toFixed(2)}x</div>Next tile ${t.next_multiplier.toFixed(2)}x` : last?.finished && last.paid ? html`<div class="big">${(last.paid / last.stake).toFixed(2)}x</div>` : "");
    $("odds").textContent = t ? `${plural(t.mines, "mine")}, ${money(t.stake)} staked` : this.odds;
    $("betbox").hidden = $("count-field").hidden = Boolean(t);
    const [go, out] = $("acts").querySelectorAll("button");
    go.hidden = Boolean(t);
    out.hidden = !t;
    if (t) { out.disabled = !t.can_cash_out; out.textContent = t.can_cash_out ? `Cash out ${money(Math.floor(t.stake * t.multiplier))}` : "Turn over a tile"; }
  },
  unmount() { this.last = null; },
  aside() {
    const t = playingNow("mines"), ladder = S.rules.mine_ladder[t?.mines ?? mineCount], done = t ? t.tiles.filter(s => s === "safe").length : 0, from = Math.max(0, Math.min(done - 2, ladder.length - 7));
    return html`<h2>Payouts, ${plural(t?.mines ?? mineCount, "mine")}</h2>${ladder.slice(from, from + 7).map((m, i) => html`<div class="kv rung ${from + i + 1 === done ? "on" : ""}"><span>${plural(from + i + 1, "tile")}</span><b>${m.toFixed(2)}x</b></div>`)}`;
  },
};

// ------------------------------------------------------------------ crash
const ROCKET = Object.assign(new Image(), { src: picture("rocket") });
GAMES.crash = {
  name: "Crash", pays: "Up to 20x",
  odds: "The multiplier climbs until it crashes. Cash out before it does, anywhere up to 20x.",
  stage: () => html`<div class="screen"><canvas id="crash"></canvas><div class="readout" id="readout">1.00x</div></div>`,
  acts: () => html`<button class="primary" data-do="launch">Launch</button><button class="primary" data-do="cashout">Cash out</button>`,
  mount() {
    this.round = null;
    $("acts").onclick = e => {
      const what = e.target.closest("button")?.dataset.do;
      if (what === "launch") deal("crash");
      if (what === "cashout") move("cashout");
    };
  },
  unmount() { this.round = null; },
  show(t) {
    const growth = S.rules.crash_growth;
    if (!t.finished) {
      const fresh = !this.round?.live;
      this.round = { live: true, start: performance.now() - t.elapsed * 1000, stake: t.stake };
      if (fresh) { this.frame(this.round); this.watch(this.round); }
    } else {
      this.round = { live: false, end: Math.log(Math.max(t.crash_point, 1.0001)) / Math.log(growth), final: t.crash_point, out: t.cashed_out };
      this.frame(this.round);
    }
  },
  // The crash point is never sent while the round climbs, so the page asks
  // until the bot says it is over.
  async watch(round) {
    while (this.round === round || this.round?.live) {
      await sleep(250);
      if (!this.round?.live || param !== "crash") return;
      if (S.busy) continue;
      try {
        const body = await api("/api/casino/table");
        if (S.busy || !this.round?.live || body.table?.game !== "crash" || !body.table.finished) continue;
        const casino = await api("/api/casino");
        await settle({ ...casino, table: body.table, unlocked: body.unlocked });
        return;
      } catch {}
    }
  },
  frame(round) {
    const canvas = $("crash");
    if (!canvas || this.round !== round && !(round.live && this.round?.live)) return;
    const c = this.round, ctx = canvas.getContext("2d"), ratio = devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight, growth = S.rules.crash_growth;
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) { canvas.width = Math.round(w * ratio); canvas.height = Math.round(h * ratio); }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const now = c.live ? (performance.now() - c.start) / 1000 : c.end, mult = c.live ? Math.min(growth ** now, S.rules.crash_max) : c.final;
    const spanT = Math.max(8, now * 1.15), spanM = Math.max(2, mult * 1.15), x = t => 8 + t / spanT * (w - 90), y = m => h - 10 - (m - 1) / (spanM - 1) * (h - 100);
    const colour = !c.live && !c.out ? "#ff8a9e" : "#f6c14b";
    ctx.beginPath();
    for (let i = 0; i <= 80; i++) { const t = now * i / 80, m = Math.min(growth ** t, mult); i ? ctx.lineTo(x(t), y(m)) : ctx.moveTo(x(t), y(m)); }
    ctx.strokeStyle = colour; ctx.lineWidth = 3; ctx.lineCap = "round"; ctx.stroke();
    ctx.lineTo(x(now), h); ctx.lineTo(x(0), h); ctx.closePath(); ctx.globalAlpha = .14; ctx.fillStyle = colour; ctx.fill(); ctx.globalAlpha = 1;
    // The rocket rides the end of its own line, and is gone once it crashes.
    if (c.live && ROCKET.complete) {
      const back = Math.max(0, now - .2);
      ctx.save(); ctx.translate(x(now), y(mult)); ctx.rotate(Math.atan2(y(mult) - y(growth ** back), Math.max(1, x(now) - x(back))) + Math.PI / 2);
      ctx.drawImage(ROCKET, -34, -74, 68, 136); ctx.restore();
    } else { ctx.beginPath(); ctx.arc(x(now), y(mult), 7, 0, 7); ctx.fill(); }
    if (c.out) { ctx.fillStyle = "#4fdca0"; ctx.beginPath(); ctx.arc(x(Math.log(c.out) / Math.log(growth)), y(c.out), 8, 0, 7); ctx.fill(); }
    const readout = $("readout");
    readout.textContent = c.live ? `${mult.toFixed(2)}x` : c.out ? `${c.out.toFixed(2)}x` : `Crashed at ${mult.toFixed(2)}x`;
    readout.className = "readout" + (c.live ? "" : c.out ? " cashed" : " bust");
    if (c.live) {
      $("acts").lastElementChild.textContent = `Cash out ${money(Math.floor(c.stake * mult))}`;
      requestAnimationFrame(() => this.frame(c));
    }
  },
  draw() {
    const t = playingNow("crash"), [go, out] = $("acts").children;
    go.hidden = $("betbox").hidden = Boolean(t);
    out.hidden = !t;
  },
};

// --------------------------------------------------------------- roulette
// The real American wheel order; cosmetic, since the bot spins the ball.
const WHEEL = [0, 28, 9, 26, 30, 11, 7, 20, 32, 17, 5, 22, 34, 15, 3, 24, 36, 13, 1, "00", 27, 10, 25, 29, 12, 8, 19, 31, 18, 6, 21, 33, 16, 4, 23, 35, 14, 2];
let pocketPick = "red";
GAMES.roulette = {
  name: "Roulette", pays: "Up to 35x",
  odds: "An American wheel with 0 and 00. A colour pays 2x and a single pocket pays 35x.",
  stage() {
    const red = new Set(S.rules.roulette_red), step = 360 / WHEEL.length, at = (r, d) => { const a = (d - 90) * Math.PI / 180; return `${(r * Math.cos(a)).toFixed(2)} ${(r * Math.sin(a)).toFixed(2)}`; };
    const pockets = WHEEL.map((p, i) => {
      const a = i * step - step / 2, b = a + step, fill = p === 0 || p === "00" ? "#1a8a66" : red.has(p) ? "#c22a4d" : "#160c33";
      return `<path d="M${at(104, a)}A104 104 0 0 1 ${at(104, b)}L${at(68, b)}A68 68 0 0 0 ${at(68, a)}Z" fill="${fill}" stroke="#e0a93f" stroke-width=".8"/><text transform="rotate(${i * step}) translate(0 -89)" text-anchor="middle" dominant-baseline="middle" font-size="9.5" font-weight="700" fill="#f8f5ff">${p}</text>`;
    }).join("");
    return new Markup(`<div class="wheel"><svg viewBox="-112 -112 224 224" role="img" aria-label="Roulette wheel"><circle r="111" fill="#2c1a63" stroke="#e0a93f"/><g id="spin">${pockets}<circle r="67" fill="#2c1a63" stroke="#e0a93f" stroke-width="2"/></g><g id="orbit"><circle id="ball" cy="-109" r="5" fill="#fff"/></g><text id="landed" text-anchor="middle" dominant-baseline="central" font-size="46" font-weight="700" fill="#f8f5ff"></text></svg></div><div class="picks" id="picks" style="max-width: 440px"><button data-pick="red">Red</button><button data-pick="black">Black</button><select id="pocket" aria-label="Or one pocket"><option value="">One pocket</option>${["0", "00", ...Array.from({ length: 36 }, (_, i) => i + 1)].map(p => `<option>${p}</option>`).join("")}</select></div>`);
  },
  acts: () => html`<button class="primary" id="go">Spin</button>`,
  mount() {
    this.turn = 0;
    $("picks").onclick = e => { const b = e.target.closest("[data-pick]"); if (b) { pocketPick = b.dataset.pick; $("pocket").value = ""; draw(); } };
    $("pocket").onchange = e => { pocketPick = e.target.value || "red"; draw(); };
    if (!["red", "black"].includes(pocketPick)) $("pocket").value = pocketPick;
    $("go").onclick = () => { $("landed").textContent = ""; quick("roulette", pocketPick, async r => { await this.spin(r.outcome); return `${r.outcome}. ${won(r)}`; }); };
  },
  async spin(pocket) {
    // Five full turns, landing the pocket under the pointer at the top.
    const target = -WHEEL.findIndex(p => String(p) === pocket) * 360 / WHEEL.length, from = this.turn, how = { duration: ms(4200), easing: "cubic-bezier(.15, .6, .2, 1)", fill: "forwards" };
    this.turn = from + 1800 + ((target - from) % 360 + 360) % 360;
    $("orbit").animate([{ transform: "rotate(0deg)" }, { transform: "rotate(-2160deg)" }], how);
    $("ball").animate([{ transform: "translateY(0)" }, { transform: "translateY(0)", offset: .7 }, { transform: "translateY(33px)" }], how);
    await $("spin").animate([{ transform: `rotate(${from}deg)` }, { transform: `rotate(${this.turn}deg)` }], how).finished;
    $("landed").textContent = pocket;
  },
  draw() {
    for (const b of $("picks").querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.pick === pocketPick);
    $("go").textContent = `Spin ${money(bet())} on ${pocketPick}`;
  },
};

// ------------------------------------------------------------------ slots
GAMES.slots = {
  name: "Slots", pays: "Up to 55x",
  odds: "Three of a kind pays up to 55x. One spin every five minutes, here or in Discord.",
  side: () => S.at.slots <= Date.now() && me().account ? "Ready" : "",
  stage: () => html`<div class="reels">${[0, 1, 2].map(() => html`<div class="reel"><div class="strip" aria-hidden="true">${Array.from({ length: 6 }, () => S.rules.slot_reel.map(s => html`<div>${s.emoji}</div>`))}</div></div>`)}</div>`,
  acts: () => html`<button class="primary" id="go">Spin</button>`,
  mount() {
    this.at = [0, 0, 0];
    $("go").onclick = () => quick("slots", null, async r => {
      await this.spin(r.outcome);
      const names = r.outcome.map(i => S.rules.slot_reel[i].name);
      return `${names.every(n => n === names[0]) ? `Three ${names[0]}` : r.paid ? "A pair" : "No match"}. ${won(r)}`;
    });
  },
  spin(outcome) {
    const n = S.rules.slot_reel.length, high = document.querySelector(".strip div").offsetHeight;
    return Promise.all([...document.querySelectorAll(".strip")].map((strip, i) => {
      // Lands on the symbol in the last copy but one, after a few turns.
      const from = this.at[i], to = (4 * n + outcome[i]) * high;
      this.at[i] = outcome[i] * high;
      return strip.animate([{ transform: `translateY(${-from}px)` }, { transform: `translateY(${-to}px)` }], { duration: ms(1300 + i * 450), easing: "cubic-bezier(.2, .7, .25, 1.02)", fill: "forwards" }).finished;
    }));
  },
  draw() { this.tick(); },
  tick() {
    if (S.busy) return;
    const waiting = S.at.slots > Date.now();
    $("go").disabled = waiting;
    $("go").textContent = waiting ? `Next spin in ${clock(S.at.slots)}` : `Spin for ${money(bet())}`;
  },
  aside: () => html`<h2>Payouts</h2>${S.rules.slot_reel.map(s => html`<div class="kv rung"><span>Three ${s.emoji}</span><b>${s.triple}x</b></div>`)}${S.rules.slot_reel.filter(s => s.pair).map(s => html`<div class="kv rung"><span>Two ${s.emoji}</span><b>${S.rules.slot_pair}x</b></div>`)}`,
};

// ---------------------------------------------------------------- jackpot
GAMES.jackpot = {
  name: "Jackpot", pays: "One pot, one winner",
  odds: "Everyone antes into one pot for a minute. A bigger ante wins more often, and the winner takes it all less 5%.",
  side: () => S.casino.jackpot?.open ? short(S.casino.jackpot.pot) : "",
  stage: () => html`<div class="big" id="pot" ></div><p id="jackpot-status"></p><div class="fuse" id="fuse"><i></i></div><ul class="people" id="entrants" style="width: 100%"></ul>`,
  acts: () => html`<button class="primary" id="go">Ante</button>`,
  mount() { $("go").onclick = () => play(async () => { apply(await post("/api/casino/jackpot", { ante: bet() })); say(`You're in with ${money(bet())}.`); }); },
  draw() {
    const j = S.casino.jackpot, id = e => e.me ? me().id : e.name, inIt = j?.open && j.entrants.some(e => e.me);
    count("pot", j?.pot ?? 0);
    $("jackpot-status").textContent = !j ? "No round open. Ante to start one, and it goes up in Discord for everyone." : j.open ? `Round ${j.round} is open.` : j.refunded ? `Only one player anted in round ${j.round}, so it was refunded.` : j.winner ? `${j.won ? "You" : j.winner} won round ${j.round}: ${money(j.paid)}.` : `Round ${j.round} is closed.`;
    put($("entrants"), j?.entrants.map(e => html`<li class="${e.me ? "me" : ""}"><div class="person">${avatar(id(e), e.name)}<span class="name"><b>${e.me ? "You" : e.name}</b><small>${(e.chance * 100).toFixed(1)}% to win</small></span><b>${money(e.amount)}</b></div></li>`) ?? "");
    $("betbox").hidden = $("go").hidden = Boolean(inIt);
    $("go").textContent = `${j?.open ? "Ante" : "Start a round with"} ${money(bet())}`;
    this.tick();
  },
  tick() {
    $("fuse").hidden = !S.at.jackpot;
    $("fuse").firstChild.style.width = Math.max(0, (S.at.jackpot - Date.now()) / S.rules.jackpot_seconds / 10) + "%";
  },
};

// ------------------------------------------------------------ quick games
GAMES.war = {
  name: "War", pays: "Pays 2x",
  odds: "One card each. The higher card pays 2x, and a tie hands your bet back.",
  stage: () => html`<div class="versus"><div class="seat"><span>You</span><div class="hand" id="you"></div></div><div class="seat"><span>Dealer</span><div class="hand" id="house"></div></div></div>`,
  acts: () => html`<button class="primary" id="go">Draw</button>`,
  mount() {
    $("go").onclick = () => quick("war", null, async r => {
      const cards = [cardNode(null, true), cardNode(null, true)];
      $("you").replaceChildren(cards[0]); $("house").replaceChildren(cards[1]);
      cards.forEach((card, i) => dealIn(card, i * 180));
      for (const [i, card] of cards.entries()) { await sleep(ms(i ? 450 : 650)); turnUp(card, r.outcome[i]); }
      await sleep(ms(500));
      return r.paid === r.stake ? "A tie. Your bet comes back." : won(r);
    });
  },
  draw() { $("go").textContent = `Draw for ${money(bet())}`; },
};
GAMES.coinflip = {
  name: "Coinflip", pays: "Pays 2x",
  odds: "Call it. A right call pays 2x.",
  stage: () => html`<div class="toss"><div class="coin" id="coin"><img class="heads" src="${picture("heads")}" alt="Heads"><img class="tails" src="${picture("tails")}" alt="Tails"></div></div>`,
  acts: () => html`<button class="primary" data-pick="heads">Heads</button><button class="primary" data-pick="tails">Tails</button>`,
  mount() {
    this.turn = 0;
    $("acts").onclick = e => {
      const pick = e.target.closest("[data-pick]")?.dataset.pick;
      if (pick) quick("coinflip", pick, async r => {
        const from = this.turn;
        this.turn = from + 1800 + (((r.outcome === "tails" ? 180 : 0) - from) % 360 + 360) % 360;
        await $("coin").animate([{ transform: `translateY(0) rotateY(${from}deg)` }, { transform: `translateY(-70px) rotateY(${(from + this.turn) / 2}deg)`, offset: .5 }, { transform: `translateY(0) rotateY(${this.turn}deg)` }], { duration: ms(1300), easing: "cubic-bezier(.3, .1, .3, 1)", fill: "forwards" }).finished;
        return `${cap(r.outcome)}. ${won(r)}`;
      });
    };
  },
};
// Front 1, back 6, right 3, left 4, top 5, bottom 2: opposite faces make 7.
const FACES = { 1: [0, 0, ""], 6: [0, 180, "rotateY(180deg)"], 3: [0, -90, "rotateY(90deg)"], 4: [0, 90, "rotateY(-90deg)"], 5: [-90, 0, "rotateX(90deg)"], 2: [90, 0, "rotateX(-90deg)"] };
const PIPS = { 1: [5], 2: [1, 9], 3: [1, 5, 9], 4: [1, 3, 7, 9], 5: [1, 3, 5, 7, 9], 6: [1, 3, 4, 6, 7, 9] };
GAMES.dice = {
  name: "Dice", pays: "Pays 6x",
  odds: "Call the face before it lands. A right call pays 6x.",
  stage: () => html`<div class="toss"><div class="die" id="die">${Object.entries(FACES).map(([n, f]) => html`<div style="transform: ${f[2]} translateZ(45px)">${Array.from({ length: 9 }, (_, c) => PIPS[n].includes(c + 1) ? html`<i></i>` : html`<span></span>`)}</div>`)}</div></div>`,
  acts: () => html`<div class="picks">${Array.from({ length: S.rules.dice_sides }, (_, i) => html`<button data-pick="${i + 1}" aria-label="Bet on ${i + 1}">${i + 1}</button>`)}</div>`,
  mount() {
    this.turn = [0, 0];
    $("acts").onclick = e => {
      const pick = Number(e.target.closest("[data-pick]")?.dataset.pick);
      if (pick) quick("dice", pick, async r => {
        const from = this.turn, spin = (base, aim) => base + 720 + ((aim - base) % 360 + 360) % 360, at = (t, up) => `translateY(${up}px) rotateX(${t[0]}deg) rotateY(${t[1]}deg)`;
        const to = this.turn = [spin(from[0], FACES[r.outcome][0]), spin(from[1], FACES[r.outcome][1])];
        await $("die").animate([{ transform: at(from, 0) }, { transform: at([(from[0] + to[0]) / 2, (from[1] + to[1]) / 2], -60), offset: .45 }, { transform: at(to, 0) }], { duration: ms(1200), easing: "cubic-bezier(.3, .2, .3, 1)", fill: "forwards" }).finished;
        return `A ${r.outcome}. ${won(r)}`;
      });
    };
  },
};
GAMES.rps = {
  name: "Rock paper scissors", pays: "Pays 3x",
  odds: "A win pays 3x. The house takes ties.",
  stage: () => html`<div class="throw"><div><span>You</span><img id="you" src="${picture("rock")}" alt="Rock"></div><div><span>House</span><img id="house" src="${picture("rock")}" alt="Rock"></div></div>`,
  acts: () => html`${["rock", "paper", "scissors"].map(p => html`<button class="primary" data-pick="${p}">${cap(p)}</button>`)}`,
  mount() {
    $("acts").onclick = e => {
      const pick = e.target.closest("[data-pick]")?.dataset.pick;
      if (pick) quick("rps", pick, async r => {
        const hands = [$("you"), $("house")];
        const show = (h, what) => { h.src = picture(what); h.alt = cap(what); };
        for (const h of hands) show(h, "rock");
        await Promise.all(hands.map(h => h.animate([{ transform: "none" }, { transform: "translateY(-26px)" }, { transform: "none" }], { duration: ms(280), iterations: 3 }).finished));
        show(hands[0], pick); show(hands[1], r.outcome);
        return r.paid ? `${cap(pick)} beats ${r.outcome}. ${won(r)}` : pick === r.outcome ? `Both ${pick}, and the house takes ties. ${won(r)}` : `${cap(r.outcome)} beats ${pick}. ${won(r)}`;
      });
    };
  },
};
GAMES.lottery = {
  name: "Lottery", pays: "One ticket each", stakes: false,
  odds: "One ticket each per draw, paid from your bank. Nobody can buy better odds.",
  side: () => short(S.casino.lottery.pot),
  stage: () => html`<div class="big" id="pot" ></div><p id="draw-note"></p>`,
  acts: () => html`<button class="primary" id="go"></button>`,
  mount() { $("go").onclick = () => play(async () => { apply(await post("/api/casino/lottery", {})); say("Ticket bought. Good luck.", "win"); }); },
  draw() {
    const l = S.casino.lottery;
    count("pot", l.pot);
    put($("draw-note"), html`${plural(l.entrants, "ticket")} in draw ${l.draw}${l.draws_at ? html`, which runs in <b data-clock="lottery"></b>` : ""}.`);
    $("go").disabled = l.entered;
    $("go").textContent = l.entered ? "You're in this draw" : `Buy a ticket for ${money(l.price)}`;
  },
};
GAMES.tictactoe = {
  name: "Tic-tac-toe", pays: "One against one, in Discord", stakes: false,
  odds: "Best of three against another member. The winner takes both bets, less 5%.",
  stage: () => html`<p style="max-width: 46ch; text-align: center">You play this one in Discord, where your opponent is. Use <b>/tictactoe</b> with a member and a bet, or leave the member out and let anyone take you up on it.</p>`,
};
// A table you walked away from is marked, whichever game it is.
for (const [key, g] of Object.entries(GAMES)) {
  const side = g.side;
  g.side = () => playingNow(key) ? "Your turn" : side?.() ?? "";
}
