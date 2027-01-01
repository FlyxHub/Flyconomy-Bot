# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

A Discord economy bot built on discord.py 2.7 with `aiosqlite` persistence. Members bank virtual
dollars, mine "Flyxcoin", and gamble. Every member-facing command is a **hybrid command**: it works
as `/balance` and as `$balance` from one definition.

Version 2 is a rewrite of a single 679-line `econBot.py` (git history, commit `8e9226e`). The rewrite
kept every feature and the original database file. `README.md` has the full command and economy
reference; don't duplicate it here.

## Commands

```powershell
.\scripts\setup.ps1              # venv + editable install + .env  (-Force to rebuild)
.\scripts\run.ps1                # run the bot        (-LogLevel DEBUG)
.\scripts\check.ps1              # ruff + mypy + pytest  (-Fix, -Coverage)
```

Run a single test with the venv interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_economy.py::TestRoulette -q
.\.venv\Scripts\python.exe -m pytest -k migration -q
```

`check.ps1` runs every check even after one fails, so a single pass reports everything.

## Workflow

Commit and push after every change, without waiting to be asked. Stage only the files the change
actually touched, write a message that follows the existing commit style (short, present tense,
explains the why), and push straight to `main` — this repo has no branch-protection or review step
that would make that unsafe.

## Architecture

`src/flyconomy/` — `__main__` (entry point) → `bot.py` (client) → `cogs/` (commands) over
`database.py`, with `economy.py` and `blackjack.py` holding the rules, `views.py` the interactive
buttons, `ratelimit.py` the abuse throttle, `guide.py` the member guide's text, and `config.py`
the settings. The lottery adds two
tables in migration 3, the jackpot two more in migration 5, head-to-head matches one in
migration 6, wallet security one in migration 7, the published guide one in migration 8,
self-reset history one in migration 9, the daily interest ledger one in migration 10, and the
market's regime plus the daily Flyxcoin buying ledger one in migration 11, and the
dashboard's price and balance history two in migration 12, and held one-player board stakes
one in migration 13, bounties one in migration 14, the weekly tournament two in
migration 15, achievements two (`career`, `achievements`) in migration 16, and closed seasons
two (`seasons`, `season_standings`) in migration 17, and worn titles one in migration 18, and
what each member's Flyxcoin cost one (`flx_basis`) in migration 19; the
`bank` table is still untouched. Anything that moves coins has to move their cost in the same
transaction (`_add_basis`, `_take_basis`), or the profit it reports drifts. A
member with no `security` row is level 0, so that migration writes no rows at all — a per-member
level that defaults to zero needs a table and a `LEFT JOIN`, not a sixth column on `bank`.
Head-to-head games share `MatchView` (escrow settlement) and `MatchChallengeView` (the offer) in
`views.py`, which are deliberately game-blind: a second one is a rules module, a board view, and
a command. Tic-tac-toe is the only one right
now, so `tests/test_matches.py` covers that shared half against it.

Three invariants hold the design together. Breaking one is how this codebase regresses:

1. **The rules modules import nothing from `discord`.** Every tunable number and every pure rule
   lives in `economy.py`, or in `blackjack.py` for that one ruleset, and is unit tested without a
   gateway. New game logic goes there, not in a cog. A ruleset big enough to carry its own types
   earns its own module beside them; anything smaller belongs in `economy.py`.

2. **Money moves in SQL, never read-modify-write in Python.** Every balance change is a relative
   update with the guard in its own `WHERE` clause:
   `SET wallet = wallet + ? WHERE user = ? AND wallet + ? >= 0`. A `rowcount` of 0 means the guard
   refused it, which becomes `InsufficientFundsError`. Compound moves (`steal`, `transfer_crypto`,
   `buy_crypto`) run inside `_transaction()`. Version 1 lost updates and allowed negative balances
   precisely because it read into Python first — don't reintroduce that pattern.

3. **Errors are translated in one place.** `bot.describe_command_error` maps an exception to a
   member-facing string for both slash and prefix paths. A new command inherits cooldown,
   permission, and insufficient-funds messages for free. Do not add per-command `@cmd.error`
   handlers; version 1 needed one per command and they drifted.

## Database

One table, inherited verbatim from version 1 and **not to be renamed or reordered**:

```sql
bank(wallet INTEGER, bank INTEGER, crypto INTEGER, miner INTEGER, user INTEGER)
```

Schema state lives in SQLite's `user_version` pragma. To change the schema: add a migration function
at the bottom of `database.py`, register it in `_MIGRATIONS` under the next integer, and bump
`SCHEMA_VERSION`. Migrations are forward-only and must be safe to re-run — a partly upgraded database
retries from the last version that finished. Migration 2 is the one that runs against a real v1
database; it merges duplicate `user` rows before adding the unique index.

`tests/test_migrations.py` builds a genuine v1 database with `make_v1_database()` and asserts nothing
is lost. Keep that passing.

## The owner's dashboard

`cogs/api.py` serves the website in `data/site/` and the JSON it reads, from inside the bot, on one
port and one origin, switched on by `dashboard_enabled`. It is one page: every address in
`SITE_PATHS` answers with `index.html`, and `app.js` works out what to draw from the path. `app.js`
holds the frame and every page that is not a game, `games.js` the games, and `city.js` the skyline
behind every page. No build step. The files are served as immutable under a hash of their
contents, so a new one goes in `SITE_FILES` or it is a 404. The pictures are rendered by
`art/studio.py` in Blender, all under the city's own light: violet, with one gold lamp. Each game
and section has a still and a clip of about a second: the movement, a pause of `HOLD`, and the
movement backwards. Pointing at a picture (or scrolling it to the middle of a phone) plays it to
the pause, and leaving jumps to the same frame in the other half, because a browser cannot play a
video backwards. The cut-outs are stills. Every still and clip is saved again
in smaller sizes and `fill` gives a box the smallest that covers it, because a browser shrinks a
big picture into jagged edges; a coin that is only ever small has no lettering for the same reason. The winged F on the coin, the chips and the trophy is traced from the server's logo.
`site_file` answers `Range` requests because Safari plays no video without them. Gold is
kept for the viewer, their money, and the one thing on a page to press; green and red mean only
money. A season ends in the billions, so no number may assume its width: `money` is exact up to a
trillion, `fit` is exact but short on a phone (tables, the header), `count` sets the `--n` that
shrinks a headline figure to its box, and in a table the name gives way, never the amount. The city is the leaderboard drawn in WebGL2: one tower per member, as tall as their net
worth, gold for the viewer, and nothing in it comes from anything but the overview, so it cannot
show a member more than the leaderboard does. It stops drawing when it is off screen or the tab is
hidden, halves its frame rate when only the water is moving, and is a single still under reduced
motion, which every other animation here honours too. A win's light goes out only after `finish`
or `settle` has shown the result. A new game needs a scene there and its
name in `SITE_CLIPS`; `test_every_game_has_a_picture` fails without one. Names come from Discord, so markup is only
ever built through the escaping ``html`` template there. It is in the bot's process because the
database is: SQLite must not be shared over a network or opened by a second writer. Visitors
**sign in with Discord** (OAuth2, `identify` scope; the `guard` middleware in `make_app`), and
the role is worked out on every request in `Api._viewer`: `bot.is_owner` — the same check
`$market` makes — is the admin, a member of any server the bot is in is a viewer, anyone else is
refused at the callback rather than on the next page load, which would loop through Discord.
Sessions are an in-memory dict, so a restart signs everyone out. The `Host` allow-list
(`dashboard_url`'s host plus `is_local_host`) and the no-framing headers stay as a second lock
behind the session cookie. `Settings` refuses a plain-`http://` `dashboard_url` anywhere but
loopback, since the cookie is only `Secure` over HTTPS; the tunnel in front is what speaks it, so
the guard redirects on the proxy's `X-Forwarded-Proto` and sends HSTS. Three things are load-bearing.
**A member's overview leaves out the regime, `ticks_left`, and the live mines boards on the
server**; the page's own `/owner` address and menu link only tidy the owner's tools away. The regime is what the
rule under Anti-abuse forbids anywhere a member can see, and a face-up board is a solved one, so
hiding them in the browser would be no protection at all — `TestMemberView` in
`tests/test_api.py` pins it. A new owner-only field goes behind `viewer.admin` in `overview`, not
behind a CSS class. The market endpoint refuses a non-owner with 403. And its market buttons go
through `admin.steer_market`, the same function `$market` calls, so a run armed from the web is
the same run as one armed from Discord. Don't give the web its own copy. The event
buttons follow the same rule through `Events.start_announced`, which the scheduler and
`$startevent` share. History is written by the market tick
(`Database.record_history`): the price every tick, balances hourly, sharing one `at` so net worth
is always valued at the price of its own snapshot. Hourly is the history, not the present: the
overview also carries the economy's live totals, valued at the same price as the rest of that
response, and every snapshot-based chart ends on that live point. Without it a leaderboard's
change and its amount, or the supply legend and the coins-held figure, describe different
moments and the page contradicts itself. The activity
feed is not worked out from balances: `Database.activity` is a short in-memory list that each money move
adds to once it has gone through, so a line can only describe something that happened. It is lost on
a restart, and `purge_user` drops the member's lines. History is thinned in SQL to a few hundred
points, or a season's would be megabytes. The
countdowns read each scheduled job's own `tasks.Loop.next_iteration`, not the settings, so they
can only show the time the bot will actually act. The live mines panel serves every board in
play with its mines face up, read from `Gambling.live_mines` (a `WeakSet`, so a settled board needs
no cleanup); it is the answer to a live round, so it sits on `/owner` with the market buttons.

`POST /api/act` is everything a member does on the site that is not a game: opening an account,
mining, begging, upgrading, trading, titles, the tournament. Each calls what the command calls and
shares its cooldown, for the reason the slots timer below does.

Members also **play every game on the site**, at `/play/<game>` over `/api/casino/*`. Each game's logic lives once, in the cog, and both the command and the page
call it: the instant games through `Gambling.play_*` (which stake, roll, and settle, and return a
`Bet` for the caller to describe), the multi-press tables through `deal_blackjack`/`deal_mines`/
`deal_crash`, the jackpot through `ante_jackpot`, the lottery through `Lottery.enter`, a race and a
heist through `open_derby`/`back_runner` and their heist twins. A web table
is the casino's own view, simply never posted, so the held wager, reset marker, rake, tournament
score, and idempotent settle all come along without a copy. Don't give the web its own game
logic. That is also why the slots timer moved off the command and into `play_slots`: a command
cooldown would have given the page a second, separate five minutes. Three things are the web's
own. `table_state` is all that stands between the browser and a solved board, so it sends what
the embed shows and nothing more -- no unturned mine, no hole card, no crash point while the
rocket climbs; `TestCasinoTables` pins it. A race's winner is held to the same rule by
`TestCasinoRounds`. A view's timeout only starts when Discord posts it, so
`Api._expire` runs `on_timeout` itself once the player goes idle -- without it an abandoned web
table would hold its stake until a restart. And a crash round's tick looks only every couple of
seconds, so `Api._table` calls `CrashView.check_bust` on every read, or a polling page would show
the rocket climbing past its crash point. Every web action spends the shared rate limit the way a
command does; a table move doesn't, because a button press in Discord doesn't either. And a
deposit or withdrawal made on the page is posted to the announcement channel
(`Api._announce_bank`): `$withdraw` answers in a channel everyone can see, which is how a robber
learns a wallet just filled up, so a silent web withdrawal would make the page the safe way to
carry cash. Results on the page are posted for the same reason -- a game in Discord is played
in front of everyone, win or lose -- but only when they move `casino_win_announce_min` or more
either way, so a busy page cannot flood the channel; every web settle (an instant bet, a move, a
natural on the deal, the idle timeout) goes through `_announce_result`,
and `_announced` keeps a table from being posted twice. `TestCageAnnouncements` pins both.

## The member guide

`data/economy-guide.md` inside the package is the guide members read, and `cogs/guide.py`
publishes it: posted to `settings.guide_channel_id` on startup, then edited in place whenever the
text changes. Four things about it are load-bearing.

**It ships as package data, not in `docs/`.** The Dockerfile copies only `pyproject.toml`,
`README.md`, and `src/`, and installs the wheel — a guide kept in `docs/` could be edited forever
without the running bot ever seeing it. This bit once: `.gitignore` had an unanchored `data/` for
the runtime database directory, which also matched `src/flyconomy/data/`, and because hatchling
honours VCS ignore rules the guide was silently dropped from the wheel while every test passed.
The rule is anchored to `/data/` now. Verify a packaging change by building the wheel and looking
inside it, because no test can see this.

**An unchanged section costs no API call.** Each posted message is stored with a checksum of its
text in the `guide` table, so a restart that finds the guide current does nothing at all. Without
that, a crash-restart loop would rewrite the channel on every boot.

**Order beats efficiency.** A new Discord message lands at the bottom of the channel, so anything
that would leave the sections out of reading order — a section added or removed, a message
deleted, the channel changed — reposts the guide whole rather than patching the one that differs.
`_is_reusable` is the single place that decision is made; editing in place is only safe when the
stored rows line up exactly with the sections that exist now.

**A section is capped at 2,000 characters, which is what actually limits adding a game.** Each
section is one Discord message, so a section near the cap cannot absorb another paragraph. Adding
mines pushed the casino section to 2,744 and the fix was to split it in two — the games, then what
they cost — rather than to cut the explanation. The `N of M` numbering in the separators is
decorative and `guide.load_sections` ignores it, so splitting needs no code change, but members
read those numbers: renumber them anyway. A split also adds a section, which by the rule above
reposts the guide whole rather than editing it.

**The guide is prose, so only a test stops it lying.** `tests/test_guide.py` fails if a member
command exists that the guide never names, or if a tuned figure (security and miner prices, max
bet, daily cap, ticket price, starting bank, transfer tax) no longer appears in the text. Retuning
the economy therefore fails the build until the guide is retuned too, which is the point — a stale
guide tells members the wrong odds and nothing else notices. Adding a member-facing command means
adding it to the guide in the same commit.

## Conventions

- **Adding a command:** put it in the cog it belongs to, decorate with `@commands.hybrid_command`,
  and give it a docstring — the docstring becomes both the `$help` text and the slash description.
  Annotate numeric arguments with `commands.Range[int, 1]` so Discord rejects bad input client-side
  and negative bets stay impossible.
- **Owner commands stay prefix-only** (`@commands.command` in `cogs/admin.py`). A slash command is
  published to every member, including those who can't run it. `$sync` republishes the tree. They
  all work in a DM with the bot, which needs nothing special — no command in that cog carries a
  guild-only check, and `is_owner` takes a `User` as happily as a `Member`.
  `$market bull|bear|neutral` is additionally `hidden`, so it is absent from `$help` even for the
  owner: the rest of the cog is merely uninteresting to a member, while knowing the market can be
  steered changes how a run reads. It arms `economy.start_run` and moves no price itself, so a triggered run is drawn from
  the same length distribution and plays out through the same tick as a spontaneous one, and the
  creator's run DM does not fire for it. `neutral` is `economy.end_run`, and moves no price
  either: it clears the regime and leaves the calm tick's snapback to haul the price home over
  the two or three ticks `economy.flx_snapback_ticks` counts, which is the same walk home a run
  that reached its goal takes. Putting the price back by hand would be a jump no tick can produce,
  and a cancelled run has to be indistinguishable from a finished one for the same reason a
  triggered one has to be indistinguishable from a spontaneous one. That command is only safe
  because `FLX_DAILY_BUY_CAP` exists — crash, buy, pump, sell is worth $489M over a season with
  the cap and $4.09 quadrillion without it. Don't keep one without the other.
- **`self.rng`** on `BaseCog` is the random source for game outcomes, so tests can seed it.
- **Interactive components** live in `views.py`. Keep the button callbacks trivial: each one calls an
  `apply_*` coroutine that takes no `Interaction`, then redraws. **Discord caps an action row at
  five components**, and a select menu fills a row on its own — this is a hard API limit, not a
  discord.py one, and dropping the embed does not change it. A message holds five such rows, so
  25 components is the whole budget. Design a board to those numbers rather than against them:
  tic-tac-toe's nine squares are three rows of three, where the wrap *is* the
  grid. A Connect 4 was built here and then removed over exactly this — seven columns wrapped two
  buttons onto a second row, and narrowing the board to five to fit made it a worse game than the
  one people expected. Mines is the case where the budget set the board size outright: it is
  played on 25 tiles everywhere else, but 25 buttons *is* all five rows, leaving nowhere for Cash
  Out, so the board here is 4x4 and the fifth row is the button. A board's controls are part of
  its budget — count them before designing the board. That split is what lets
  `tests/test_views.py` drive a whole hand against a real database with no gateway. A view that
  moves money must be idempotent — a click and a timeout can both reach it, so `BlackjackView.settle`
  guards with a `_settled` flag.
- Each cog decorator carries `# type: ignore[arg-type]`: discord.py's hybrid decorators are typed for
  pyright and mypy infers `Never` parameters. The ignores are narrow on purpose — mypy runs strict.

## The season

The economy runs a calendar year and is reset each January, so every balance
question is really "does this stay readable for 365 days".

**Only one thing ever compounded, and it is capped.** The daily interest pays a percentage of the
bank; at 10% a day that is 1.28e15 over a year. `DAILY_PAYOUT_CAP` (and `settings.max_daily_payout`)
bounds one account's payout for one day, which leaves the rate untouched while the bank is small and
turns growth into a straight line above that. Every other source — begging, mining, starting funds —
is linear and cannot run away inside a fixed season.

**The daily payout is a scheduled job, not a command.** It runs at
`settings.daily_payout_time` in `settings.timezone` and pays *every row in `bank`*, so nobody claims
it and nobody misses it. Three things are load-bearing. Idempotency is enforced by the primary key
on `daily_payouts(day)` rather than by a check in Python: `Database.pay_daily_interest` claims the
day and moves the money in one transaction, so a restart seconds after the tick cannot pay twice —
which is a real tightening, because the `commands.cooldown` it replaced lived in memory and every
restart handed everyone a fresh claim. The amount still comes from `economy.daily_payout`, never
from SQL: a bulk `SET bank = bank + MIN(bank / 10, cap)` would fork the rounding rule somewhere no
unit test can reach it. And the startup catch-up in `_before_interest_loop` backfills *today only*,
and only when the scheduled time has already passed — backfilling every missed day would turn a
week-long outage into a week of interest paid at once, which is the one shape the linear-growth
bound does not survive.

Because nobody claims it, `_announce_interest` posts the run to
`settings.lottery_announce_channel_id` — the lottery's channel, shared rather than given a second
setting, since it is the same "things the bot did on its own" feed. It carries the lottery's
contract with it: the money has already moved when the post is attempted, so it goes through
`BaseCog.resolve_channel` and an unreachable channel is logged rather than raised. A run that
credited nobody is not announced, or a quiet server gets "$0 across 0 accounts" every morning.

**Automatic payment changed who collects, not how much.** The cap is still per account per day, but
issuance now scales with the number of rows in `bank` rather than with how many members showed up,
and a row lasts forever. That is linear in accounts and capped per account, so it holds inside a
season — `tests/test_season.py` pins both halves, including a 500-account server nobody plays on.
The accepted cost is that an untouched account still grows all year, which makes a seeded second
account a straight multiplier on the only faucet that compounds, needing no attention after the day
it is seeded. That is a Discord-level problem, not an economy-level one.

**The season is closed at startup, never while running.** `$closeseason <year>` only records the
request and shuts the bot down; `FlyconomyBot._close_pending_season` does the work in
`setup_hook` before any cog loads. That ordering is the whole safety argument: a mines board or
jackpot round alive in memory across the wipe would rake last season's stake into the new pot, and
an instant bet between its stake and its payout would be paid into a fresh account. Three more
things are load-bearing. `Database.close_season` hands back everything in play before it ranks
anyone, in the wipe's own transaction. A new table must be put in `SEASON_TABLES` or in
`KEPT_TABLES` in `tests/test_season_close.py`, which fails until it is, because one leftover
$100,000 pot would decide a season everyone starts with $1,000. And `daily_payouts` is kept, or
today's interest could be paid twice. History is kept too: the graphs' queries start at the last
close instead.

**At New Year nobody has to ask.** `FlyconomyBot.new_year_close` says whether the year has turned
on an open season. Any start on January 1 checks it and closes the season there, and
`Admin.season_loop` only restarts the bot a second past midnight so that a start happens. Nothing
retries within a run, or a close that fails would restart the bot all day. It acts on January 1
only, because by January 2 people are playing in an economy nobody asked to wipe.
`season_auto_close` turns it off, which undoing a close on January 1 needs. The last lottery draw
is made at startup too, after the backup, so there is no moment to bet between it and the wipe.

**A sink is the safe direction.** `secure` is the counterweight added when robbery was driving
people away from the games: it buys down the odds a `rob` against you lands, costs bank money,
and returns nothing. Because it only ever destroys money it needs no cap, which is why a
defensive upgrade is a far cheaper thing to add than another faucet.

**A redistribution is the next safest, and `pay` is one, not a sink.** Its tax is paid back into the
economy rather than destroyed, so it does not shrink the supply the way `secure` does. It needs no
cap for a different reason than `secure` does: a transfer cannot create money either. Don't file it
under sinks.

**Before adding any income, ask whether it is a percentage of something that grows.** If it is, it
compounds, and it needs a cap. That single question is what `tests/test_season.py` exists to enforce:
it plays a full 365-day season on every commit and fails if the supply or the richest member leaves
sane bounds, or if growth stops looking linear.

## Anti-abuse

**The load-bearing invariant: no game may have a positive expected value.** A game that profits per
play is a money printer, and a rate limit only changes how fast it prints. `tests/test_antiabuse.py`
asserts this for every game and fails if a payout is retuned into positive territory — treat that
test as a spec, not as something to adjust until it passes.

Version 1's RPS refunded ties, which paid +33%; ties now go to the house, leaving it at exactly 0%.
That was the actual exploit behind "people spam games for guaranteed profit", not the missing rate
limits.

Three further layers, all in place because they cover different failure modes:

- **Faucet cooldowns.** `beg` creates money from nothing; its cooldown is the only thing bounding it.
  It sits at 60s so it earns less per hour than a maximum-level miner. Check that ratio before
  touching either number.
- **A reset is a faucet, and was the largest one.** `resetme` seeds a fresh account, so it belongs in
  the paragraph above rather than under "destructive commands". Ungated it paid `STARTING_BANK` per
  invocation with nothing but the shared rate limit in the way — about $2.1M an hour, which is what
  made "gamble everything, then start over" a strategy. It is deliberately still *never refused*:
  the bound is the payout, not a gate, because a member who has lost everything should meet a worse
  deal rather than an error message. Resets less than `RESET_CYCLE_SECONDS` apart form one chain and
  each seeds half the last (`economy.reset_seed`), so the chain is a convergent series — $1,750
  total, under a day of begging and under one capped `daily`, however many resets are in it. That
  sum, not any per-call limit, is what `tests/test_antiabuse.py` pins; a new schedule has to keep
  the series convergent. Four things are load-bearing. The chain is measured from the *last* reset,
  so it cannot be kept alive cheaply and then cashed out on the original clock.
  `Database.reset_account` writes the seeded `bank` row itself instead of leaving it to
  `ensure_account`, which would hand back the full starting bank on the member's next command. And
  the `resets` row is the one thing a self-reset does not delete, since a counter the reset clears
  always reads zero — it stores the *current chain length*, not a lifetime total, and
  `economy.chained_resets` applies the expiry on read because the stored row is stale until the next
  reset rewrites it. `purge_user` does clear it — that is the staff path, and a moderator undoing
  something is not a member working the schedule. And a reset forfeits whatever is still in play:
  `Database.stake` returns the account's `last_reset` as a marker, and `Database.pay_winnings`
  credits only while the row still carries it, guard in the `WHERE` clause. Without that, staking a
  wallet into a mines board, resetting for the seed, and cashing out into the fresh account made a
  reset cost nothing. A wager that debits through anything else pays out into whichever account
  exists when it settles, so a new game stakes through `Gambling._stake` and its view pays through
  `_PlayerView._pay_out`. A game played across button presses stakes through `Gambling._hold`
  instead, which also writes a `wagers` row: the board lives in memory, so without that row a
  restart mid-round destroyed the stake. `Gambling.cog_load` refunds every row, settling deletes
  it in the payout's own transaction, and a reset or purge deletes it too -- which is what keeps
  a purged member's board from founding a fresh account to pay into.
- **A shared rate limit,** in `BaseCog.cog_check` over `ratelimit.SlidingWindowLimiter`. Deliberately
  *not* per-command: a per-command cooldown is dodged by rotating between games, and cannot cover
  commands that refund their own cooldown when they decline to act (`mine` without a miner, `rob` on
  an empty wallet), which would otherwise loop for free.
- **The lottery pot only ever grows.** `BaseCog.rake` is handed the signed `stake - returned` on
  every wager, but `Database.add_to_pot` ignores non-positive amounts, so a
  player win contributes nothing and is never clawed back out of the pot — a lost hand can no longer
  cancel out an earlier win elsewhere. This is a deliberate, accepted departure from the stricter
  "net take" design: gross losses on a fair game are in principle farmable by churning it, since the
  house's *net* take from a fair game is zero but its *gross* rake from losses alone is not. It's kept
  this way anyway because member-facing pot integrity (a win should never shrink the jackpot) outweighs
  that narrow farming risk. Every game calls `Gambling._settle` exactly once per wager, *including on
  a loss with a multiplier of zero*, so the rake sees wins and losses both. Blackjack settles in
  `BlackjackView.settle` instead and rakes there. One entry per member per draw is enforced by a
  primary key, not by application code. The casino is no longer the pot's only source — half of
  every `pay` transfer's tax feeds it too — but the property that matters is unchanged: nothing
  ever takes money back out except a draw.
- **A table limit,** `settings.max_bet`, enforced in `Gambling._stake`. Every wager debits through
  that one method, so a new game cannot forget the cap. Check the limit *before* debiting, so a
  refused bet costs nothing. The jackpot is the one wager that cannot use `_stake`, because its
  ante and its entry have to move in one transaction; it calls `_check_limit` directly instead, and
  its Join button antes the opener's already-checked amount rather than taking a new one. Read the
  limit from `BaseCog.table_limit`, never `settings.max_bet`: it is $1,000,000 on December 31, the
  season's last day (`economy.table_limit`). `tests/conftest.py` pins the day, so the suite does
  not start failing on New Year's Eve.
- **Player-funded pots pay out less than they take in.** The jackpot has no house bankroll behind
  it: the pot is only ever the sum of its entries, and the winner takes it less
  `jackpot.HOUSE_CUT`, so a round can only shrink the supply. Weighting the odds by ante is safe
  *here* precisely because the entrants fund the pot themselves — the lottery forbids buying odds
  because its pot is fed by the house's rake instead. Don't carry either rule across to the other.
- **Money held across a live match always has a way back.** A head-to-head wager outlives the
  command that placed it: both stakes go into the `escrow` table when the challenge is accepted,
  and the board that decides them lives in a view in memory. Every way that view can end — a win, a
  draw, a resignation, a move timeout — routes through `MatchView.settle`, and the two ways it can
  *stop existing* are covered too: `Gambling.cog_load` refunds every hold at startup, and
  `purge_user` voids a match and refunds the opponent. A new game that holds money across turns
  needs all four paths, not three, which is why the settlement lives on the base class rather than
  in each game. Nothing is staked while a challenge is merely offered, which is what makes an
  unanswered or declined challenge cost nothing. An open challenge — one with no named opponent —
  can be pressed by several members at once, so accepting is serialized behind a lock in the view:
  without it two presses could both pass the "still open" check while the first was still awaiting
  its escrow, and the challenger would be staked twice for one seat.
- **A drawn game must not make the wager pointless.** Tic-tac-toe draws every time between players
  paying attention, so a single board would refund almost every match. It plays best of three with
  the first move swapping each board, and only a match where nobody slips three times over is
  called off. Board counts stay odd so the first-move advantage is shared as evenly as it can be.
  Before adding a game with a common draw, work out how often two competent members would actually
  move money — a game that mostly refunds is a game nobody plays twice.
- **A transfer redistributes; it must never mint.** `pay` is the one taxed flow whose tax is *not*
  destroyed: half goes to the lottery pot and half to `creator_tax_user_id` (destroyed while that
  is unset). That is only safe because a transfer creates nothing on the way in, so the supply can
  fall but never rise. The exploit to check for is a colluding pair, and the bound is that the most
  they can recover is the creator's half — so every pass costs them at least the pot's half, which
  `tests/test_antiabuse.py` pins for the worst case where one of the pair *is* the creator. All
  four legs (debit, credit, pot, creator) settle in one `_transaction()`, so the tax cannot be
  collected on a transfer that was refused. Note what the tax does not buy: it is not a brake on
  funnelling money into an alt, because `flx send` was already free before `pay` existed —
  `flx_cost` quotes one price to buyer and seller alike, so a round trip through coins costs
  nothing. Any rate above zero sends large transfers down that rail; what actually splits the two
  rails is that coins move in whole units, so Flyxcoin cannot carry less than one coin's price.
  Raising the rate steers nothing — reprice it only to change what the small rail costs.
- **The market is the one thing here that multiplies, and only a cap bounds it.**
  Every game is held in check by having no positive expected value. The market
  cannot be: the walk mean-reverts to a fixed anchor and `flx_cost` quotes one
  price to buyer and seller, so buying low and selling high is a round trip that
  completes on its own and pays a *percentage of the member's whole bank*. That
  is the compounding shape `DAILY_PAYOUT_CAP` exists to stop, and before
  `FLX_DAILY_BUY_CAP` nothing was stopping it — a season of casual band trading
  turned $100k into $84 trillion, and no test could see it because
  `tests/test_season.py` modelled no trading at all. It does now, and
  `TestTheMarketIsBoundedToo` fails if the cap stops being what holds the season
  together. Three things are load-bearing. The cap is **in coins, not dollars**,
  so a day's gain is bounded in absolute dollars rather than as a share of a
  balance, which is what makes the season linear; a dollar cap would let a rich
  member buy the same *value* every day and compound anyway. Only **buying** is
  capped — selling is bounded already by what a member bought or mined, and
  selling must not refund the day's allowance or churning would dodge the cap
  entirely. And `flx_purchases` survives `reset_account` while `purge_user`
  clears it, exactly like the `resets` row: a limit a member can clear by
  resetting is not a limit.
- **Nothing member-facing names the regime.** `flx info` once carried a `Market: Bull run` field,
  which meant a member never had to notice a run — the one thing the market asks of them.
  `embeds.circulation_embed` takes the price rather than the whole `MarketState` so the regime
  cannot leak back in, and `tests/test_bot.py` fails if that embed ever says "bull", "bear", or
  "run" again. The status ticker's price and last move is the tell members are meant to read; the
  creator's run DM is the one exception and is a perk, not a mechanic.
- **A run needs state; a wider shock is not a run.** `next_flx_market` takes and
  returns a whole `MarketState` because mean reversion erases a one-tick spike
  within the hour — raising `FLX_VOLATILITY_PERCENT` gives a noisier flat line,
  never a trend. Reversion is *suppressed but not zero* during a run, so the
  trend meets a pull that grows with distance and the run decelerates under its
  own weight; that is why a run needs no separate size cap and why the bounds
  are a backstop rather than the mechanism. Set it to zero and a run rides the
  bound for its whole length.
- **A run's trend is a sign bias, not a drift.** The first version added a
  steady `FLX_RUN_DRIFT_PERCENT` under a symmetric shock, and the arithmetic of
  that is unavoidable: a drift small enough not to pin the ceiling still leaves
  roughly a third of a bull run's ticks red, so it read as a choppy market that
  happened to end higher. `FLX_RUN_WITH_TREND_PERCENT` biases *which way the
  shock points* instead (85% with the run), and the magnitude is drawn
  `triangular` with its mode at the maximum so the moves that land are mostly
  large ones. Down-ticks fell from 37% to 16% and the median run tick roughly
  doubled. Three things are load-bearing. The bias may never reach 100 — a run
  that cannot tick against itself is free money, because timing the exit stops
  being a decision. A stronger trend needs something to stop it short of the
  ceiling, or it just pins it, which is the one failure the deceleration
  argument above does not survive. That is `flx_run_goal`'s job (below), which
  is why `FLX_RUN_REVERSION_PERCENT` is back at 1 and runs draw 16–36 ticks,
  after a spell at 4 and 8–24 when the brake had to do it. And the brake stays below the calm pull, or "suppressed during a
  run" stops being true — `tests/test_economy.py` pins that, the down-tick
  share, the large-move share, and the share of runs that reach a bound.
  Retuning the shock means re-checking all four, and re-describing the run in
  the guide, which quotes both the tick size and the bias.
- **A run ends by arriving, not by running out of ticks.** `flx_run_goal` is
  what makes a run land *near* a bound. Nothing else does, and no amount of
  tuning substitutes: the shock bias points the price at an equilibrium around
  $100,000, so inside the band a bull tick is still worth about +3% at $18,000
  and neither the suppressed reversion nor the clamp is bending it. On ticks
  alone a run's peak was just a function of the length it drew — a median peak
  of $15,800, one in seven anywhere near the ceiling, and one in eleven sat
  clamped against $20,000 for a median 12% of its length. With the goal, 84%
  peak between $18,000 and $20,000 and none reach the bound.
  `FLX_RUN_TARGET_PERCENT` is set to 80 rather than nearer 100 for a reason
  worth keeping: a run stops *at* $18,000, so the largest tick that can follow
  lands at $19,440 and the clamp is unreachable by arithmetic rather than by
  luck — `test_a_run_cannot_reach_its_bound_by_arithmetic` is that proof, and
  raising either the goal or `FLX_RUN_VOLATILITY_PERCENT` without re-checking
  it puts runs back on the ceiling. The tick deadline stayed, demoted to a
  backstop that fires for about one run in six; that minority is the only thing
  keeping a run from being a quantity a member can price in advance, so don't
  narrow `FLX_RUN_MIN_TICKS`/`FLX_RUN_MAX_TICKS` to make runs more consistent.
  Both directions run off the same goal and the same snapback, and
  `tests/test_economy.py` parametrises every run property over the two rather
  than checking bull and trusting the symmetry — the band is lopsided ($10,000
  of room above the anchor, $5,000 below), so symmetric code does not by itself
  give symmetric behaviour. It happens to here: a bear lands at $5,850 against
  its $5,000 floor and comes home in two ticks. The one asymmetry left is that
  a bear reaches its goal 94% of the time against a bull's 83%, because the
  same shock covers the shorter distance to $6,000 in fewer ticks; that is why
  `test_some_runs_still_fall_short` is pinned at the low bar and not the
  measured one.
  The season figure is unmoved at $65M against a $10B ceiling either way:
  `FLX_DAILY_BUY_CAP` and the band bound the market, not the shape of a run.
- **The calm pull is a threshold, not one rate.** `FLX_MEAN_REVERSION_PERCENT`
  (5%) applies inside `FLX_CALM_BAND_PERCENT` of the anchor and
  `FLX_SNAPBACK_REVERSION_PERCENT` (60%) outside it. The second exists because
  a run's aftermath was longer than the run: the gentle pull took a median 37
  ticks -- three hours -- to give back a climb that took one, so the shape a
  member actually saw was a spike followed by an afternoon of sag they could
  buy into. It is three ticks now, and a run reads as a spike. The obvious
  alternative is a pull that ramps with distance, and it does not work: a ramp
  is weakest over the last and slowest stretch, so even a steep one still took
  seven ticks. A threshold is also why this is invisible in normal play -- a
  quiet market is inside the band 98% of ticks and never feels it, which
  `tests/test_economy.py` pins alongside the time home. Note the side effect
  worth keeping in mind: the calm band is now genuinely tight, so buying a dip
  between runs is close to pointless, and a run is the only time the market is
  worth trading. That is the intended shape, not an accident. The creator's run DM rides on
  `creator_tax_user_id` and is a perk, not a mechanic: the run is stored before
  the DM is attempted, and the cap above is what keeps the information from
  being worth anything.
- **A game where the player picks when to stop needs a flat edge, not a good average.** Crash and
  mines both hand the stopping decision to the player, so it is not enough that the game loses
  money on average over some assumed behaviour: *every* stopping rule has to meet the same edge,
  or the best one is a strategy, and a strategy on a game the house is meant to win is a faucet
  with extra steps. Mines gets there the same way crash does, by paying
  `(1 - HOUSE_EDGE) / P(survive)` — so turning over exactly `k` tiles returns 97% for every `k`
  and every mine count, and the mine count buys variance rather than edge. `tests/test_mines.py`
  enumerates all eight mine counts at every depth rather than sampling, and
  `tests/test_antiabuse.py` restates the bound where the other games' are. A payout schedule that
  is merely negative *on average* is not the same property and does not substitute.
- **The Derby and the Heist are house games that members share.** `rounds.py` holds both.
  Everyone stakes against the house, so nobody can hand anybody else a result, which is why they
  report to the tournament while matches and the jackpot do not. Four things are load-bearing.
  Every seat is a held wager, so a restart refunds it, and it settles once through
  `views.settle_house_wager`, the same function every button game pays through. A race's winner is
  drawn only once betting has closed and the animation is made up to fit, so nothing can leak it
  and the odds are the card's rather than the animation's. A heist room is a fair bet whichever
  route it takes and the edge comes off once, so voting, walking out and being outvoted all return
  96%. And phases end by the clock through `advance()`, never by the tick, so a page polling a
  round and Discord redrawing it cannot disagree. One of each runs at a time, server-wide.
- **A player-chosen multiplier needs a cap, and the cap is not decoration.** Mines' schedule is
  fair at every depth, which means a cleared eight-mine board fairly pays 12,484x — $1.2B at the
  table limit, a fifth of the season's supply ceiling, from one press. `mines.MAX_MULTIPLIER`
  (100x) is the whole bound on that, exactly as crash's 20x is on its tail, and the argument that
  it is safe is the same one: clamping only ever pays a deep board *less* than fair, so it raises
  the realized edge and can never push it negative. Two things follow. Because pressing past the
  cap is strictly losing, `MinesView` cashes out on the player's behalf when a board reaches it
  rather than leaving a button up that can only take money — a capped game has to stop being
  playable at the cap, or the cap becomes a trap instead of a bound. And the game's *own* timeout
  cashes out rather than busting, because the player choosing to stop is a stopping rule the edge
  already covers, so honouring it concedes nothing; an untouched board is refunded outright.
- **A bounty is a transfer, so it is priced like one.** `bounty` hands money to whoever next robs
  the target, which makes it `pay` with a robbery in the middle. `BOUNTY_FEE_RATE` must stay at
  or above the transfer tax, or a colluding pair routes transfers through bounties on each other
  instead, and the fee is destroyed rather than split, so posting one is a sink.
  `tests/test_antiabuse.py` pins both. It pays out only inside `Database.steal`, in the theft's
  own transaction, so a refused robbery never collects. It survives the target's `reset_account`
  (a bounty a member could clear by resetting would be none) and `purge_user` refunds the
  posters, since a purged account can no longer be robbed.
- **The weekly tournament scores only games against the house.** `tournament.py` holds the
  rules; the score is reported by the casino itself, from the two places every house wager
  settles (`Gambling._settle` and `_PlayerView._pay_out`), through
  `Database.record_tournament_play`. A new house game inherits that by settling through either.
  Matches and the jackpot deliberately do not report: they are decided by other members, so a
  pair of alts could hand one of them a score by losing on purpose. `MIN_WAGERED` is what stops
  an entrant who never plays winning on zero while the field drifts below it, since every house
  game loses on average. The pot is only its own fees and pays out less, so `settle_due`
  catching up every missed week is safe in a way the interest's backfill is not. The winner is
  chosen inside `settle_tournament`'s transaction, which is also why a reset or purge a moment
  earlier cannot be paid from a stale read; the result row's primary key stops a second settle.
- **A defense may never become an immunity.** Wallet security lowers `rob`'s success rate and
  nothing else — the top level still lets one robbery in ten through, and `rob_success_percent`
  clamps a level off the end of the table back onto it. A wallet that cannot be robbed removes
  the reason to `deposit` at all, and casino stakes come out of the wallet, so the wallet has to
  stay the risky place to keep money. Price a defense so it is a season-long goal (the whole
  track is over a month of capped dailies, which `tests/test_antiabuse.py` asserts) and never
  let one pay anything back.

`RateLimitedError` subclasses `commands.CheckFailure` on purpose. discord.py's `Bot.invoke` only
dispatches `CommandError` subclasses to an error handler, so a plain exception raised from a cog
check reaches the member as silence plus a logged traceback.

## Events and achievements

**Server events may never touch a game's payout.** `events.py` boosts only the linear
faucets (`beg`, `mine`, a supply drop) or tilts `rob`, which redistributes. A "lucky hour"
at the casino would be a positive-EV game for an hour, which the invariant under
Anti-abuse forbids. With no event running, `events.roll_beg` and `events.roll_rob` draw
the same random numbers the plain rules do, and `tests/test_events.py` pins that, so a
quiet server is unchanged. The running event is in memory on the Events cog; commands
ask `BaseCog.event`.

**Achievements pay nothing, and that is what makes them safe.** Several are farmable
with an alt; a badge that paid would be a faucet priced by how easy its milestone is.
Every one is a stat reaching a goal (`achievements.earned`), read from the `career`
counters beside the account as it stands. Counters are bumped inside the transaction
that earns them (`steal`, `award_lottery`, `settle_escrow`, `record_house_play`, ...),
so a refused move counts nothing. Awarding happens in one place,
`views.announce_achievements`, called from the bot's `after_invoke` hook and from
`_PlayerView._pay_out` for button games -- a new achievement needs a catalogue row and,
if no counter exists for it, one `_add_career` call. Like the `resets` row, both tables
survive `reset_account` and are cleared by `purge_user`.

**A secret badge is left out on the server too.** `/api/profile` sends an unearned one as
"Secret badge" with no name, goal, or progress. What a game must report for itself (a green pocket,
a first-tile mine) goes to the settle call as a `feats` keyword; what a bet earns by its size or
hour alone comes from `achievements.bet_feats`.

The dashboard serves profiles from `/api/profile`, not the overview, so the five-second poll
does not carry them. A viewer's own is full; anyone else's (opened from a leaderboard row)
is condensed **on the server** -- earned badges only, no career, no progress -- for the same
reason the regime is left out of a member's overview rather than hidden by the page.

## Preserved quirks

- **`always_mine_user_ids`** exists because version 1 hardcoded one Discord user ID for guaranteed
  mining. It's now a config setting rather than a literal in the source.
- **Coinflip and dice look generous but are exactly fair.** Dice returns 6x on 1-in-6 odds, which is
  an edge of zero. Don't "fix" them.

Games added since the rewrite carry a **deliberate, documented house edge**. Where the outcome
space is small enough, the tests enumerate it rather than sampling: `test_economy.py` walks all 216
slot spins and all 2,652 war hands and asserts the exact return. Blackjack's edge depends on player
strategy, so `test_blackjack.py` bounds it by simulation across several strategies instead of
asserting one figure. Retuning a payout fails those tests until the expected value is updated in
both the test and the README.

What was *not* preserved is listed in the README's "What changed in version 2" table — off-by-one
mine odds, the missing `00` pocket, negative bets, and robbing yourself were all fixed.
