# PerpBNBBot

🌐 **English** · [Português](README.pt-BR.md) · [Español](README.es.md)

A Python bot for the **BNB/USD perpetual on KiloEx**, on **BNB Chain** (chain ID 56). The strategy picks the entry side; with a position open, an opposite EMA confirmed on a closed 15-min candle closes the position and only then opens the opposite side. The project uses no LLM, no browser and no third-party wallet service.

> Live mode signs transactions and can lose the margin. A native stop does not guarantee the fill price and does not prevent every liquidation. Start with the no-signing check; it is not a backtest.

## How it works

1. **Signal:** the bot reads 500 closed 15-min BNBUSDT candles from Aster. It converts them to Heikin-Ashi and uses 21-period EMA bands over highs and lows, with a slope filter. A 1h uptrend confirmation helps filter the switch from a bearish to a bullish bias; a recent reversal signal in the opposite direction can defer the entry.
2. **Execution:** reads the position and orders on KiloEx. It opens no new entry while there is a position, an identified pending market request or an order in the wallet's book. The entry request already includes the native stop. The first cycle after start only observes; after that the loop tries to verify the state every 5 seconds and refreshes the signal on each closed candle.
3. **Protection:** the stop lives on KiloEx. If the bot cannot verify the recorded stop, it may send a protective close. Keep the private state between restarts: starting with an empty state while a position already exists is **not** a safe migration procedure. Run only one instance per wallet and do not use the same wallet in another bot.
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
python kilo_bot.py --live --margin-usdt 10 --leverage 2 --stop-bps 100 --reserve-bnb 0.005
```

`--stop-bps 100` sets a nominal 1% distance from the reference price at request time. Without `--auto-fund-bnb` the bot never swaps BNB for USDT; that separate option allows one initial swap if USDT is short. Without `--check` or `--live` the program does not start.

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
15-min candles with the bot's own rule (500-candle window) and kept in the `--archive`
file; the first run backfills 7 days, later runs only compute new candles. Only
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
checks. A manual open uses the normal margin rule and opens with the 1% native stop. After
a manual close the bot does **not** reverse; it waits for the next EMA flip, so the profit
you took stays taken.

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
(old native stop cancelled) and a fresh signal check. If the signal flips back the
reversal is cancelled; if the entry is deferred by the reversal filter, it waits. Each
closed candle can produce only one entry, and the request saved before sending prevents
a double entry after a restart.

### Margin

The default margin for **new** positions is 10 USDT; existing positions, orders, stops
and leverage are not changed (a close uses the position's own margin). KiloEx's
documentation gives a minimum opening margin of 20 USDT, varying with leverage, and
there is no known on-chain read of that minimum. So below 20 USDT the bot does **not**
raise the margin: it pauses new entries (and keeps the position instead of half
reversing) and shows the reason in the report. To try anyway, after confirming the
minimum yourself, use `--allow-below-documented-min-margin`.

With `--margin-pct N` (0 to 90; default 0, off) each **new** entry uses N% of the free
USDT in the wallet at entry time, rounded down to cents and never below
`--margin-usdt`. Example with `--margin-usdt 10 --margin-pct 40`: with 16.40 USDT free
the margin is 10; with 50 USDT, 20. Leverage does not change; what grows or shrinks
with the balance is the position size. The open position is never changed, and the gas
top-up only reserves the USDT for the minimum margin.
