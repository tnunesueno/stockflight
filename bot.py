"""
Starter stock bot. PAPER MONEY ONLY: it can only reach Alpaca's practice server.

Rule, checked once a day:
  - fund price above its 200-day average -> hold the fund
  - fund price below its 200-day average -> hold cash
  - account at or below FLOOR            -> sell, then stop until you step in

Commands (Python 3.9+, nothing to install):
  python bot.py demo       made-up prices, no account needed
  python bot.py backtest   real past prices (needs free Alpaca paper keys)
  python bot.py run        check once and place a paper trade if needed

Keys are read from bot.env, kept in the same folder as this file.
Never paste them into this file, and never upload bot.env anywhere.
"""
import json
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

# ---- Settings you can change ----
SYMBOL = "SPY"         # one broad fund; no single stocks, no borrowing
START_MONEY = 10_000.0 # set your paper account to this balance
FLOOR = 8_000.0        # sell and stop at or below this
MAX_INVESTED = 0.80    # keep the rest in cash
AVERAGE_DAYS = 200
TRADE_COST = 0.0005    # assumed cost per trade in tests (0.05%)

TRADE_URL = "https://paper-api.alpaca.markets"  # practice server
DATA_URL = "https://data.alpaca.markets"
KEY_FILE = Path(__file__).with_suffix(".env")
HALT_FILE = Path(__file__).with_name("STOPPED.txt")


def decide(closes, equity):
    """Return 'stop', 'hold_fund' or 'hold_cash'."""
    if equity <= FLOOR:
        return "stop"
    if len(closes) < AVERAGE_DAYS:
        return "hold_cash"
    average = sum(closes[-AVERAGE_DAYS:]) / AVERAGE_DAYS
    return "hold_fund" if closes[-1] > average else "hold_cash"


# ---- Testing ----
def simulate(closes):
    """Decide on one day's close, trade at the next day's close."""
    cash, shares, trades, stopped = START_MONEY, 0.0, 0, False
    history = []
    for i in range(AVERAGE_DAYS, len(closes)):
        price = closes[i]
        if not stopped:
            previous = closes[:i]
            action = decide(previous, cash + shares * previous[-1])
            if action == "hold_fund" and shares == 0:
                spend = cash * MAX_INVESTED
                shares = spend * (1 - TRADE_COST) / price
                cash -= spend
                trades += 1
            elif action != "hold_fund" and shares > 0:
                cash += shares * price * (1 - TRADE_COST)
                shares = 0.0
                trades += 1
            stopped = action == "stop"
        history.append(cash + shares * price)
    return history, trades, stopped


def worst_drop(values):
    peak, worst = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst


def report(closes):
    if len(closes) < AVERAGE_DAYS + 2:
        sys.exit("Not enough price history to test.")
    bot, trades, stopped = simulate(closes)
    first = closes[AVERAGE_DAYS]
    holding = [START_MONEY * c / first for c in closes[AVERAGE_DAYS:]]
    print(f"Days tested: {len(bot)}   Trades: {trades}   Hit floor: {stopped}")
    print(f"{'':16}{'End':>10}{'Lowest':>10}{'Worst drop':>12}")
    for name, values in (("Bot", bot), ("Just holding", holding)):
        print(f"{name:16}{values[-1]:>10.2f}{min(values):>10.2f}"
              f"{worst_drop(values):>12.1%}")
    print("Past or made-up results do not predict future results.")


def demo_prices(seed=None, days=1500):
    rng = random.Random(seed)
    prices = [100.0]
    for _ in range(days):
        prices.append(prices[-1] * (1 + rng.gauss(0.0003, 0.011)))
    return prices


# ---- Alpaca ----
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
        sys.exit(f"Alpaca refused the request ({error.code}): "
                 f"{error.read().decode(errors='replace')}")
    except urllib.error.URLError as error:
        sys.exit(f"Could not reach Alpaca: {error.reason}")


def get_closes(years):
    closes, token = [], None
    while True:
        query = {"symbols": SYMBOL, "timeframe": "1Day", "adjustment": "all",
                 "feed": "sip", "limit": 10000,
                 "start": str(date.today() - timedelta(days=int(365 * years))),
                 "end": str(date.today() - timedelta(days=1))}
        if token:
            query["page_token"] = token
        page = api("GET", f"{DATA_URL}/v2/stocks/bars?"
                          f"{urllib.parse.urlencode(query)}")
        closes += [bar["c"] for bar in (page.get("bars") or {}).get(SYMBOL, [])]
        token = page.get("next_page_token")
        if not token:
            return closes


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

    account = api("GET", f"{TRADE_URL}/v2/account")
    equity, cash = float(account["equity"]), float(account["cash"])
    if equity > START_MONEY * 2:
        sys.exit(f"Account holds ${equity:,.2f}, far above START_MONEY. Use a "
                 f"paper account set to ${START_MONEY:,.0f}.")
    positions = api("GET", f"{TRADE_URL}/v2/positions")
    if any(p["symbol"] != SYMBOL for p in positions):
        sys.exit("This account holds other investments. Give the bot its own.")

    closes = get_closes(years=1.5)
    if len(closes) < AVERAGE_DAYS:
        sys.exit("Not enough price history. Nothing done.")
    action = decide(closes, equity)
    print(f"Account ${equity:,.2f}. Decision: {action}")

    if action == "hold_fund" and not positions:
        amount = round(min(equity * MAX_INVESTED, cash), 2)
        api("POST", f"{TRADE_URL}/v2/orders",
            {"symbol": SYMBOL, "notional": str(amount), "side": "buy",
             "type": "market", "time_in_force": "day"})
        print(f"Paper buy sent: ${amount:,.2f} of {SYMBOL}")
    elif action != "hold_fund" and positions:
        api("DELETE", f"{TRADE_URL}/v2/positions/{SYMBOL}")
        print(f"Paper sell sent: all {SYMBOL}")
    else:
        print("No trade needed.")
    if action == "stop":
        HALT_FILE.write_text(f"Stopped {date.today()} at ${equity:.2f}\n")
        print("Floor reached. Bot stopped. Check that the sale went through.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "demo":
        report(demo_prices())
    elif command == "backtest":
        report(get_closes(years=10))
    elif command == "run":
        run()
    else:
        print(__doc__)
