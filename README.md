# Flyconomy Bot

Flyconomy Bot is a Discord economy game. Members earn and bank virtual dollars,
mine a fictional cryptocurrency called Flyxcoin, gamble in a small casino, and
compete on a net-worth leaderboard.

Every command works two ways: as a slash command, such as `/balance`, and as a
classic prefix command, such as `$balance`.

## Contents

- [Features](#features)
- [Before you begin](#before-you-begin)
- [Create a Discord application](#create-a-discord-application)
- [Set up the bot on Windows](#set-up-the-bot-on-windows)
- [Deploy the bot with Docker Compose](#deploy-the-bot-with-docker-compose)
- [Run the dashboard](#run-the-dashboard)
- [Upgrade from version 1](#upgrade-from-version-1)
- [Configuration reference](#configuration-reference)
- [Command reference](#command-reference)
  - [Banking and income](#banking-and-income)
  - [Flyxcoin](#flyxcoin)
  - [Casino](#casino)
  - [Tic-tac-toe](#tic-tac-toe)
  - [Jackpot](#jackpot)
  - [Lottery](#lottery)
  - [Weekly tournament](#weekly-tournament)
  - [Server events](#server-events)
  - [Achievements](#achievements)
  - [Owner commands](#owner-commands)
- [The member guide](#the-member-guide)
- [Economy reference](#economy-reference)
  - [Currency](#currency)
  - [Miner levels](#miner-levels)
  - [Wallet security levels](#wallet-security-levels)
  - [Casino payouts](#casino-payouts)
  - [Keeping the economy honest](#keeping-the-economy-honest)
  - [Surviving a season](#surviving-a-season)
  - [Closing a season](#closing-a-season)
  - [The market is the only place money multiplies](#the-market-is-the-only-place-money-multiplies)
  - [Steering the market](#steering-the-market)
  - [Transfers](#transfers)
  - [The lottery](#the-lottery)
  - [Creator tax](#creator-tax)
  - [Blackjack](#blackjack)
  - [Crash](#crash)
  - [Mines](#mines)
  - [Flyx Derby](#flyx-derby)
  - [The Heist](#the-heist)
  - [Slot machine paytable](#slot-machine-paytable)
- [Develop and test](#develop-and-test)
- [Architecture](#architecture)
- [Troubleshoot](#troubleshoot)
- [What changed in version 2](#what-changed-in-version-2)

## Features

- **Banking.** Members hold cash in a wallet and a bank account. Wallet cash can
  be stolen; banked cash cannot.
- **Income.** Members beg for small amounts, earn daily interest worth 10% of
  their bank balance, or rob another member's wallet. The interest is paid
  automatically to every account each morning; there is nothing to claim.
- **Wallet security.** Members buy levels of security to make a robbery against
  them less likely to land, so playing the casino out of a wallet does not mean
  leaving it undefended.
- **Flyxcoin.** Members buy a miner, upgrade it to improve their odds, mine
  hourly, and buy, sell, or send coins. The price moves on its own every 5
  minutes on a bounded random walk that occasionally breaks into a bull or bear
  run, and the bot's status shows it live as a `FLX: $10,340 ▲2.1%` stock
  ticker. Buying is capped at 100 coins a day per member.
- **Casino.** Blackjack with hit, stand, and double-down buttons, a mines board, a crash
  multiplier to cash out of, plus a slot machine, card war, coin flip, rock
  paper scissors, dice, and American roulette.
- **Jackpot.** A player-funded pot anyone can ante into for a minute, then one
  entrant wins the lot. Odds are the share of the pot you paid for, so a bigger
  ante wins more often at exactly the same edge.
- **Tic-tac-toe.** Played against another member for money, on a board made of
  buttons. The only game of skill here, and the only one where you are playing
  a person rather than the house.
- **Lottery.** A pot fed by entry fees, a share of the casino's winnings, and
  half the tax on every `pay` transfer, drawn on a schedule. One entry each, so everyone has the same chance.
- **Weekly tournament.** Members buy in, and the best net result at the house's
  games over the week takes the pot. Player-funded, so it only redistributes.
- **Bounties.** Pay to have someone robbed: the next successful `rob` against
  them collects the bounty on top of the cash.
- **Server events.** Every few hours the bot announces an hour of Gold Rush,
  Charity Drive, or Crime Wave, or drops a briefcase of cash for the first
  member to grab.
- **Achievements.** 45 badges, seven of them secret, for milestones across the whole economy, shown
  as emoji on `balance` and in full, with progress, on the dashboard.
- **Leaderboards.** Rankings by total net worth and by undeposited wallet cash.

## Before you begin

You need the following:

- **Python 3.13 or later.** Download it from
  [python.org](https://www.python.org/downloads/). The Docker image runs
  Python 3.14.
- **A Discord application** with a bot user. The next section walks you through
  creating one.
- **Docker Engine 24 or later** with the Compose plugin, if you plan to deploy
  to a Linux host.

## Create a Discord application

Do this once, before your first run.

1. Go to the
   [Discord developer portal](https://discord.com/developers/applications) and
   click **New Application**.
2. Open the **Bot** tab, then click **Reset Token** and copy the token. Discord
   shows the token only once. Treat it like a password: anyone who has it
   controls your bot.
3. On the same tab, under **Privileged Gateway Intents**, turn on both of the
   following, then click **Save Changes**:

   - **Message Content Intent**, so the bot can read `$` prefix commands.
   - **Server Members Intent**, so the bot can resolve a member from a name.

4. Open **OAuth2 > URL Generator**. Under **Scopes**, select `bot` and
   `applications.commands`. Under **Bot Permissions**, select **Send Messages**,
   **Embed Links**, and **Read Message History**.
5. Open the generated URL in a browser and invite the bot to your server.

The `applications.commands` scope is what lets the bot publish slash commands.
If you invited the bot before without that scope, invite it again using the new
URL. You don't need to remove the bot first.

## Set up the bot on Windows

Use this path for local development and testing.

1. Clone the repository and change into it:

   ```powershell
   git clone https://github.com/FlyxHub/Flyconomy-Bot.git
   cd Flyconomy-Bot
   ```

2. Run the setup script:

   ```powershell
   .\scripts\setup.ps1
   ```

   The script creates a virtual environment in `.venv`, installs the bot and its
   development dependencies, and copies `.env.example` to `.env`.

   If PowerShell refuses to run the script, either unblock it for the current
   session with `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, or
   run it directly with
   `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1`.

3. Open `.env` and set your token:

   ```ini
   FLYCONOMY_DISCORD_TOKEN=your-token-here
   ```

4. Set `FLYCONOMY_DEV_GUILD_ID` to your test server's ID. Slash commands synced
   to a single server appear immediately, whereas a global sync can take up to
   an hour to reach every client. To copy a server ID, turn on **Developer Mode**
   in Discord under **Settings > Advanced**, then right-click the server and
   select **Copy Server ID**.

5. Start the bot:

   ```powershell
   .\scripts\run.ps1
   ```

   The bot logs `Connected as ...` when it is ready. Press <kbd>Ctrl</kbd>+<kbd>C</kbd>
   to stop it.

To confirm the bot works, type `/balance` in your server. Discord opens the
command picker as you type.

### Windows script reference

| Script | What it does |
| --- | --- |
| `.\scripts\setup.ps1` | Creates `.venv`, installs dependencies, and prepares `.env`. Pass `-Force` to rebuild the virtual environment from scratch, or `-Python <path>` to choose an interpreter. |
| `.\scripts\run.ps1` | Runs the bot. Pass `-LogLevel DEBUG` to trace gateway activity. |
| `.\scripts\check.ps1` | Runs the linter, the type checker, and the tests. Pass `-Fix` to apply automatic fixes, or `-Coverage` for a coverage report. |

## Deploy the bot with Docker Compose

Use this path for production on a Linux host.

1. Clone the repository onto the host and change into it:

   ```bash
   git clone https://github.com/FlyxHub/Flyconomy-Bot.git
   cd Flyconomy-Bot
   ```

2. Run the deploy script:

   ```bash
   ./scripts/deploy.sh
   ```

   The script installs the Docker Compose plugin if it is missing, creates
   `.env` from `.env.example` on first run, restricts its permissions, and
   runs `docker compose up -d --build`. Re-run it any time, including after
   `git pull`, to rebuild and restart.

3. Set your token in `.env`, then re-run the script:

   ```bash
   $EDITOR .env
   ./scripts/deploy.sh
   ```

   Leave `FLYCONOMY_DEV_GUILD_ID` empty in production so slash commands sync
   globally. Leave `FLYCONOMY_DATABASE_PATH` alone; Compose overrides it to a
   path on the data volume.

4. Confirm it connected:

   ```bash
   docker compose logs -f
   ```

To run the steps yourself instead of the script, create `.env` from
`.env.example`, run `chmod 600 .env` because the file holds your bot token,
then run `docker compose up -d --build`.

### Operate the deployment

| Task | Command |
| --- | --- |
| Follow the logs | `docker compose logs -f` |
| Restart the bot | `docker compose restart` |
| Stop the bot | `docker compose down` |
| Upgrade to the latest code | `git pull && ./scripts/deploy.sh` (or `git pull && docker compose up -d --build`) |
| Open a shell in the container | `docker compose exec bot sh` |

The container restarts automatically unless you stop it explicitly, runs as an
unprivileged user with a read-only root filesystem, and drops the ability to
gain new privileges.

### Back up the database

The database lives on the `flyconomy-data` Docker volume, so it survives image
rebuilds. Back it up on a schedule:

```bash
docker compose exec bot sh -c 'cat /data/bot.db' > "backup-$(date +%F).db"
```

To restore a backup, stop the bot, copy the file back into the volume, and start
the bot again:

```bash
docker compose down
docker run --rm -v flyconomy-bot_flyconomy-data:/data -v "$PWD":/backup alpine \
    cp /backup/backup-2026-08-28.db /data/bot.db
docker compose up -d
```

SQLite in write-ahead logging mode keeps recent writes in a `bot.db-wal` file
alongside the database. Stopping the bot first, as in the preceding commands,
checkpoints that file so the copy is complete.

## Run the dashboard

The dashboard is the bot's website, for you and for every member of the
server. Members sign in with Discord and can do there nearly everything they
can do in chat, from the same account.

- **Home** shows your net worth and its history, what is on right now (the
  Heist, the Derby, the lottery, the jackpot, the tournament), and buttons to
  mine and beg. Beside it are the leaderboard and what everyone else is up to.
  Someone with no account can open one here.
- **Flyxcoin** is the market: the price over a day, a week, a month, or the
  season, your position and profit, and a panel that buys and sells at the same price and
  daily limit as `/flx buy` and `/flx sell`.
- **Economy** charts all the money on the server, split into banks, wallets, and
  Flyxcoin, and the share held by the richest 10%. Below them are the
  full ranking, the tournament standings, and the open bounties.
- **Shop** lists every miner and wallet security level with its price and what it
  does, and sells you the next one at the same price as `/upgrade` and `/secure`.
- **Hall of Fame** keeps the final standings of every closed season.
- **A profile** for every member has their balances, badges, title, and
  trophies. Your own adds your career, your progress toward each badge, and the
  choice of title. The bot leaves
  other members' careers and progress out of what it sends.
- **Games** lists every game, and each has its own page: the Derby, the Heist, blackjack,
  mines, crash, roulette, slots, the jackpot, war, coinflip, dice, rock paper
  scissors, and the lottery. Tic-tac-toe needs an opponent in Discord, so its
  page explains how to challenge one.

Each game plays through the same code as its Discord command: the same wallet,
table limit, rate limit, tournament scoring, and achievements. The timers are
shared too, so a slot spin, a `/mine`, or a `/beg` in Discord counts on the page.
The bot sends only what the Discord message would show, so unturned tiles stay
hidden, the dealer's second card stays face down, and neither the crash point
nor a race's winner is known until the round is over. A member has one
multi-press game (blackjack, mines, or crash) on the table at a time; an idle
one ends after the same timeout as in Discord, and a restart refunds it.

A race, a heist, or a jackpot is one round for the whole server, on the page and
in Discord at once. One started on the page goes up in the announcement channel.
Without that channel a race or a heist is played on the page alone, and a
jackpot is refused.

Deposits and withdrawals made on the page are announced in the announcement
channel, the same as `$deposit` and `$withdraw` answer in public, so the page is
no safer place to carry cash than Discord. So are wins and losses worth at least
`FLYCONOMY_CASINO_WIN_ANNOUNCE_MIN` either way ($10,000 by default); smaller
ones are left out so a busy page cannot flood the channel. The page's own list
of what is going on shows them all, and starts empty when the bot restarts.

You, the bot's owner, get one more page, **Owner**: buttons that do what
`$market bull|bear|neutral` does, buttons that start a server event the way
`$startevent` does, and every mines board in play with its mines face up. The
bot leaves all of that out of what it sends a member, so there is nothing in the
site for them to dig out. Someone who shares no server with the bot is turned
away at sign-in.

Behind every page is a city with one tower for each member, as tall as their net
worth, and yours in gold. Point at a tower to see whose it is, or press it to open
their profile. A win sends light through the windows from the winner's tower.

The site works on a phone and follows the system's reduced-motion setting.

The bot serves the dashboard itself, on port 8765, so there is nothing else
to run. On the bot host:

1. Put HTTPS in front of port 8765 with a Cloudflare Tunnel or a reverse
   proxy on the bot host, pointed at `http://localhost:8765`. The hop from the
   tunnel to the bot stays on this machine, so it can be plain HTTP.
2. In the [Developer Portal](https://discord.com/developers/applications),
   open the bot's application, go to **OAuth2**, copy the **Client Secret**,
   and add a redirect of `https://dash.example.com/callback`, using the
   dashboard's public address.
3. Add these to `.env`:

   ```
   FLYCONOMY_DASHBOARD_ENABLED=true
   FLYCONOMY_DASHBOARD_CLIENT_SECRET=<the client secret>
   FLYCONOMY_DASHBOARD_URL=https://dash.example.com
   ```

4. Run `./scripts/deploy.sh`.
5. Open `https://dash.example.com` and sign in with Discord.

The bot refuses to start with the dashboard on and no client secret, rather
than serve it without a sign-in. It also refuses a `FLYCONOMY_DASHBOARD_URL`
that is plain `http://` anywhere but `localhost` or `127.0.0.1`, because the
session cookie would then cross the network unencrypted and anyone in between
could sign in as whoever it belongs to. Leave `FLYCONOMY_API_BIND` at its
default of `127.0.0.1`, so the tunnel is the only way in from outside.

A visitor who reaches the public address over plain HTTP is redirected to
HTTPS (the proxy's `X-Forwarded-Proto` header says which they used), and every
page carries `Strict-Transport-Security`, so their browser never tries plain
HTTP again.

Sign-ins last a week and are kept in memory, so restarting the bot signs
everyone out. Signing back in is one redirect, since Discord remembers that
you agreed the first time. Whether someone is the owner or a member is checked
on every request, so leaving the server locks them out at once.

The dashboard answers to the host in `FLYCONOMY_DASHBOARD_URL`, an IP address,
`localhost`, a bare machine name, or a `.local` name, and refuses any other
hostname. A website you visit can point a domain it owns at your network;
the sign-in already keeps it out, since your session cookie belongs to the
dashboard's own address, and this refusal is a second lock.

Graphs begin when the bot first runs with this version. Before that, the bot
kept no history. Each market tick records the price, every five minutes.
Every balance is recorded once an hour. A `$purge` deletes the member's
history. A self-reset keeps it, so the reset shows on the graph.
[Closing a season](#closing-a-season) starts the graphs again from that moment;
the older records stay in the database.

## Upgrade from version 1

Version 2 reads the database that version 1 wrote. The `bank` table keeps its
original name, columns, and column order, and no data is discarded.

1. Stop the old bot.
2. Back up `bot.db`. Copy it somewhere outside the repository.
3. Put the database where version 2 expects it:

   - On Windows, `.\scripts\setup.ps1` copies a `bot.db` found in the repository
     root to `data\bot.db` and leaves the original in place as a backup.
   - On Linux with Docker, copy the file onto the volume:

     ```bash
     docker compose up -d --no-start
     docker cp bot.db flyconomy-bot:/data/bot.db
     docker compose up -d
     ```

4. Start the bot. It applies pending migrations at startup and logs each one.

The bot tracks schema state in SQLite's `user_version` pragma, so migrations run
once and are safe to restart. The migration that runs against a version 1
database adds a unique index on `bank.user`. If the old bot ever wrote two rows
for the same member, the migration merges them: it sums the cash and coins and
keeps the higher miner level, then logs a warning naming the member.

Version 2 refuses to start against a database written by a newer build than
itself, rather than risk corrupting it.

## Configuration reference

The bot reads settings from environment variables, or from a `.env` file in the
working directory. Every variable is prefixed with `FLYCONOMY_`.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `FLYCONOMY_DISCORD_TOKEN` | Yes | None | Bot token from the Discord developer portal. |
| `FLYCONOMY_DATABASE_PATH` | No | `data/bot.db` | Path to the SQLite file. Parent directories are created. |
| `FLYCONOMY_COMMAND_PREFIX` | No | `$` | Prefix for classic text commands. Slash commands ignore it. |
| `FLYCONOMY_TIMEZONE` | No | `America/Chicago` | IANA timezone for embed timestamps, the daily interest, and the lottery draw time. |
| `FLYCONOMY_LOG_LEVEL` | No | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |
| `FLYCONOMY_MAX_DAILY_PAYOUT` | No | `10000` | Ceiling on one account's daily interest. This is what bounds a season. |
| `FLYCONOMY_SEASON_AUTO_CLOSE` | No | `true` | Close the season and wipe the economy at midnight on January 1, in `FLYCONOMY_TIMEZONE`. See [Closing a season](#closing-a-season). |
| `FLYCONOMY_DAILY_PAYOUT_TIME` | No | `08:00` | 24-hour clock time the daily interest is paid, in `FLYCONOMY_TIMEZONE`. |
| `FLYCONOMY_LOTTERY_TICKET_PRICE` | No | `10000` | Cost of one lottery entry. |
| `FLYCONOMY_LOTTERY_RAKE` | No | `0.25` | Share of the casino's net winnings added to the pot. |
| `FLYCONOMY_LOTTERY_DRAW_TIME` | No | `18:00` | 24-hour clock time the lottery draws each day, in `FLYCONOMY_TIMEZONE`. |
| `FLYCONOMY_LOTTERY_ANNOUNCE_CHANNEL_ID` | No | None | Channel for the bot's announcements: each draw's winner, the daily interest run, server events, the tournament result, and deposits, withdrawals, big results, and jackpot rounds from the casino page. Unset skips them, and turns off spontaneous events and jackpots opened from the page. |
| `FLYCONOMY_CREATOR_TAX_RATE` | No | `0.05` | Share of the casino's net winnings paid to `FLYCONOMY_CREATOR_TAX_USER_ID`, carved out of the share the lottery rake leaves for destruction. |
| `FLYCONOMY_CREATOR_TAX_USER_ID` | No | None | The creator: credited with the creator tax, and DMed when a Flyxcoin run starts. Unset disables both, regardless of the rate. |
| `FLYCONOMY_TRANSFER_TAX_RATE` | No | `0.05` | Share of a `pay` transfer withheld as tax. Half feeds the lottery pot, half goes to `FLYCONOMY_CREATOR_TAX_USER_ID`. Capped at `0.5`. |
| `FLYCONOMY_GUIDE_CHANNEL_ID` | No | None | Channel the bot posts the member guide to and keeps updated. Unset publishes nothing. |
| `FLYCONOMY_MAX_BET` | No | `100000` | Table limit: the most a member may stake on one wager. Raised to $1,000,000 on December 31. |
| `FLYCONOMY_CASINO_WIN_ANNOUNCE_MIN` | No | `10000` | Smallest profit or loss from a game on the casino page that is announced in the announcement channel. |
| `FLYCONOMY_MAX_FLX_BUY` | No | `100` | Ceiling on the Flyxcoin one member may buy in a day. This is what bounds the market over a season. |
| `FLYCONOMY_RATE_LIMIT_ACTIONS` | No | `6` | Game commands a member may run per window. |
| `FLYCONOMY_RATE_LIMIT_SECONDS` | No | `10` | Length of that window, in seconds. |
| `FLYCONOMY_DEV_GUILD_ID` | No | None | Server to sync slash commands to. Set it while developing; leave it empty in production. |
| `FLYCONOMY_ALWAYS_MINE_USER_IDS` | No | Empty | Comma-separated user IDs whose mine attempts always succeed. |
| `FLYCONOMY_DASHBOARD_ENABLED` | No | `false` | Serves the [dashboard](#run-the-dashboard) on port 8765. Needs the two settings below. |
| `FLYCONOMY_DASHBOARD_CLIENT_SECRET` | With the dashboard | None | The OAuth2 client secret of the bot's application, for the Discord sign-in. |
| `FLYCONOMY_DASHBOARD_URL` | No | `http://localhost:8765` | The address the dashboard is opened at. Must be `https://` unless it is `localhost`. `<this>/callback` must be a redirect in the Developer Portal. |
| `FLYCONOMY_API_HOST` | No | `127.0.0.1` | Interface the dashboard listens on. Compose sets `0.0.0.0` inside the container. |
| `FLYCONOMY_API_BIND` | No | `127.0.0.1` | Compose only: the host interface the dashboard is published on. |

The bot validates settings before it connects and exits with code `2` when a
value is missing or malformed, naming the field that failed.

## Command reference

Run any command as `/name` or as `$name`. The prefix is configurable, and
mentioning the bot works as a prefix too.

### Banking and income

| Command | Description |
| --- | --- |
| `balance [member]` | Shows wallet, bank, Flyxcoin, miner level, wallet security, and net worth. Defaults to you. Alias: `bal`. |
| `deposit [amount]` | Moves money from your wallet to your bank. Defaults to your whole wallet. Alias: `dep`. |
| `withdraw [amount]` | Moves money from your bank to your wallet. Defaults to your whole bank balance. |
| `beg` | Pays $1 to $100 half the time. Cooldown: 60 seconds. |
| `rob <member>` | Takes a random share of a member's wallet. Lands half the time against an undefended wallet, less against a secured one. Cooldown: 1 hour. |
| `bounty <member> <amount>` | Puts a bounty on a member, paid from your bank. 10% is destroyed as a fee; the next successful `rob` on them collects the rest. Bounties stack, never expire, and survive the target's `resetme`. Minimum $100. |
| `bounties` | Ranks the 10 largest open bounties. |
| `pay <member> <amount>` | Sends bank money to another member, minus a 5% transfer tax. Minimum $100. Alias: `transfer`. |
| `secure` | Raises your wallet security one level, paid from your bank balance. Alias: `security`. |
| `leaderboard` | Ranks the top 10 members by net worth. Alias: `lb`. |
| `title [badge]` | Wears one of your badges or season trophies beside your name. Leave it empty to take it off. |
| `halloffame [season]` | Shows how a finished season ended. Alias: `hof`. |
| `wallets` | Ranks the top 10 undeposited wallets, which are the best robbery targets. |
| `resetme` | Deletes everything you own and seeds a fresh account. Never refused, but resets in a row seed less each time: $1,000, then $500, then $250, then nothing. Leave it 24 hours and the next one is worth $1,000 again. |

### Flyxcoin

| Command | Description |
| --- | --- |
| `mine` | Mines Flyxcoin with your miner. Requires a miner. Cooldown: 1 hour. |
| `upgrade` | Raises your miner one level, paid from your bank balance. |
| `flx` | Shows the current Flyxcoin price, how much is in circulation, and what it is worth. It deliberately does not say whether a run is on; see [Steering the market](#steering-the-market). |
| `flx buy [amount]` | Buys Flyxcoin with bank money, up to 100 a day. Defaults to as many as you can afford within that. |
| `flx sell [amount]` | Sells Flyxcoin into your bank. Defaults to everything you hold. |
| `flx send <member> <amount>` | Sends Flyxcoin to another member. |
| `flx pnl` | Shows what your Flyxcoin cost, your profit if you sold it now, and your profit from sales this season. Uses average cost: mined coins cost nothing, and sent coins keep what the sender paid. |

As a slash command, the bare `flx` form is `/flx info`.

### Casino

Every game stakes money from your wallet.

| Command | Description |
| --- | --- |
| `coinflip <heads\|tails> <bet>` | Returns 2x your stake on a correct call. Alias: `cf`. |
| `rps <rock\|paper\|scissors> <bet>` | Returns 3x your stake on a win. The house takes ties. |
| `dice <1-6> <bet>` | Returns 6x your stake on a correct call. |
| `roulette <red\|black\|0-36\|00> <bet>` | Returns 2x on a color and 35x on a single pocket. |
| `blackjack <bet>` | Deals a hand against the dealer, with buttons to hit, stand, or double down. Alias: `bj`. |
| `crash <bet>` | A multiplier climbs from 1.00x. Press Cash Out before it crashes to lock in the payout. |
| `mines <bet> [mines]` | Turn over tiles on a 4x4 board for a rising multiplier. One mine ends the round. Not to be confused with `mine`, which mines Flyxcoin. |
| `derby <bet> [runner]` | Calls a race and posts the card, or backs a runner in the one that is open. Alias: `race`. |
| `heist <bet>` | Gathers a crew to rob a vault five rooms deep, or joins the one gathering. Walk out any time after the first room. |
| `slots <bet>` | Spins three reels. Three of a kind returns 9x to 55x, and exactly two stars or two gems returns 2x. Cooldown: 5 minutes, shared with the casino page. Alias: `slot`. |
| `war <bet>` | Draws a card against the dealer. The higher card returns 2x, and a tie is returned. |
| `jackpot <ante>` | Antes into a shared pot that anyone can join for 60 seconds. One entrant wins it all. Alias: `jp`. |
| `tictactoe [member] <bet>` | Challenges a member to best-of-three tic-tac-toe, or leaves the offer open to anyone. Alias: `ttt`. |

### Tic-tac-toe

`tictactoe @member <bet>` challenges one member. Leave the member out and
`tictactoe <bet>` posts an open challenge instead, which the first member to
press **Accept** takes—useful when nobody in particular is around.

Nothing is staked until somebody accepts, at which point both stakes are taken
together and the board replaces the challenge on the same message. A challenge
nobody answers lapses after 60 seconds, and the member who made it can withdraw
it before then. You cannot accept your own challenge, and an open one is only
the challenger's to withdraw.

Who moves first is drawn rather than given to whoever typed the command,
because moving first is a real advantage.

The nine squares are nine buttons in three rows of three, so the grid you press
*is* the board: there is no picture of it to read, and a finished match leaves
the position on screen. X is red, O is blue, and the three squares that won
turn green.

**A match is best of three boards.** Tic-tac-toe between two people paying
attention is a draw every time, so a single board would refund both stakes and
leave the wager pointless. A drawn board is replayed with the first move
swapping sides, and the money follows the first mistake either player makes. If
all three boards are drawn the match is called off and both stakes go back,
which is the honest result for two players who never slipped.

The winner takes both stakes less a 5% cut. Either player can **Resign**, and a
player who does not move for 90 seconds forfeits.

Both stakes sit in escrow in the database while the match is played, so they
always have a way back:

- **A restart hands them back.** The board lives in memory, so any stake still
  held at startup belongs to a match nobody can finish.
- **A reset or a purge voids the match** and returns the opponent's stake,
  rather than awarding a pot against an account that no longer exists.

### Jackpot

`jackpot <ante>` opens a round and antes you into it. For the next 60 seconds
anyone else can join, either with the **Join** button, which antes the same
amount the round opened at, or with their own `jackpot <ante>` for a different
amount. When the timer runs out one entrant is drawn and takes the pot, less a
5% cut to the house.

The draw is weighted by ante: put in a quarter of the pot and you win a quarter
of the time. That makes every entrant's expected return the same 95% of what
they anted, whether they anted $100 or $100,000, so a bigger ante buys a bigger
share of the pot rather than better value.

Two rules keep it honest:

- **A round with only one entrant is refunded in full.** No cut is taken for a
  game nobody else showed up to.
- **One ante per member per round.** A second `jackpot` in the same round is
  refused rather than added to your first, which is what stops a member from
  stepping past the table limit one top-up at a time.

Antes live in the database while a round runs, so a restart mid-round hands
every ante back rather than losing it.

### Lottery

| Command | Description |
| --- | --- |
| `lottery` | Shows the pot, everyone entered, the ticket price, and the odds a ticket would buy you. |
| `lottery enter` | Enters the current draw. One entry per member, paid from your bank. |

As a slash command, the bare `lottery` form is `/lottery info`.

### Weekly tournament

| Command | Description |
| --- | --- |
| `tournament` | Shows this week's pot, the standings, where you stand, and last week's winner. |
| `tournament join` | Buys you into this week's tournament for $100,000 from your bank. |

A tournament runs for one ISO week, Monday to Sunday in the bot's timezone.
From the moment you join, every house game you settle (coinflip, dice, rps,
roulette, slots, war, blackjack, crash, mines) adds what it paid back less what
you staked to your score. At midnight starting Monday, the best score among
entrants who staked at least $100,000 over the week takes the pot, less a 5%
cut raked like any other house take.

- **Fewer than two qualifiers refunds every fee.** No cut is taken for a
  contest nobody else entered.
- **Head-to-head games and the jackpot don't count.** They are decided by
  other members, so a pair of accounts could hand one of them a score by
  losing on purpose. The house cannot be made to lose.
- **Sitting out cannot win.** Every house game loses on average, so the
  qualifier stops an entrant who never plays from winning on a score of zero.
- **A `resetme` forfeits your entry**, like anything else you have in play.

A week that ended while the bot was down is settled as soon as it starts
again. That catch-up is safe here, unlike for the interest, because the pot is only its own fees.

As a slash command, the bare `tournament` form is `/tournament info`.

### Server events

| Command | Description |
| --- | --- |
| `event` | Shows the server event running right now and when it ends. |

Every 20 minutes, while no event is running, the bot has a one-in-nine chance
of starting one in `FLYCONOMY_LOTTERY_ANNOUNCE_CHANNEL_ID` -- about one every
three quiet hours. Without that channel set, only `$startevent` starts them.

| Event | Lasts | Effect |
| --- | --- | --- |
| Gold Rush | 1 hour | `mine` yields 3x the Flyxcoin. |
| Charity Drive | 1 hour | `beg` never comes up empty and pays 2x. |
| Crime Wave | 1 hour | Every `rob` is 20 points more likely to land. The top security level still stops 70%. |
| Supply Drop | Up to 15 minutes | A button paying $2,500 to $10,000 into the wallet of the first member to press it. |

- **No event touches a game's payout.** A lucky hour at the casino would be a
  positive expected value for an hour. Events only boost the linear faucets or
  tilt robbery, which moves money between members rather than creating it.
- **A restart ends a running event.** It lives in memory; nothing is owed when
  one ends, so losing it costs nothing.

### Achievements

Members earn badges for milestones: bets settled, total staked, a 10x or 50x
win, a $1,000,000 score, robberies, a bounty, beating a top-security wallet,
winning the lottery, a jackpot, the tournament, or a tic-tac-toe match,
grabbing a supply drop, a top-level miner or wallet security, holding 100
Flyxcoin, and reaching $1,000,000 and $1,000,000,000 in net worth.

- **They unlock on their own.** The bot checks after every command and every
  button round, and announces a new badge in the channel it was earned in. A
  badge earned on the website is shown there instead.
- **`balance` shows them as emoji.** Your profile on the dashboard
  lists every badge with what earns it, how close you are, and how rare it is.
- **They pay nothing.** Several can be farmed with a second account, which is
  harmless only because a badge is worth nothing.
- **`resetme` keeps them,** and the career stats behind them. `$purge` clears both.

### Owner commands

These are prefix-only. A slash command appears in every member's command picker,
which is the wrong place to advertise a command nobody else can run.

| Command | Description |
| --- | --- |
| `$adminme` | Gives you the admin miner, level 999. |
| `$adminmine <amount>` | Adds Flyxcoin to your own account. A negative amount removes coins. |
| `$adjust <id> <wallet\|bank\|flx> <amount>` | Adds to a member's balance, taking the ID itself or a mention. A negative amount removes, and is refused if it would take the balance below zero. |
| `$reset <member>` | Deletes a member's account, resetting them to a new player. Clears their `resetme` history too, so their next self-reset seeds the full starting bank again. |
| `$purge <id>` | Deletes a user ID from every table, taking the ID itself or a mention. Use this for a row whose ID no longer resolves to a member, which `$reset` cannot take. |
| `$sync` | Republishes slash commands to Discord. Run this after adding or renaming a command. |
| `$draw` | Runs a lottery draw immediately instead of waiting for the schedule. |
| `$closeseason [year]` | Ends the season and wipes the economy for the next one. On its own it only describes what would happen; naming the year does it. See [Closing a season](#closing-a-season). |
| `$pot <amount>` | Sets the lottery pot to an exact amount, and reports what it was. For cutting back a pot inflated by abuse. |
| `$guide [repost]` | Publishes the member guide now instead of at the next restart. `repost` re-sends it, moving it to the bottom of the channel. |
| `$startevent <goldrush\|charity\|crimewave\|drop>` | Starts a server event now, in the announcement channel, or where you ran it when none is set. A timed event replaces any running one. |
| `$market <bull\|bear\|neutral>` | Starts a Flyxcoin run on demand, or calls a running one off. Hidden from `$help` as well as owner-only; see [Steering the market](#steering-the-market). |

Every prefix command works in a DM with the bot as well as in a channel, which
is the intended home of `$market`.

## The member guide

`src/flyconomy/data/economy-guide.md` is written for the people playing, not for
whoever runs the bot. Set `FLYCONOMY_GUIDE_CHANNEL_ID` and the bot posts it to
that channel on startup, then keeps it current on its own.

**Editing the file is the whole workflow.** Change the text, redeploy, and the
bot edits the messages it already posted. Nothing is copied and pasted, and the
channel is never a stale snapshot of an older economy.

- The file is split into one Discord message per block, on the `═══ n of n ═══`
  separator lines. The numbering in those lines is decorative—sections are
  published in file order, so inserting one never means renumbering the rest.
- Everything above the first separator is a note to whoever edits the file. It
  is never posted.
- Each block has to fit Discord's 2,000-character limit. `tests/test_guide.py`
  fails the build if one doesn't, so this is caught before a deploy rather than
  by a rejected message.

**An unchanged guide costs nothing.** Every posted message is stored with a
checksum of its text, so a restart that finds the guide already correct makes no
API calls at all—restarting the bot repeatedly cannot spam or churn the
channel.

**Order is never sacrificed to save an edit.** A new Discord message always
lands at the bottom of a channel, so anything that would leave the sections out
of order—a section added or removed, a message somebody deleted, a changed
channel—reposts the whole guide instead of patching it. Editing in place only
happens when the sections still line up exactly.

Run `$guide` to publish without restarting, or `$guide repost` to delete and
re-send it, which is how you move the guide back to the bottom of a channel that
has scrolled past it.

### Keeping the guide honest

A guide that lies about the odds is worse than no guide, and it lies silently.
`tests/test_guide.py` fails if a command exists that the guide never mentions,
or if the security prices, miner prices, maximum bet, daily cap, ticket price,
starting balance, transfer tax, or daily Flyxcoin buying limit in the code no
longer appear in the text—or if it stops describing the market's bull and bear
runs. Add a command or retune a number and the build tells you the guide needs
the same edit.

## Economy reference

### Currency

| Rule | Value |
| --- | --- |
| Starting wallet | $0 |
| Starting bank | $1,000 |
| Flyxcoin price | Starts at $10,000; buying and selling both trade at the current live price |
| Flyxcoin price range | $5,000 to $20,000 (50% to 200% of the starting price) |
| Flyxcoin price tick | Every 5 minutes: the price is pulled 5% of the way back toward $10,000, then moved up to 3% at random |
| Flyxcoin calm band | $9,000 to $11,000. Outside the band a calm tick pulls the price 60% of the way home instead of 5%, so a run's aftermath is over in about three ticks |
| Flyxcoin bull or bear run | One calm tick in 576, or about one run every two days, starts one. A run's ticks move up to 8%, 85% of them going the run's way, and mean reversion drops to 1% |
| Flyxcoin run length | A run ends when it reaches $18,000, or $6,000 for a bear, which takes about 15 ticks. A run that hasn't arrived by its deadline of 16 to 36 ticks ends there instead: about one bull run in six, and one bear run in sixteen |
| Flyxcoin daily buy limit | 100 coins per member per day, resetting at midnight. Selling and sending are uncapped |
| Net worth | wallet + bank + (Flyxcoin x the live Flyxcoin price) |

### Miner levels

`upgrade` pays from your bank balance and raises your miner one level. `mine`
runs once per hour.

| Level | Upgrade cost | Chance to mine a coin |
| --- | --- | --- |
| 0 | $100 | No miner |
| 1 | $5,000 | 1% |
| 2 | $20,000 | 5% |
| 3 | $100,000 | 10% |
| 4 | $500,000 | 15% |
| 5 | Maximum | 20% |
| 999 | Owner only | Always mines 10 coins |

### Wallet security levels

`secure` pays from your bank balance and raises your wallet security one level.
Security only changes how often a `rob` against you lands; it never changes how
much a successful one takes, and it never makes a wallet unrobbable.

| Level | Upgrade cost | A robbery against you succeeds |
| --- | --- | --- |
| 0 | $2,500 | 50% of the time |
| 1 | $15,000 | 40% of the time |
| 2 | $60,000 | 30% of the time |
| 3 | $250,000 | 22% of the time |
| 4 | $1,000,000 | 15% of the time |
| 5 | Maximum | 10% of the time |

Level 0 is exactly the rate `rob` always paid, so nobody is worse off than
before security existed. The whole track costs $1,327,500 and returns nothing,
which makes it the only upgrade that is a pure money sink.

Wallet security is not a substitute for `deposit`. Banked money cannot be
stolen at all, and the top level still lets one robbery in ten through. What it
buys is the ability to keep a bankroll in the wallet—where every wager is
staked from—without handing it to the first member who runs `wallets`.

### Casino payouts

Each game debits your stake when you place the bet, then credits the return in
this table if you win. The profit column is what you gain overall.

| Game | Win chance | Returned | Net profit | House edge |
| --- | --- | --- | --- | --- |
| Coin flip | 1 in 2 | 2x stake | 1x stake | 0% |
| Dice | 1 in 6 | 6x stake | 5x stake | 0% |
| War | 47.06%, plus a 5.88% tie | 2x stake | 1x stake | 0% |
| Slots | 1 in 6 | 2x to 55x stake | 1x to 54x stake | 4.17% |
| Roulette, color | 18 in 38 | 2x stake | 1x stake | 5.26% |
| Roulette, single pocket | 1 in 38 | 35x stake | 34x stake | 7.89% |
| Rock paper scissors | 1 in 3 | 3x stake | 2x stake | 0% |
| Blackjack | Depends on how you play | 2x stake, or 2.5x for a natural | 1x to 1.5x stake | 0.3% to 15.6% |
| Crash | Depends on when you cash out | Whatever multiplier you cash out at | Multiplier minus 1, times stake | 3%, flat at every cash-out target |
| Mines | Depends on when you cash out | The multiplier the board reached, up to 100x | Multiplier minus 1, times stake | 3%, flat at every depth and mine count |
| Derby | 5% to 32% by runner | 2.97x to 19x | 1.97x to 18x stake | 5%, flat across the card |
| Heist | Depends on when you walk out | What the rooms cleared are worth, up to 19x | Multiplier minus 1, times stake | 4%, flat on every route at every depth |
| Jackpot | Your share of the pot | 95% of the pot | Pot less your ante and the cut | 5%, flat at every ante size |
| Tic-tac-toe | However well you play | 95% of both stakes | Their stake, less the cut | 5% against an even opponent |

House edge is the share of each staked dollar the bot keeps on average. **No
game pays players more than its odds justify**, which is enforced by a test: if
you retune a payout into positive territory, the suite fails.

Rock paper scissors keeps its 3x win but no longer refunds a tie. Refunding the
tie is what made it pay +33%, and a game that profits per play cannot be fixed
by any rate limit.

### Keeping the economy honest

Three separate things stop members from farming the bot. They cover different
failure modes, so none of them substitutes for the others.

**No game has a positive expected value.** This is the one that matters. A game
that profits per play is a money printer, and slowing it down with a cooldown
only changes how long the printing takes. Every payout in
[Casino payouts](#casino-payouts) is either fair or favours the house, and
`tests/test_antiabuse.py` fails if that stops being true.

**Faucets are slower than mining.** `beg` is the only command that creates money
with no stake and no real limit, so its cooldown is what bounds it. At 60 seconds
it produces about $1,500 an hour, just under a maximum-level miner.

**A reset pays less every time it is used.** `resetme` seeds a brand new account,
which makes it a faucet like `beg`, and it was the fastest one in the game: it
paid the full $1,000 starting bank per invocation, about $2.1 million an hour at
the shared rate limit, which is what made gambling everything and starting over a
strategy rather than a loss.

It is still never refused—losing everything should be a bad day, not an error
message—so the bound is in the payout instead. Resets less than 24 hours apart
are one chain, and each link seeds half the one before: $1,000, then $500, then
$250, then nothing at all. A whole chain totals $1,750 however many resets are in
it, which is less than a day of begging and less than a single capped day's
interest.
The chain expires 24 hours after the *last* reset in it, so a member who leaves
it alone for a day is seeded in full again, and one who keeps resetting keeps
pushing that back.

The count is the one thing a reset does not delete, which is what makes the
schedule enforceable, and it lives in the database rather than in memory so a
restart cannot clear it. A moderator's `$reset` or `$purge` does clear it,
because staff undoing something is not a member working the schedule.

**A shared rate limit, not a per-command cooldown.** Every game command spends
from one budget of `FLYCONOMY_RATE_LIMIT_ACTIONS` per
`FLYCONOMY_RATE_LIMIT_SECONDS`, per member. A per-command cooldown would be
sidestepped by rotating between games, and it cannot cover a command that
refunds its own cooldown when it declines to act, such as mining without a miner.

**A table limit.** `FLYCONOMY_MAX_BET` caps a single wager. It stops a doubling
strategy from escalating without bound, and it bounds how much damage a
mispriced game could do before anyone notices. Bets above it are refused with a
message naming the limit; nothing is silently clamped, and a refused bet costs
nothing. Doubling down in blackjack can take a hand to twice the limit, which is
deliberate and matches how a real table works.

On December 31, in the bot's timezone, the limit is $1,000,000 all day as a
send-off for the season. It goes up and comes back down at midnight on its own,
and a higher `FLYCONOMY_MAX_BET` still wins.

**Defenses are bought, not earned.** `secure` is the one upgrade that pays
nothing back: every dollar it costs leaves the economy, and no level of it ever
makes a wallet unrobbable. A defense that could be farmed, or that ended
robbery outright, would be a worse problem than the one it was added to solve.

**Transfers move money without making any.** `pay` is taxed and the tax is
paid back into the economy rather than destroyed, so a transfer is a pure
redistribution: the supply never rises, and no pair of members can churn
transfers into a profit. See [Transfers](#transfers).

**A bounty is a transfer with a robbery in the middle.** Its 10% fee is
destroyed, which makes posting one a sink, and it is never cheaper than `pay`,
so a colluding pair gains nothing by routing money through bounties on each
other. It only pays out on a robbery that lands, against a wallet with cash in
it, so wallet security protects against bounty hunters too.

**The market is capped, because it is the one thing here that multiplies.**
Every game is bounded by having no positive expected value. The market cannot be
bounded that way, so it is bounded by a daily buying limit instead. See
[The market is the only place money multiplies](#the-market-is-the-only-place-money-multiplies).

A doubling strategy still ends most short sessions slightly ahead. That is
true of any fair game and cannot be designed away without making the games
unfair. What matters is the average, which is now zero or negative everywhere.

### Surviving a season

The economy is meant to run from one January 1 to the next and then be reset, so
the question is not whether it inflates but whether it stays readable for 365
days. It does, because **only one source ever compounded**.

The daily interest pays a tenth of your bank. A percentage of a growing number
is exponential: at 10% a day that is a factor of 1.28e15 over a year, which is
more money than everything else in the bot produces by fifteen orders of
magnitude. Every other source is linear, and linear cannot run away inside a
fixed season.

So the interest is capped by `FLYCONOMY_MAX_DAILY_PAYOUT`. Below ten times the
cap nothing changes, which is most of the early game; above it, growth becomes a
straight line.

Because nobody claims it, the run posts a notice to
`FLYCONOMY_LOTTERY_ANNOUNCE_CHANNEL_ID` naming the total paid and how many
accounts it reached—otherwise the only sign it happened is a balance that
went up. A run that credited nobody is not announced, and an unreachable
channel is logged rather than raised: the money has already moved by then, so
the post cannot be allowed to fail the payout or leave the day unrecorded.

The cap is **per account per day**, and stayed exactly that when the payout
became automatic. What automation changed is who collects: every row in `bank`
is paid rather than only the members who typed a command, and a row lasts
forever, so total issuance now scales with the number of accounts. That is
linear in accounts and capped per account, so it stays inside a
season—`tests/test_season.py` pins both halves, including a 500-account server
nobody plays on. It does mean an account left alone all year still grows, which
is what makes a seeded second account a straight multiplier on the only faucet
that compounds.

| | Total supply after 365 days | Richest member |
| --- | --- | --- |
| Uncapped | 51,428,843,900,457,344,083 | 43,341,997,375,060,885,477 |
| Capped at $10,000 | 44,793,883 | 19,264,866 |

Measured with `run_season(players=40)` from `tests/test_season.py`: a simulated
year with forty members, a third of them grinding. That file runs a season on
every commit and fails if the supply or the richest member leaves sane bounds,
or if growth stops looking linear.

To make a season shorter or longer, move the cap: it is very close to the only
number that decides how big the endgame gets.

### Closing a season

The bot closes the season by itself at midnight on January 1. If it was down at
midnight, it does so when it next starts, as long as it is still January 1.
After that day it never closes one unasked. It messages the owner with the
result. Set `FLYCONOMY_SEASON_AUTO_CLOSE=false` to close by hand only. Outside
Docker Compose, something has to start the bot again after it shuts down.

`$closeseason` ends the season by hand. On its own it says what would happen and changes
nothing. To go ahead, name the year: `$closeseason 2026`. Through the end of
January it closes the year before, so it works on either side of midnight on
New Year's Eve.

1. The bot restarts. The close runs as it starts, before any game, timer, or web
   page is up, so nothing can be in play. Docker Compose brings the bot back on
   its own; anywhere else, start it again by hand.
2. The database is copied to `season-<year>-<time>.db` beside the original. If
   the copy fails, nothing is wiped.
3. If anyone holds a ticket, the lottery draws one last time. With no entrants
   the pot is destroyed, because it belongs to nobody.
4. Every open bet, jackpot ante, match stake, tournament fee, and bounty goes
   back to whoever paid it, and the final standings are archived.
5. Every balance, coin, miner, security level, and reset history is wiped, and
   Flyxcoin goes back to $10,000. Steps 4 and 5 are one transaction, so a crash
   cannot leave the economy half wiped.

The bot then reports back where you ran the command, or to your DMs if it closed
the season by itself, and posts the top ten to
`FLYCONOMY_LOTTERY_ANNOUNCE_CHANNEL_ID`. Achievements, career stats, and past
tournament results are kept. An account is created again, with $1,000, the next
time its member plays.

To undo a close, stop the bot, copy the backup over the database, and start it
again. On January 1, set `FLYCONOMY_SEASON_AUTO_CLOSE=false` first, or the bot
closes the restored season as soon as it starts. With Docker Compose:

```bash
docker compose down
docker run --rm -v flyconomy-bot_flyconomy-data:/data alpine \
    cp /data/season-2026-20270101-000500.db /data/bot.db
docker compose up -d
```

### The market is the only place money multiplies

Every casino game here is held in check by the same property: no game has a
positive expected value, so playing more cannot make money on average. The
Flyxcoin market is not a game and cannot be checked that way.

The price mean-reverts toward a fixed $10,000 anchor, and `flx_cost` quotes one
price to buyer and seller alike. So buying below the anchor and selling above it
is a round trip that completes on its own and pays every time. Worse, it pays a
*percentage* of whatever bank the member brought to it—which is exactly the
compounding shape [`DAILY_PAYOUT_CAP`](#surviving-a-season) exists to stop, in
the one place nothing was stopping it.

Simulated over a full season, a member who buys under $9,000 and sells over
$11,000, checking on every tick, turns $100,000 into this:

| | Season-end net worth |
| --- | --- |
| No daily limit | $477,061,296,868,804 |
| **100 coins a day** | **$65,003,777** |
| `RICHEST_CEILING` in `tests/test_season.py` | $10,000,000,000 |

Each figure is the median of seven seeds, which vary by under 10%.

The limit is denominated in **coins rather than dollars** on purpose. A day's
profit is then bounded by coins times the widest possible price swing, which is
an absolute number of dollars rather than a share of a balance—so a season of
trading grows linearly instead of exponentially, whatever the trader is worth.
It also tightens on its own as the price rises, and cannot be dodged by waiting
for a dip.

**Only buying is capped.** A member can only sell coins they already bought or
mined, and both of those are bounded already, so a limit on selling would strand
holdings without bounding anything. Selling does not refund the day's allowance
either, or churning buy/sell all day would sidestep the cap entirely.

**It binds late and hits nobody else.** Reaching 100 coins in a day takes about
$900,000 of bank in one day. Below that the limit is invisible, and a member at
the $1,000 starting balance cannot buy a single coin at any price. The market is
already the rich end of the game; the cap changes nothing at the other end.

What the cap does **not** do is close the wealth gap. It compresses the top of
the distribution: in `run_season`, the best trader ends a season 13 times richer
than the best member who never trades, against 70 million times richer with no
cap. But the largest source of inequality in this economy is the lottery, which
is winner-take-all and pays its whole pot to one member. That is a separate
problem from this one.

### Steering the market

`$market bull` and `$market bear` start a Flyxcoin run on demand, and `$market
neutral` calls one off. It is owner-only like the rest of `cogs/admin.py`, and
additionally `hidden`, so it does not appear in `$help` even for the owner—the
other admin commands are merely uninteresting to a member, while this one
changes how a run should be read. Every prefix command works in a DM with the
bot, and nothing here needs a guild: the market is server-wide, and the caller
is identified by `is_owner` rather than by any membership.

**A triggered run is indistinguishable from a spontaneous one.** Both go through
`economy.start_run`, which draws the deadline from the same 16-to-36-tick
distribution, and both then play out through the ordinary scheduled tick—the
command arms the regime and moves no price itself. The creator's run DM does not
fire for one either, which falls out of the design rather than being
special-cased: by the time the tick runs, the market is already in the regime
that notice watches for. A run already in flight is refused rather than
replaced, because overwriting it would cut it short for everyone watching.

**Calling a run off ends the regime and moves no price either.** `$market
neutral` is `economy.end_run`, the mirror of `start_run`: it clears the regime
and leaves the price where the run left it, so the ordinary calm tick's
snapback hauls it home over the next two or three ticks—the same walk home a
run that reached its goal takes. Setting the price back to $10,000 by hand
would be quicker and would be a jump no tick can produce, which is exactly the
tell a cancelled run must not leave. `economy.flx_snapback_ticks` counts that
walk, and is what the confirmation quotes back. Calling off a market that is
already calm does nothing rather than pretending to.

**Nothing member-facing names the regime.** `flx info` used to carry a
`Market: 📈 Bull run` field, which meant a member never had to notice a
run—the thing the market is actually asking them to do.
`embeds.circulation_embed` now takes the price rather than the whole
`MarketState`, so the regime cannot leak back into it by accident, and
`tests/test_bot.py` fails if the embed ever says "bull", "bear", or "run"
again. The bot's status ticker still shows the price and the last move, which
is the tell members are meant to read. The creator's run DM is the one
exception, and is a perk of `creator_tax_user_id` rather than something a
member can reach.

**It is safe only because buying is capped.** Being able to crash the price,
buy, pump it, and sell is the strongest possible position in this market, and
the daily limit bounds what it pays to 100 coins times the swing, whatever the
timing. Simulated over a season from $1,000,000, arming a bear run to buy into
and a bull run to sell into:

| | Season-end net worth |
| --- | --- |
| Band trading, no trigger | $67,505,300 |
| **Trigger, with the 100-coin daily cap** | **$488,929,800** |
| Trigger, with no buy cap | $4,088,292,851,717,387 |

A 7x edge over trading the band, and still 20 times under `RICHEST_CEILING`.
Remove the cap and the same command is an unbounded money printer. Do not add
one without the other.

### Transfers

`pay <member> <amount>` moves money from your bank to theirs and withholds 5% on
the way. `flx send` moves Flyxcoin and withholds nothing. Two rails, and which
one is worth using depends entirely on the size of the transfer.

**The Flyxcoin rail is free, and that is deliberate.** Buying and selling quote
the same price, so a sender who buys coins and a recipient who sells them lands
the whole amount, minus whatever the price drifted in between. The walk reverts
toward its anchor, so that drift averages out to nothing. Anyone moving a large
sum should use it.

**The cash rail owns the small end, because Flyxcoin cannot reach it.** Coins
move in whole units, so Flyxcoin cannot carry anything smaller than one coin's
price—between $5,000 and $20,000, depending on the market. Below that, `pay` is
the only way to move money at all, and the 5% is the price of that convenience.

**The daily buying limit narrows the free rail without closing it.** Building a
new position is capped at 100 coins a day, so about $1,000,000 of new transfer
capacity a day; coins already held send freely and instantly, and selling is
uncapped. A large transfer is therefore still free but is planned a few days
ahead rather than executed in one command. That is a real cost, accepted
because the limit is load-bearing for something else—see
[The market is the only place money multiplies](#the-market-is-the-only-place-money-multiplies).

This means the tax rate does not steer anything. Any rate above zero already
sends large transfers to Flyxcoin, because the alternative there is free;
raising it to 25% would send exactly the same transfers to exactly the same
place. What splits the two rails is the coin price, not the rate.

**The tax is redistributed, not destroyed.** Half of it is added to the lottery
pot and half is credited to the creator's bank, so unlike `secure` a transfer
removes nothing from the economy—it only moves money around, and creates
none. Two members passing money back and forth lose 5% on every pass, and even
a pair that includes the creator's own account cannot get back more than half
of what each pass costs them. When `FLYCONOMY_CREATOR_TAX_USER_ID` is unset,
that half is destroyed instead and the pot's half is unaffected, exactly as the
casino's creator tax already behaves.

One thing the tax does **not** do is stop money being funnelled into a second
account, because the Flyxcoin rail was already free before `pay` existed. That
matters because the daily interest is capped per account rather than per
person and is now paid without anyone claiming it, so a seeded second account
is a straightforward multiplier on the only faucet that compounds—and one
that needs no attention after the day it is seeded. It is a Discord-level problem rather than an economy-level one, and
no transfer tax is the tool that fixes it.

### The lottery

A pot that redistributes money rather than creating it. It is fed from three
places:

- **Entry fees.** One entry per member per draw, at
  `FLYCONOMY_LOTTERY_TICKET_PRICE`. The money sits in the pot until it is won.
- **A rake on the casino's net winnings**, `FLYCONOMY_LOTTERY_RAKE`, defaulting
  to a quarter. The other three quarters are still destroyed, so the casino
  stays a money sink.
- **Half the tax on every `pay` transfer.** See [Transfers](#transfers).

A draw runs daily at `FLYCONOMY_LOTTERY_DRAW_TIME` (in `FLYCONOMY_TIMEZONE`) and
pays one entrant, picked uniformly. With nobody entered the pot rolls over
untouched, so a jackpot builds on a quiet server. `$draw` runs one immediately.
Set `FLYCONOMY_LOTTERY_ANNOUNCE_CHANNEL_ID` to have the winner announced in a
channel; a rollover is not announced, and a missing or unreachable channel is
logged and otherwise does not affect the draw. The same channel carries the
daily interest notice, on the same terms—see
[Surviving a season](#surviving-a-season).

**Odds cannot be bought.** Everyone entered has exactly one entry, enforced by a
primary key on `(draw, user)` rather than by application code.

**A win never shrinks the pot, and a loss always feeds it.** The rake is
computed per wager from what the house won on that one hand, signed so a
player win contributes nothing—but a win is never clawed back out of the pot
either, because `add_to_pot` ignores non-positive amounts. That is a deliberate
trade-off, not a closed loophole: because the rake reads the gross result of
each wager rather than a player's net result across many, a game with 0% edge
still feeds the pot on every loss. Churning coinflip at the table limit is
"free" in the sense that wins and losses cancel out for the player, but every
individual loss along the way still pays its share into the pot. It stays this
way anyway because protecting a winner's payout from being retroactively taken
back matters more than closing that narrow farming path—see
`FLYCONOMY_MAX_BET` and the shared rate limit for what actually bounds it.

The pot's share tracks how often a game loses outright, not its average edge,
so the two do not rank games the same way. At the default rake and an equal
$200M turnover on each:

| Game | Loses outright | Into the pot |
| --- | --- | --- |
| Coinflip, 0% edge | 50.0% | $25.00M |
| War, 0% edge | 47.1% | $23.53M |
| Roulette colour, 5.26% edge | 52.6% | $26.32M |
| Slots, 4.17% edge | 83.3% | $41.67M |

Slots has the smallest average edge here but feeds the pot the most, because
most spins are a total loss rather than a partial one. These are computed
exactly over each game's full outcome space (a coin toss, the 52-card deck,
the 216 reel combinations, the 38-pocket wheel), not sampled.

The pot is floored at zero, so a run of player wins cannot take it negative.

### Creator tax

A second, optional cut of the same house take that the lottery rake reads,
paid into a single configured member's *bank* balance instead of the pot.
Because it reads the same per-wager figure, it applies to every game's every
loss exactly like the table in [The lottery](#the-lottery)—coinflip and war included, not just the
games with a listed house edge. It is carved out of the share the lottery
rake leaves for destruction, so turning it on does not change how much a loss
takes from the loser or how much the pot receives—it only redirects part of
what would otherwise be destroyed. It follows the same wins-contribute-nothing
rule as the lottery rake: a player win never pays it, and there is nothing to
claw back.

The same account also receives half of every `pay` transfer's tax, which is a
separate flow with its own rate—see [Transfers](#transfers). The casino cut
and the transfer cut share only the account they are paid into.

The same account also gets a DM whenever the Flyxcoin market breaks into a bull
or bear run, naming the direction and roughly how long it has left. It is a
perk, not a mechanic—one setting names the creator, the same way the daily
interest shares the lottery's announcement channel rather than taking a second
one. Nothing about the market depends on it: the run is already stored by the
time the DM is attempted, so a creator who is unset, unreachable, or has DMs
closed changes nothing, and the failure is logged rather than raised.

Note what the DM is worth, which is deliberately not much. Knowing a run has
started only helps to the extent you can act on it, and the daily buying limit
bounds that to the same 100 coins anybody else could have bought. Simulated over
a season, a trader who acts on every run the moment it starts ends up level with
one who only watches the price—the cap binds first, so the information is
flavour rather than an edge.

Off by default in the sense that matters: `FLYCONOMY_CREATOR_TAX_USER_ID` is
unset, so no account is credited, and no DM is sent, regardless of
`FLYCONOMY_CREATOR_TAX_RATE`. Set the ID to turn both on.

### Blackjack

`blackjack <bet>` deals two cards to you and two to the dealer, one of them face
down, then posts **Hit**, **Stand**, and **Double Down** buttons. Only the member
who was dealt the hand can press them. If nobody acts within 90 seconds, the hand
stands automatically and still pays out, so a stake is never stranded.

House rules, all of which are the player-friendly variants:

| Rule | This table |
| --- | --- |
| Dealer on 17 | Stands on every 17, soft ones included |
| Natural blackjack | Pays 3:2 |
| Double down | Allowed on the opening two cards only, for one more card |
| Tie | Pushes, and your stake is returned |
| Splitting | Not offered |

Doubling down debits a second stake equal to your first. If your wallet cannot
cover it, the hand is left untouched rather than dealt a free card.

Blackjack is the only game here whose house edge depends on how you play, so
there is no single figure to quote. Measured against this ruleset over three
runs of 100,000 hands each:

| How you play | House edge |
| --- | --- |
| Stand on everything | 15.6% |
| Copy the dealer, hitting below 17 | 5.8% |
| Stand on 17 or more, and on 12 to 16 when the dealer shows a bust card | 2.9% |
| The same, doubling down on 9 to 11 | 1.8% |
| Full basic strategy, doubling soft hands too | about 0.3% |

Played well, blackjack is the best bet in the casino. Played badly, it is the
worst. That is the point of it.

### Crash

`crash <bet>` starts a multiplier climbing from 1.00x and posts a **Cash Out**
button. Press it before the multiplier crashes to lock in that payout; wait
too long and the stake is gone. Only the member who staked it can press the
button. If nobody acts, the round settles as a loss once the crash point is
reached, so a stake is never stranded.

House rules:

| Rule | This table |
| --- | --- |
| Growth rate | 1.06x per second |
| Maximum multiplier | 20x, which caps a round at about 51 seconds |
| Live redraw | Every 2 seconds, best effort |
| Decision timeout | 75 seconds, a safety net well past the longest possible round |

Unlike blackjack, crash's house edge does not depend on how you play: cashing
out at any fixed target multiplier has the same expected profit, a flat **3%**
of the stake. That is a property of the formula the crash point is drawn from,
not an average over strategies—see `crash.Game.deal`'s docstring for the
derivation, and `tests/test_crash.py` for the simulation that checks the
sampler actually matches it.

### Mines

Sixteen tiles in a 4x4 grid, with 1 to 8 mines hidden among them (3 by default).
Every safe tile raises the multiplier; one mine ends the round and takes the
stake. Cash out at any point.

| Rule | This table |
| --- | --- |
| Board | 16 tiles, 4x4 |
| Mines | 1 to 8, chosen by the player, 3 by default |
| Maximum multiplier | 100x, at which the board cashes itself out |
| Decision timeout | 180 seconds, after which the board cashes out where it stands |

Like crash and unlike blackjack, the house edge does not depend on how you play.
The multiplier after `k` safe tiles is `(1 - 0.03) / P(surviving k)`, so a
strategy of "turn over exactly `k` tiles, then stop" returns 97% of the stake for
every `k`, and for every mine count. Choosing more mines buys a steeper climb
against a shorter expected round—variance, never edge.

The 100x cap is the one thing that bends that. It can only ever pay a very deep
board *less* than fair, so it raises the realized edge rather than lowering it,
which is the same argument crash's 20x cap rests on. It exists because the
uncapped payout for clearing an eight-mine board is 12,484x: fair, but $1.2B at
the default table limit, from a single press. Because pressing on past the cap
can only lose, the view cashes out on the player's behalf when a board reaches
it.

The board is 16 tiles rather than the 25 the game is usually played on, and that
is a Discord limit rather than a design choice: an action row holds five
components and a message holds five rows, so 25 tiles would fill the entire
budget and leave nowhere to put the Cash Out button. Sixteen tiles take four rows
and leave the fifth for it.

`tests/test_mines.py` enumerates every mine count at every depth—the outcome
space is small enough to check exactly rather than sample—and fails if any depth
returns more than 97%.

### Flyx Derby

One race runs at a time across the server. `derby <bet>` calls it and posts the
card, which stakes nothing, because nobody can pick a runner before seeing the
field. Anyone then has 40 seconds to back one runner, with the card's buttons at
the caller's stake or with `derby <bet> <runner>` at their own.

| Win chance | 32% | 24% | 18% | 13% | 8% | 5% |
| --- | --- | --- | --- | --- | --- | --- |
| Pays | 2.97x | 3.96x | 5.28x | 7.31x | 11.88x | 19x |

A winning bet returns `95 / chance` times the stake, so every runner carries the
same 5% edge and there is no best one to back. The winner is drawn when betting
closes, never before, and the race that members watch is made up to fit it. A
race nobody backs is called off.

### The Heist

One heist runs at a time. `heist <bet>` gathers a crew of up to eight for 40
seconds, then goes through five rooms. At each room everyone inside picks a
route, or walks out with their share once the first room is behind them:

| Route | Gets through | Multiplies the take by |
| --- | --- | --- |
| Quiet | 80% | 1.25 |
| Loud | 55% | 1.82 |

The crew takes the route most of it picked, and quiet on a tie. If the alarm goes
off, everyone still inside loses their stake. Someone who doesn't pick within 20
seconds walks out with their share, or tags along if it is the first room.

Going through a room is a fair bet on what is already in the bag, whichever route
it takes, and the house's 4% comes off once on the way in. So every plan returns
96%: leaving early, seeing it through, or loud all the way for 19x. Everyone
stakes against the house, so a bigger crew changes nobody's odds.
`tests/test_rounds.py` enumerates every path.

### Slot machine paytable

Three identical reels, each carrying six equally likely symbols, for 216
possible spins. One spin in six pays.

| Result | Returns |
| --- | --- |
| 💎 💎 💎 | 55x stake |
| ⭐ ⭐ ⭐ | 35x stake |
| 🔔 🔔 🔔 | 22x stake |
| 🍇 🍇 🍇 | 15x stake |
| 🍋 🍋 🍋 | 11x stake |
| 🍒 🍒 🍒 | 9x stake |
| Exactly two 💎 or two ⭐ | 2x stake |
| Anything else | Nothing |

Slots is the swingiest game in the casino. A single spin varies by about 4.85
times the stake, so a few hundred spins can land far from the 4.17% average in
either direction. The other games are much steadier.

If you retune a payout, `tests/test_economy.py` enumerates all 216 spins and
asserts the house edge, so it fails until you update the expected value here and
in the test.

## Develop and test

### Run the checks

```powershell
.\scripts\check.ps1
```

On Linux or macOS, run the same tools directly:

```bash
python -m ruff format --check .
python -m ruff check .
python -m mypy
python -m pytest
```

### Run a single test

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_economy.py::TestRoulette -q
.\.venv\Scripts\python.exe -m pytest -k roulette -q
```

The suite is organized by concern:

| File | Covers |
| --- | --- |
| `test_economy.py` | The pure rules: payouts, mine odds, the roulette wheel. |
| `test_database.py` | Balances, transfers, and concurrency guarantees. |
| `test_migrations.py` | Upgrading a real version 1 database without losing data. |
| `test_commands.py` | That every version 1 command and alias still registers. |
| `test_antiabuse.py` | That no game is profitable, faucets stay throttled, and the limits hold. |
| `test_ratelimit.py` | The sliding window limiter, on an injected clock. |
| `test_season.py` | That a 365-day season stays bounded and grows linearly. |
| `test_season_close.py` | That closing a season archives it, and that no money crosses into the next one. |
| `test_lottery.py` | The pot, entries, draws, and the rake. |
| `test_blackjack.py` | The blackjack ruleset: hand values, soft aces, dealer policy, payouts. |
| `test_crash.py` | The crash ruleset: the multiplier curve, the crash-point sampler, and its house edge. |
| `test_rounds.py` | The Derby and the Heist: every runner's and every path's return, and the shared rounds that run them. |
| `test_mines.py` | The mines ruleset and its view: the multiplier ladder, the flat edge at every depth, and the board's fit inside Discord's component budget. |
| `test_jackpot.py` | The jackpot ruleset: the weighted draw, the house cut, and the single-entrant refund. |
| `test_tictactoe.py` | The tic-tac-toe ruleset: wins, draws, and the best-of-three match. |
| `test_matches.py` | The shared head-to-head half: escrow, challenges, settlement, and refunds. |
| `test_views.py` | The buttons behind blackjack, crash, the jackpot, and a match: ownership, timeout, and settlement. |
| `test_guide.py` | That the guide fits Discord's limits, names every command, and quotes the tuned figures. |
| `test_cog_behavior.py` | The command bodies, against a real database. |
| `test_admin_and_startup.py` | Owner commands, logging, and process exit codes. |
| `test_config.py`, `test_bot.py` | Settings validation and error message translation. |
| `test_api.py` | The website: sign-in, what a member is never sent, and every web game and action going through the bot's own code. |
| `test_events.py` | Server events, and that a quiet server rolls exactly as it would without them. |
| `test_achievements.py` | The badge catalogue, the career counters, and awarding. |
| `test_tournament.py` | The weekly tournament: scoring, qualifying, and settling each week once. |

### Add a command

1. Add the method to the cog it belongs to, in `src/flyconomy/cogs/`. Use
   `@commands.hybrid_command` so the command works as both a slash command and a
   prefix command.
2. Put any new tunable number in `src/flyconomy/economy.py` rather than inline.
3. Add a test to `tests/`.
4. Add the command to `src/flyconomy/data/economy-guide.md`. A member-facing
   command the guide never names fails `tests/test_guide.py`.
5. Restart the bot and run `$sync` so Discord learns about the new command.

### Change the database schema

1. Add a migration function at the bottom of `src/flyconomy/database.py`.
2. Register it in the `_MIGRATIONS` mapping under the next version number.
3. Raise `SCHEMA_VERSION` to match.

Migrations run in order at startup and each one runs once. Write them to be safe
against a database that already satisfies them, because a partly upgraded
database is retried from the last version that finished.

## Architecture

```
src/flyconomy/
├── __main__.py       Entry point: loads settings, starts the bot, maps failures to exit codes
├── bot.py            The client: extension loading, slash command sync, error handling
├── config.py         Settings, validated from the environment
├── database.py       SQLite access and schema migrations
├── blackjack.py      The blackjack ruleset, also free of any discord import
├── crash.py          The crash ruleset, also free of any discord import
├── derby.py          The race ruleset, also free of any discord import
├── heist.py          The heist ruleset, also free of any discord import
├── rounds.py         The rounds members share: the race and the heist
├── mines.py          The mines ruleset, also free of any discord import
├── jackpot.py        The jackpot ruleset, also free of any discord import
├── tictactoe.py      The tic-tac-toe ruleset, also free of any discord import
├── tournament.py     The weekly tournament's rules, also free of any discord import
├── events.py         The server events' rules, also free of any discord import
├── achievements.py   The badge catalogue, also free of any discord import
├── economy.py        Every tunable number and the pure rules that use them
├── guide.py          Splits the member guide into messages, free of any discord import
├── embeds.py         Message and embed builders
├── errors.py         Exceptions the bot raises deliberately
├── logging_config.py Logging setup
├── ratelimit.py      A sliding window limiter, with an injectable clock
├── views.py          Interactive buttons: the blackjack table, the crash round, the mines board, the jackpot, a match board, and the supply drop
├── data/             Package data: the member guide the bot publishes, and the website in `site/`
└── cogs/             One module per command group
```

Three ideas hold the layout together:

- **Rules are pure.** `economy.py` imports nothing from `discord`, so game
  balance is unit tested without a gateway connection, and rebalancing never
  means touching command code.
- **Money moves in the database, not in Python.** Every balance change is a
  relative SQL update guarded in its own `WHERE` clause, such as
  `SET wallet = wallet + ? WHERE user = ? AND wallet + ? >= 0`. Two commands
  running at once cannot lose an update or push a balance negative. Compound
  moves, such as a transfer between two members, run in one transaction.
- **Errors are handled centrally.** `bot.py` translates an exception into a
  member-facing message in one place, for both slash and prefix commands, so a
  new command inherits cooldown, permission, and insufficient-funds messages
  without writing its own error handler.

## Troubleshoot

### Slash commands don't appear in Discord

Set `FLYCONOMY_DEV_GUILD_ID` to your server ID and restart. A guild sync is
immediate; a global sync can take up to an hour. If commands still don't appear,
re-invite the bot with the `applications.commands` scope, then run `$sync`.

### The bot exits with "Discord refused the privileged intents"

Turn on the **Message Content** and **Server Members** intents on the **Bot** tab
of the Discord developer portal, then restart the bot.

### The bot exits with "Configuration is invalid"

The log names the field that failed. The usual cause is an empty
`FLYCONOMY_DISCORD_TOKEN` in `.env`.

### Prefix commands are ignored but slash commands work

The **Message Content** intent is off, so the bot receives an empty string for
every message. Turn it on in the developer portal.

### "database is locked"

Two processes are writing to the same SQLite file. Make sure only one instance
of the bot is running against a given database.

### `docker compose` fails with "unknown shorthand flag: 'd' in -d"

The Docker Engine is installed but the Compose v2 plugin is not, so `docker`
tries to parse `compose up -d --build` as flags on itself instead of running
Compose. Run `./scripts/deploy.sh`, which installs the plugin, or install
`docker-compose-plugin` yourself following
[Docker's install guide](https://docs.docker.com/compose/install/linux/).

### `apt-get install docker-compose-plugin` says "Unable to locate package"

Your distro's own repos never carried `docker-compose-plugin`—it's only
published in Docker's official apt repo, which isn't configured on your host.
This is common on an end-of-life release (Ubuntu 23.04/lunar and older, whose
sources have moved to `old-releases.ubuntu.com`). `./scripts/deploy.sh`
detects this and falls back to installing the Compose plugin binary directly
from [Docker's GitHub releases](https://github.com/docker/compose/releases),
no apt repo required. To do it by hand instead, download the
`docker-compose-linux-<arch>` binary for your architecture and save it as
`~/.docker/cli-plugins/docker-compose` (or `/usr/local/lib/docker/cli-plugins/docker-compose`
as root), then `chmod +x` it.

### PowerShell won't run the scripts

Windows blocks unsigned scripts by default. Allow them for the current session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## What changed in version 2

The bot keeps every version 1 feature and its database. The following behavior
changed on purpose.

| Change | Reason |
| --- | --- |
| Commands work as slash commands as well as `$` prefix commands. | Discord's preferred interface, and it gives members argument hints. |
| Rock paper scissors no longer refunds ties. | Refunding the tie paid players +33% of everything staked on the game, which no rate limit could close. It is now 0%, like coinflip, dice, and war. |
| `beg` moved from a 3-second to a 60-second cooldown. | At 3 seconds it created about $30,000 an hour from nothing, more than a maximum-level miner produced. |
| Wagers are capped, and game commands share a rate limit. | See [Keeping the economy honest](#keeping-the-economy-honest). |
| The daily payout is capped at $10,000 an account per day. | It paid 10% of the bank, compounding, which is a factor of 1.28e15 over a year. It was the only source that compounded, and the only thing standing between the bot and hyperinflation. |
| `daily` was withdrawn; the payout is automatic. | The claim was gated by an in-memory cooldown that every restart reset, so it could be collected more than once a day. A scheduled job at `FLYCONOMY_DAILY_PAYOUT_TIME` pays every account instead, once per calendar day, with the day as a primary key so a restart cannot buy a second run. |
| A lottery was added. | Gives the casino's winnings somewhere to go besides deletion, without creating money. See [The lottery](#the-lottery). |
| Three games were added: `blackjack`, `slots`, and `war`. | The casino had no game of skill, no jackpot game, and no game with a push. All three are documented in [Casino payouts](#casino-payouts). |
| Mining odds at levels 2 through 5 are now 5%, 10%, 15%, and 20%. | Version 1 tested `randint(1, 100) in range(1, 5)`, which is 4%, not the 5% it announced. Every level was short by one point. The odds now match what the bot has always claimed. |
| Roulette has a real `00` pocket. | Python reads the literal `00` as `0`, so version 1's wheel held two `0` pockets and no `00`. Betting on `0` paid at double the correct rate. |
| Negative bets are rejected. | Version 1 compared `bet > wallet` and then subtracted the bet, so a negative bet added money to the wallet. |
| Robbing yourself is refused. | Version 1 announced the refusal and then robbed you anyway. |
| A losing balance can never go negative. | Balance checks are now part of the SQL update instead of a separate read. |
| Owner commands are prefix-only. | A slash command is published to every member, including the ones who can't run it. |
| The token is read from the environment. | Version 1 kept the token in the source file. |

Version 1 is preserved in git history at commit `8e9226e`.
