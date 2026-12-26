"""
Pairs trading bot. PAPER MONEY ONLY: it can only reach Alpaca's practice server.

When two similar stocks drift unusually far apart, it buys the one that fell
behind and shorts the one that ran ahead, in roughly equal dollar amounts.

A pair is closed when any of these happens:
  - the gap returns close to its one-year normal
  - MAX_DAYS trading days pass
  - the gap widens by STOP_GAP since entry
  - the whole account falls to FLOOR (everything closes and the bot stops)
After closing, a pair must return to normal before it can be traded again.

Commands (Python 3.9+, nothing to install):
  python pairs_bot.py demo            made-up prices, no account needed
  python pairs_bot.py csv FILE.csv    test on a file with date,close,Name columns
  python pairs_bot.py backtest        real past prices (needs Alpaca paper keys)
  python pairs_bot.py run             check once and place paper trades if needed

Keys are read from pairs_bot.env, kept in the same folder as this file.
Never paste them into this file, and never upload pairs_bot.env anywhere. Give this bot its own paper account.
"""
import csv
import json
import math
import os
import random
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

# ---- Settings you can change ----
PAIRS = [("KO", "PEP"), ("V", "MA"), ("HD", "LOW")]
START_MONEY = 10_000.0  # set the paper account to this balance
FLOOR = 8_000.0         # close everything and stop at or below this
LEG_SIZE = 0.20         # at most this share of the account per stock
LOOKBACK = 252          # trading days that define a "normal" gap (one year)
ENTER_Z = 2.0           # open when the gap is this many std devs from normal
EXIT_Z = 0.5            # close when it is back within this many
MAX_DAYS = 30           # trading days before giving up
STOP_GAP = 0.10         # give up if the gap widens about 10% after entry
TRADE_COST = 0.0005     # assumed cost per trade in tests (0.05%)
BORROW_FEE = 0.005      # assumed yearly cost of shorting in tests (0.5%)

BENCHMARK = "SPY"
TRADE_URL = "https://paper-api.alpaca.markets"  # practice server
DATA_URL = "https://data.alpaca.markets"
KEY_FILE = Path(__file__).with_suffix(".env")
HALT_FILE = Path(__file__).with_name("PAIRS_STOPPED.txt")
STATE_FILE = Path(__file__).with_name("pairs_state.json")


# ---- The rules (shared by the tests and the paper bot) ----
def gap_and_z(a, b):
    """Latest gap between two price lists, and how unusual it is."""
    gaps = [math.log(x / y) for x, y in zip(a[-LOOKBACK:], b[-LOOKBACK:])]
    spread = statistics.pstdev(gaps)
    z = (gaps[-1] - statistics.fmean(gaps)) / spread if spread else 0.0
    return gaps[-1], z


def entry_side(z):
    """+1: buy A, short B.  -1: short A, buy B.  0: do nothing."""
    return -1 if z >= ENTER_Z else 1 if z <= -ENTER_Z else 0


def exit_reason(side, entry_gap, days_held, gap, z):
    if side * z >= -EXIT_Z:
        return "gap closed"
    if side * (entry_gap - gap) >= STOP_GAP:
        return "stop"
    if days_held >= MAX_DAYS:
        return "time limit"
    return None


def leg_sizes(equity, long_price, short_price):
    """Shorts must be whole shares; the long side matches their value."""
    short_qty = math.floor(equity * LEG_SIZE / short_price)
    return round(short_qty * short_price / long_price, 4), short_qty


# ---- Testing ----
def simulate(prices, short=True):
    """Decide on one day's close, trade at the next day's close."""
    days = len(next(iter(prices.values())))
    cash, held, waiting, trades = START_MONEY, {}, set(), []
    history, stopped = [], False

    def equity(day):
        return cash + sum(q * prices[s][day] for h in held.values()
                          for s, q in h["qty"].items())

    def close(pair, day, why):
        nonlocal cash
        h = held.pop(pair)
        for s, q in h["qty"].items():
            value = q * prices[s][day]
            cash += value - abs(value) * TRADE_COST
            h["flow"] += value - abs(value) * TRADE_COST
        trades.append((pair, why, h["flow"]))
        waiting.add(pair)

    for day in range(LOOKBACK, days):
        for h in held.values():
            owed = sum(-q * prices[s][day] for s, q in h["qty"].items() if q < 0)
            fee = owed * BORROW_FEE / 252
            cash -= fee
            h["flow"] -= fee
        if not stopped:
            stopped = equity(day - 1) <= FLOOR
            if stopped:
                for pair in list(held):
                    close(pair, day, "floor")
        for pair in PAIRS if not stopped else ():
            a, b = pair
            gap, z = gap_and_z(prices[a][day - LOOKBACK:day],
                               prices[b][day - LOOKBACK:day])
            if pair in held:
                h = held[pair]
                why = exit_reason(h["side"], h["gap"], day - h["day"], gap, z)
                if why:
                    close(pair, day, why)
                continue
            if abs(z) <= EXIT_Z:
                waiting.discard(pair)
            side = entry_side(z)
            if not side or pair in waiting:
                continue
            buy, sell = (a, b) if side > 0 else (b, a)
            long_qty, short_qty = leg_sizes(equity(day - 1),
                                            prices[buy][day - 1],
                                            prices[sell][day - 1])
            if not short_qty:
                continue
            qty = {buy: long_qty}
            if short:
                qty[sell] = -short_qty
            flow = 0.0
            for s, q in qty.items():
                value = q * prices[s][day]
                flow -= value + abs(value) * TRADE_COST
            cash += flow
            held[pair] = {"side": side, "gap": gap, "day": day,
                          "qty": qty, "flow": flow}
        history.append(equity(day))
    return history, trades, stopped


def worst_drop(values):
    peak, worst = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst


def holding(prices):
    if BENCHMARK in prices:
        names, label = [BENCHMARK], f"Just hold {BENCHMARK}"
    else:
        names, label = sorted({s for p in PAIRS for s in p}), "Hold all equally"
    return label, [START_MONEY * statistics.fmean(
        prices[s][d] / prices[s][LOOKBACK] for s in names)
        for d in range(LOOKBACK, len(prices[names[0]]))]


def report(dates, prices):
    if len(dates) < LOOKBACK + 2:
        sys.exit("Not enough price history to test.")
    both, trades, stopped = simulate(prices)
    buy_only, _, _ = simulate(prices, short=False)
    label, hold = holding(prices)
    print(f"{dates[LOOKBACK]} to {dates[-1]}, starting with ${START_MONEY:,.0f}")
    print(f"{'':20}{'End':>11}{'Lowest':>11}{'Worst drop':>12}")
    for name, values in (("Buy low, short high", both),
                         ("Buy low only", buy_only), (label, hold)):
        print(f"{name:20}{values[-1]:>11,.2f}{min(values):>11,.2f}"
              f"{worst_drop(values):>12.1%}")
    print(f"\nFinished pair trades: {len(trades)}   "
          f"Winners: {sum(t[2] > 0 for t in trades)}   Hit floor: {stopped}")
    for pair in PAIRS:
        mine = [t for t in trades if t[0] == pair]
        print(f"  {'/'.join(pair):9}{len(mine):>3} trades"
              f"{sum(t[2] for t in mine):>+11,.2f}")
    for why in ("gap closed", "time limit", "stop", "floor"):
        mine = [t for t in trades if t[1] == why]
        if mine:
            print(f"  {why:11}{len(mine):>3} trades"
                  f"{sum(t[2] for t in mine):>+11,.2f}")
    print("Past or made-up results do not predict future results.")


def demo_data(seed=None, days=1500):
    """Made-up pairs whose gaps mostly close, but sometimes shift for good."""
    rng = random.Random(seed)
    prices = {s: [] for p in PAIRS for s in p}
    market, gaps, normal = 0.0, [0.0] * len(PAIRS), [0.0] * len(PAIRS)
    for _ in range(days):
        market += rng.gauss(0.0003, 0.01)
        for i, (a, b) in enumerate(PAIRS):
            if rng.random() < 1 / 500:
                normal[i] += rng.choice((-1, 1)) * 0.2
            gaps[i] += 0.03 * (normal[i] - gaps[i]) + rng.gauss(0, 0.01)
            prices[a].append(100 * math.exp(market + gaps[i] / 2))
            prices[b].append(100 * math.exp(market - gaps[i] / 2))
    return [f"day {d + 1}" for d in range(days)], prices


def align(by_symbol):
    """Keep only dates that every stock has."""
    dates = sorted(set.intersection(*(set(v) for v in by_symbol.values())))
    return dates, {s: [v[d] for d in dates] for s, v in by_symbol.items()}


def csv_data(path):
    needed = {s for p in PAIRS for s in p}
    data = {}
    with open(path, newline="") as file:
        for row in csv.DictReader(file):
            if row["Name"] in needed | {BENCHMARK} and row["close"]:
                data.setdefault(row["Name"], {})[row["date"]] = float(row["close"])
    if needed - set(data):
        sys.exit(f"File has no prices for: {', '.join(sorted(needed - set(data)))}")
    return align(data)


# ---- Alpaca ----
class ApiError(Exception):
    pass


def load_keys():
    """Read this bot's own key file, or environment variables if it's absent."""
    keys = {}
    if KEY_FILE.exists():
        for line in KEY_FILE.read_text(encoding="utf-8-sig").splitlines():
            name, found, value = line.partition("=")
            if found and not line.lstrip().startswith("#"):
                keys[name.strip()] = value.strip().strip("\"'")
    else:
        keys = os.environ
    key, secret = keys.get("ALPACA_KEY"), keys.get("ALPACA_SECRET")
    if not key or not secret:
        sys.exit(f"Put your PAPER keys in {KEY_FILE.name}, next to this bot.")
    return key, secret


def api(method, url, body=None):
    key, secret = load_keys()
    request = urllib.request.Request(
        url, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read()
            return json.loads(text) if text else None
    except urllib.error.HTTPError as error:
        raise ApiError(f"{error.code}: {error.read().decode(errors='replace')}")
    except urllib.error.URLError as error:
        raise ApiError(f"could not reach Alpaca: {error.reason}")


def alpaca_data(years, extra=()):
    symbols = sorted({s for p in PAIRS for s in p} | set(extra))
    data, token = {s: {} for s in symbols}, None
    while True:
        query = {"symbols": ",".join(symbols), "timeframe": "1Day",
                 "adjustment": "all", "feed": "sip", "limit": 10000,
                 "start": str(date.today() - timedelta(days=int(365 * years))),
                 "end": str(date.today() - timedelta(days=1))}
        if token:
            query["page_token"] = token
        page = api("GET", f"{DATA_URL}/v2/stocks/bars?"
                          f"{urllib.parse.urlencode(query)}")
        for symbol, bars in (page.get("bars") or {}).items():
            data[symbol].update({bar["t"][:10]: bar["c"] for bar in bars})
        token = page.get("next_page_token")
        if not token:
            return align(data)


def order(symbol, qty, side):
    api("POST", f"{TRADE_URL}/v2/orders",
        {"symbol": symbol, "qty": str(qty), "side": side,
         "type": "market", "time_in_force": "day"})
    print(f"  Paper {side} sent: {qty} {symbol}")


def close_position(symbol):
    api("DELETE", f"{TRADE_URL}/v2/positions/{symbol}")
    print(f"  Paper close sent: {symbol}")


def run():
    if HALT_FILE.exists():
        sys.exit("Bot is stopped: it hit the floor. Review what happened, then "
                 f"delete {HALT_FILE.name} if you want to restart.")
    if not api("GET", f"{TRADE_URL}/v2/clock")["is_open"]:
        print("Market is closed. Nothing done.")
        return
    if api("GET", f"{TRADE_URL}/v2/orders?status=open"):
        print("An order is still pending. Nothing done.")
        return
    equity = float(api("GET", f"{TRADE_URL}/v2/account")["equity"])
    if equity > START_MONEY * 2:
        sys.exit(f"Account holds ${equity:,.2f}, far above START_MONEY. Use a "
                 f"paper account set to ${START_MONEY:,.0f}.")
    held = {p["symbol"]: float(p["qty"])
            for p in api("GET", f"{TRADE_URL}/v2/positions")}
    if set(held) - {s for p in PAIRS for s in p}:
        sys.exit("This account holds other investments. Give the bot its own.")

    print(f"Account ${equity:,.2f}")
    if equity <= FLOOR:
        for symbol in held:
            close_position(symbol)
        HALT_FILE.write_text(f"Stopped {date.today()} at ${equity:.2f}\n")
        print("Floor reached. Bot stopped. Check that everything closed.")
        return

    dates, prices = alpaca_data(years=1.6)
    if len(dates) < LOOKBACK:
        sys.exit("Not enough price history. Nothing done.")
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}

    def save():
        STATE_FILE.write_text(json.dumps(state, indent=2))

    for a, b in PAIRS:
        name = f"{a}/{b}"
        gap, z = gap_and_z(prices[a], prices[b])
        info = state.get(name, {})
        legs = [s for s in (a, b) if s in held]
        print(f"{name}: gap is {z:+.1f} std devs from normal")
        try:
            if legs:
                matched = len(legs) == 2 and held[a] * held[b] < 0
                if not matched or "gap" not in info:
                    why = "one side is missing or unrecorded"
                else:
                    days = sum(d >= info["date"] for d in dates)
                    why = exit_reason(1 if held[a] > 0 else -1, info["gap"],
                                      days, gap, z)
                if why:
                    print(f"  Closing: {why}")
                    state[name] = {"waiting": True}
                    save()
                    for symbol in legs:
                        close_position(symbol)
                continue
            if "gap" in info:   # we opened it, but nothing is there now
                info = state[name] = {"waiting": True}
            if info.get("waiting") and abs(z) <= EXIT_Z:
                info = state[name] = {}
            save()
            side = entry_side(z)
            if not side or info.get("waiting"):
                continue
            buy, sell = (a, b) if side > 0 else (b, a)
            long_qty, short_qty = leg_sizes(equity, prices[buy][-1],
                                            prices[sell][-1])
            if not short_qty:
                print(f"  {sell} costs too much for one leg. Skipped.")
                continue
            order(sell, short_qty, "sell")  # first, as shorts can be refused
            state[name] = {"gap": gap, "date": str(date.today())}
            save()
            order(buy, long_qty, "buy")
        except ApiError as error:
            # A lone leg is closed on the next run by the check above.
            print(f"  PROBLEM with {name}: {error}\n"
                  "  Check the account, then run the bot again.")


def main(args):
    if args == ["demo"]:
        report(*demo_data())
    elif len(args) == 2 and args[0] == "csv":
        report(*csv_data(args[1]))
    elif args == ["backtest"]:
        report(*alpaca_data(years=10, extra=[BENCHMARK]))
    elif args == ["run"]:
        run()
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ApiError as error:
        sys.exit(f"Alpaca problem: {error}")
