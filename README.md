# PerpBNBBot

🌐 **English** · [Português](README.pt-BR.md) · [Español](README.es.md)

A Python bot for the **BNB/USD perpetual on KiloEx**, on **BNB Chain** (chain ID 56). The EMA trend picks the side and the UT Bot 30m wave picks the timing: a position is held only while both agree, so countertrend bounces exit to flat and re-enter when the wave realigns. An opposite EMA confirmed on closed 15-min candles closes the position and only then opens the opposite side. The project uses no LLM, no browser and no third-party wallet service.

> Live mode signs transactions and can lose the margin. A native stop does not guarantee the fill price and does not prevent every liquidation. Start with the no-signing check; it is not a backtest.

## How it works

1. **Signal:** the bot reads 1500 closed 15-min BNBUSDT candles from Aster. The trend uses the last 500: Heikin-Ashi conversion and 21-period EMA bands over highs and lows, with a slope filter, confirmed by 2 consecutive closed candles. A 1h uptrend confirmation helps filter the switch from a bearish to a bullish bias; a recent reversal signal in the opposite direction can defer the entry. Timing comes from the UT Bot 2026 on 30m candles aggregated from the same history (dual engine: buy Key 2 / ATR 300, sell Key 2 / ATR 1). The desired state is the EMA side only while UT agrees with it, and flat otherwise (`--no-ut-timing` holds on the EMA trend alone).
2. **Execution:** reads the position and orders on KiloEx. It opens no new entry while there is a position, an identified pending market request or an order in the wallet's book. The entry request already includes the native stop. After a stop-loss exit (or a manual close) the same side stays blocked until the desired state passes through flat (or the EMA side changes, after a manual close); a bounce exit may re-enter the same side as soon as UT realigns. The first cycle after start only observes; after that the loop tries to verify the state every 5 seconds and refreshes the signal on each closed candle.
3. **Protection:** the stop lives on KiloEx, 1% from the reference price at entry (`--stop-bps`). Once the trade is 1% in profit (`--breakeven-bps 100`; `0` disables), the bot creates a new native stop at the entry price first and only then cancels the old one, so the position is never left unprotected while the move settles; a failed move keeps the original stop and is not retried for that trade. At the current 0.05 gwei BNB Chain gas floor, replacing the stop costs roughly $0.02 in gas, and cancelling the old stop refunds its keeper execution fee. If the bot cannot verify the recorded stop, it may send a protective close. Keep the private state between restarts: starting with an empty state while a position already exists is **not** a safe migration procedure. Run only one instance per wallet and do not use the same wallet in another bot.
4. **Report:** reads the local state and separates open (estimated) P&L from the last recorded close. Open P&L does not include every cost; the USDT close result excludes the gas paid in BNB. The public copy contains neither the URL nor the server of the private report.

| File | Responsibility |
|---|---|
| `kilo_signals.py` | Entry rules and trend/reversal filters |
| `kilo_chain.py` / `bsc_rpc.py` | Contract calls, reads and RPC transport |
| `kilo_bot.py` | Coordination, order checks, local signing, stops and reconciliation |
| `kilo_report.py` | Text report in São Paulo time |
| `kilo_daily.py` / `report_web/` | Daily data and page (EN, PT, ES) |
| `report_refresh.py` | Local endpoint behind the "Refresh now" and manual open/close buttons |

## Install and check with no order risk

Requires Python 3.10+.

```bash
git clone https://github.com/ramonck/PerpBNBBot.git
cd PerpBNBBot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

umask 077
mkdir -p state credentials
export STATE_DIRECTORY="$PWD/state"
export PERPBNB_WALLET_ADDRESS='YOUR_PUBLIC_ADDRESS_0x'
python kilo_bot.py --check
```

Replace the address with your BNB Chain wallet. `--check` queries the network, the signal and the position, but neither reads the key nor signs orders. `PERPBNB_RPC_URL` is optional; when set, use a trusted HTTPS endpoint. Before live mode, verify the contract addresses and the BNB/USD product against official KiloEx sources.

## Set up the wallet for live mode

Use **a dedicated wallet**, with USDT on BNB Chain for margin plus fees and separate BNB for gas and execution fees. The bot signs locally: it reads an **encrypted Ethereum V3 keystore** and its password, which must be provisioned separately in `CREDENTIALS_DIRECTORY`:

- `wallet-keyfile`: the wallet's keystore JSON file. Create or export it on a trusted device.
- `wallet-password`: that keystore's password, in a private file or delivered by the service's credential manager.

The file names are exact. Restrict the folder to the bot's user (mode `700`) and each file to `600`. In production keep them outside the checkout and prefer a secrets manager or systemd credentials. Anyone with access to **both** files can sign for the wallet; they do not protect against a compromised host. Never send a seed, private key, password or keystore to GitHub, chat or logs. The bot checks that the address derived from the key matches `PERPBNB_WALLET_ADDRESS`.

Example **live** start, only after checking the wallet, network, state and limits. The values show the syntax; they are not recommendations:

```bash
export CREDENTIALS_DIRECTORY='/private/path/to/credentials'
python kilo_bot.py --live --margin-usdt 30 --margin-pct 60 --leverage 10 --stop-bps 100 --breakeven-bps 100 --reserve-bnb 0.005
```

`--stop-bps 100` sets a nominal 1% distance from the reference price at request time. The values above are the defaults, so they can be omitted; see Margin below for why the sizing defaults are a 30 USDT minimum and 60% of free USDT. Without `--auto-fund-bnb` the bot never swaps BNB for USDT; that separate option allows one initial swap if USDT is short. Without `--check` or `--live` the program does not start.

### Automatic gas top-up (`--auto-gas`)

With `--auto-gas`, when the wallet is **flat** with no pending order and the BNB
balance falls below `--gas-threshold-bnb` (default 0.007), the bot swaps USDT for
BNB on PancakeSwap up to `--gas-target-bnb` (default 0.015; maximum 0.05). It
approves only the exact amount, refuses a quote more than 3% worse than the oracle,
never uses the USDT needed for the next entry, tops up at most once an hour and
revokes any leftover approval afterwards. It never runs with a position open, so it
never delays a close. Requires `reserve < threshold < target`.

### Daily page (`kilo_daily.py` + `report_web/`)

The page in `report_web/` is static (HTML, CSS and JS, no external dependencies) and
reads `summary.json` and `day/YYYY-MM-DD.json`. `kilo_daily.py` writes those files; run
it together with the text report (for example every 30 min):

```bash
python kilo_daily.py --status "$STATE_DIRECTORY/kilo-status.json" \
    --state "$STATE_DIRECTORY/kilo-state.json" --archive daily-archive --out report_web
```

For each day (São Paulo time) it shows trades, EMA signals, gas top-ups and the
realized result, with navigation between days. Signals are recomputed from the closed
15-min candles with the bot's own rule (EMA confirm-2 over a 500-candle window plus
UT Bot 30m timing, fetching up to ~2600 candles for the UT warmup) and kept in the
`--archive` file, including the UT side and desired state per candle; the first run backfills 7 days, later runs only compute new candles. Only
today's and yesterday's files are rewritten (all of them, once, when `DAY_FORMAT`
changes).

Costs are visible: the open position's unrealized P&L (from the oracle price, minus the
estimated opening and closing fees), each entry's opening fee and the network cost in BNB
(gas plus the KiloEx execution fee), per day and in a weekly table with the result after
network costs. The bot records the cost of every transaction it sends in
`kilo-state.json` (`costs`); older openings and top-ups are looked up once on chain (with
BNB Chain's official RPC as a fallback) and cached in `costs.json` in the `--archive`.
Days without that full record show as "partial costs".

The page has a language switch (English, Portuguese and Spanish; the choice is saved in
the browser) and a **Refresh now** button. The button sends `POST refresh`, which nginx
forwards to `report_refresh.py`: a process with no secrets that listens on loopback only,
accepts one request a minute and refuses requests started from another site. It only
writes a request file; a systemd `.path` unit sees the file and runs the same job as the
timer.

```bash
python report_refresh.py --port 8791 --request-file /run/predbot-refresh/request
```

#### Manual open/close and the control password

The page also has a **Manual trading** panel with two buttons: **Open** (in the current EMA
direction, only while flat) and **Close position** (only while a position is open). They
trade real money, so the secret page address is not enough: each command also needs a
**control password**, which only the server knows.

How a command flows: the page sends `POST control` with the password in the `X-Control-Key`
header; `report_refresh.py` checks it (constant-time compare) and writes a small command
file; the bot reads that file on its next loop (every 5 seconds) and applies its usual
checks. A manual open uses the normal margin rule and opens with the 1% native stop. A
manually opened position holds through UT countertrend bounces (no bounce exit); the EMA
flip reversal and the breakeven stop move still apply to it. After a manual close the bot
does **not** reverse; it waits for the next EMA flip, so the profit you took stays taken.

Safety limits:

- 5 wrong passwords lock the buttons for 15 minutes;
- at most one command every 15 seconds;
- a command older than 2 minutes is ignored, and each command runs only once;
- requests started from another site are refused;
- the browser asks for confirmation and never stores the password.

**Create the password** (once, on the server, as root):

```bash
umask 077
python3 -c "import secrets; print(secrets.token_urlsafe(18))" > /etc/predbot/control-key
```

**Read it** when you need it (keep it in a password manager):

```bash
ssh root@<your-server> cat /etc/predbot/control-key
```

**Turn it on.** The endpoint gets the password as a systemd credential, and the bot reads
commands from the same file the endpoint writes:

```ini
# /etc/systemd/system/predbot-refresh.service  ([Service] section)
LoadCredential=control-key:/etc/predbot/control-key
ExecStart=/usr/bin/python3 /opt/predbot/report_refresh.py --port 8791 \
  --request-file /run/predbot-refresh/request \
  --control-file /run/predbot-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Add `--manual-command-file /run/predbot-refresh/control.json` to the bot's `ExecStart`, and
give nginx a `location = /report/<token>/control` block that is a copy of the `refresh` one
(POST only, `proxy_pass http://127.0.0.1:8791/control`, forwarding `Sec-Fetch-Site`).
Then run `systemctl daemon-reload`, restart `predbot-refresh` and `predbot`, and reload nginx.

**Change the password:** write a new value to `/etc/predbot/control-key` and run
`systemctl restart predbot-refresh`. **Turn the buttons off:** remove the two `--control-*`
options (or `--manual-command-file` from the bot) and restart; the endpoint then answers 404
and the panel's commands do nothing.

To build the private local report:

```bash
mkdir -p reports
python kilo_report.py "$STATE_DIRECTORY/kilo-status.json" reports/status.txt
```

### KiloEx history and EMA reversal

The report separates an open position, a flat wallet and a confirmed close. The bot's
history records the TX, time, close reason, USDT credit and realized P&L when the
opening debit and the credit are verified. The exit credit includes the returned
collateral and is not profit. USDT P&L does not subtract the gas paid separately in
BNB. The history covers the trades the bot followed, not an import of every trade in
the wallet.

The bot recognizes both legacy and V3 native-stop exit events. `--history-check` mode
reads the receipt of a stop not yet reconciled without loading the key, editing the
state or sending transactions.

Each trade shows as **OPEN**, **CLOSED** or **CLOSE UNVERIFIED**. It is CLOSED only
when there is a settlement receipt with a single USDT credit and a known opening debit;
the report then shows the time, reason, TX hash, returned collateral (including the
result) and realized P&L before BNB gas. Without a verifiable receipt or credit it
stays CLOSE UNVERIFIED and no P&L is shown (never zero).

### EMA reversal

With a position open, if the EMA signal of the last **closed** 15-min candle is the
opposite side, the bot records the reversal intent in its state and requests the close.
The opposite entry is only sent after: a confirmed settlement receipt with a single
credit, a wallet with no BNB position, no pending KiloEx request, no order in the book
(old native stop cancelled), a fresh signal check and UT Bot alignment with the new
trend. If the EMA signal flips back the reversal is cancelled and that side waits for a
fresh trend change; waiting for UT alignment does not cancel it. If the entry is deferred
by the reversal filter, it waits. Each closed candle can produce only one entry, and the
request saved before sending prevents a double entry after a restart.

If instead the EMA trend is intact but the UT Bot 30m wave turns against it, the bot
closes as a bounce exit and stays flat until UT realigns, then re-enters the same side.
Deploying this rule over a position opened under the old EMA-only rule will bounce-exit
it on the first cycle if UT disagrees, so deploy while flat if possible and always keep
the state directory.

### Margin

Each **new** entry uses **60% of the free USDT** in the wallet at entry time
(`--margin-pct 60`), rounded down to cents, but never less than **30 USDT**
(`--margin-usdt 30`): with 40 USDT free the margin is 30; with 50 USDT, 30; with
100 USDT, 60; with 200 USDT, 120. Existing positions, orders, stops and leverage are
not changed (a close uses the position's own margin), and the gas top-up only reserves
the USDT for the minimum margin.

Why these defaults: at the default 10x leverage the minimum notional is $300, so the
fixed keeper/gas costs (roughly $0.11 per entry/exit cycle) plus KiloEx's 0.05% + 0.05%
commission stay around 0.14% of notional instead of ~0.21% at a $100 notional — the
UT-timing bounce exits make that fixed-cost drag matter. A 30 USDT minimum also clears
KiloEx's documented 20 USDT minimum opening margin, so no override flag is needed
(below 20 USDT the bot still pauses new entries instead of raising the margin, unless
`--allow-below-documented-min-margin` is given after confirming the minimum yourself).

Risk note: 60% margin at 10x means the 1% stop is 10% of the margin, i.e. about 6% of
the wallet per stopped trade, and consecutive stops compound on a shrinking balance.
The other 40% stays free for fees and re-entry. Below 50 USDT free the 30 USDT minimum
is more than 60% (at 35 USDT it is 86%), and the bot simply will not open if it cannot
fund margin plus commission — keep the wallet at 50 USDT or more for the rule to work
as intended.
