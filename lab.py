"""
Scheme lab: tests every idea in schemes.py on past prices, next to SPY, and
opens the results as a dashboard. It only reads prices. It never trades.

  python lab.py         real past prices (uses the keys in pairs_bot.env)
  python lab.py demo    made-up prices, no keys needed

Keep it in the same folder as schemes.py, bot.py and pairs_bot.py.
Nothing to install (Python 3.9+).
"""
import json
import math
import random
import sys
import traceback
import webbrowser
from datetime import date, timedelta
from pathlib import Path

START = 10_000.0
YEARS = 10
WARMUP = 252           # days of history every scheme gets before it starts
TRADE_COST = 0.0005    # 0.05% of every dollar traded
BORROW_FEE = 0.005     # yearly cost of shorting

HERE = Path(__file__).parent
PRICE_FILE = HERE / "lab_prices.json"
PAGE_FILE = HERE / "dashboard.html"
SCHEMES = []


def scheme(name, uses):
    """Marks a function in schemes.py as a scheme."""
    def add(function):
        SCHEMES.append((name, [s.upper() for s in uses], function))
        return function
    return add


class Market:
    """What a scheme may see on one day: closes up to the day before."""
    def __init__(self, dates, prices, uses, seed):
        self._dates, self._prices, self._uses = dates, prices, uses
        self._end, self._target = 0, None
        self.random = random.Random(seed).random
        self.memory = {}

    def _closes(self, symbol, days):
        if symbol not in self._uses:
            raise ValueError(f'add "{symbol}" to uses=[...] for this scheme')
        if not 1 <= days <= WARMUP:
            raise ValueError(f"look back between 1 and {WARMUP} days, not {days}")
        return self._prices[symbol][self._end - days:self._end]

    def price(self, symbol):
        return self._closes(symbol, 1)[-1]

    def average(self, symbol, days):
        return sum(self._closes(symbol, days)) / days

    def high(self, symbol, days):
        return max(self._closes(symbol, days))

    def low(self, symbol, days):
        return min(self._closes(symbol, days))

    def change(self, symbol, days):
        if days >= WARMUP:
            raise ValueError(f"change() can look back at most {WARMUP - 1} days")
        closes = self._closes(symbol, days + 1)
        return closes[-1] / closes[0] - 1

    @property
    def owned(self):
        return dict(self._target or {})

    @property
    def date(self):
        return date.fromisoformat(self._dates[self._end])

    @property
    def new_month(self):
        return self._dates[self._end][:7] != self._dates[self._end - 1][:7]


def check(target, uses):
    if not isinstance(target, dict):
        raise ValueError(f"return a dict like {{'SPY': 1.0}} or None, not {target!r}")
    for symbol, share in target.items():
        if symbol not in uses:
            raise ValueError(f'add "{symbol}" to uses=[...] for this scheme')
        if not isinstance(share, (int, float)) or not math.isfinite(share):
            raise ValueError(f"{symbol} needs a number, not {share!r}")
    if sum(abs(v) for v in target.values()) > 1.0001:
        raise ValueError("shares add up to more than 1.0 (no borrowing allowed)")
    return {s: v for s, v in target.items() if v}


def simulate(name, uses, function, dates, prices):
    """Decide using yesterday's close, trade at today's close."""
    m = Market(dates, prices, uses, seed=name)
    cash, shares, values, changes = START, {}, [], []
    for day in range(WARMUP, len(dates)):
        m._end = day
        cash -= sum(-q * prices[s][day] for s, q in shares.items()
                    if q < 0) * BORROW_FEE / 252
        worth = cash + sum(q * prices[s][day] for s, q in shares.items())
        target = function(m) if worth > 0 else {}
        if target is not None:
            target = check(target, uses)
            if target != m._target:
                new = {s: worth * v / prices[s][day] for s, v in target.items()}
                traded = sum(abs(new.get(s, 0) - shares.get(s, 0)) * prices[s][day]
                             for s in set(new) | set(shares))
                cash = (worth - sum(q * prices[s][day] for s, q in new.items())
                        - traded * TRADE_COST)
                if traded:
                    changes.append(day - WARMUP)
                shares, m._target = new, target
        values.append(cash + sum(q * prices[s][day] for s, q in shares.items()))
    return values, changes


# ---- Prices ----
def fetch(symbols):
    """Download once a day, then reuse the saved copy."""
    import urllib.parse
    from pairs_bot import DATA_URL, api
    today = str(date.today())
    data = {}
    if PRICE_FILE.exists():
        saved = json.loads(PRICE_FILE.read_text())
        if saved["day"] == today and saved["years"] == YEARS:
            data = saved["data"]
    missing = [s for s in symbols if s not in data]
    if missing:
        print(f"Downloading prices for {', '.join(missing)}...")
        data.update({s: {} for s in missing})
        token = None
        while True:
            query = {"symbols": ",".join(missing), "timeframe": "1Day",
                     "adjustment": "all", "feed": "sip", "limit": 10000,
                     "start": str(date.today() - timedelta(days=365 * YEARS)),
                     "end": str(date.today() - timedelta(days=1))}
            if token:
                query["page_token"] = token
            page = api("GET", f"{DATA_URL}/v2/stocks/bars?"
                              f"{urllib.parse.urlencode(query)}")
            for symbol, bars in (page.get("bars") or {}).items():
                data[symbol].update({b["t"][:10]: b["c"] for b in bars})
            token = page.get("next_page_token")
            if not token:
                break
        empty = [s for s in missing if not data[s]]
        if empty:
            sys.exit(f"No prices found for {', '.join(empty)}. Check the spelling.")
        PRICE_FILE.write_text(json.dumps(
            {"day": today, "years": YEARS, "data": data}))
    newest = max(symbols, key=lambda s: min(data[s]))
    if min(data[newest]) > min(data["SPY"]):
        print(f"Note: {newest} only has prices from {min(data[newest])}, "
              "so every scheme is tested from then on.")
    from pairs_bot import align
    return align({s: data[s] for s in symbols})


def made_up(symbols):
    rng, days, day = random.Random(7), [], date(2016, 1, 4)
    while len(days) < 2500:
        if day.weekday() < 5:
            days.append(str(day))
        day += timedelta(days=1)
    market = [rng.gauss(0.0004, 0.010) for _ in days]
    prices = {}
    for symbol in symbols:
        own, level, closes = random.Random(symbol), 100.0, []
        pull = 0.0 if symbol in ("TLT", "GLD") else 1.0
        noise = 0.0 if symbol == "SPY" else 0.006
        for move in market:
            level *= 1 + pull * move + own.gauss(0.0001, noise)
            closes.append(level)
        prices[symbol] = closes
    return days, prices


# ---- Put it together ----
def results(dates, prices):
    import bot
    import pairs_bot

    def spy_bot():
        closes = prices[bot.SYMBOL][WARMUP - bot.AVERAGE_DAYS:]
        return bot.simulate(closes)[0], None

    def pairs():
        return pairs_bot.simulate(prices)[0], None

    jobs = [("SPY", "Buys SPY on day one and never touches it.",
             lambda: ([START * p / prices["SPY"][WARMUP]
                       for p in prices["SPY"][WARMUP:]], [0])),
            ("SPY bot", "bot.py: holds SPY above its 200-day average, else cash.",
             spy_bot),
            ("Pairs bot", "pairs_bot.py: buys the laggard, shorts the leader.",
             pairs)]
    for name, uses, function in SCHEMES:
        jobs.append((name, " ".join((function.__doc__ or "").split()),
                     lambda n=name, u=uses, f=function:
                     simulate(n, u, f, dates, prices)))
    output = []
    for name, about, job in jobs:
        item = {"name": name, "about": about}
        try:
            values, changes = job()
            item["values"] = [round(v, 2) for v in values]
            item["changes"] = changes
        except Exception as error:
            where = [f for f in traceback.extract_tb(error.__traceback__)
                     if Path(f.filename).name == "schemes.py"]
            line = f" (schemes.py line {where[-1].lineno})" if where else ""
            item["error"] = f"{type(error).__name__}: {error}{line}"
            print(f"PROBLEM in {name}: {item['error']}")
        output.append(item)
    return output


def main(args):
    if args not in ([], ["demo"]):
        sys.exit(__doc__)
    import bot
    import pairs_bot
    import schemes  # noqa: F401  (fills SCHEMES)
    names = [s[0] for s in SCHEMES] + ["SPY", "SPY bot", "Pairs bot"]
    twice = {n for n in names if names.count(n) > 1}
    if twice:
        sys.exit(f"Two schemes share a name: {', '.join(twice)}. Rename one.")
    symbols = sorted({"SPY", bot.SYMBOL} | {s for p in pairs_bot.PAIRS for s in p}
                     | {s for _, uses, _ in SCHEMES for s in uses})
    demo = args == ["demo"]
    try:
        dates, prices = made_up(symbols) if demo else fetch(symbols)
    except pairs_bot.ApiError as error:
        sys.exit(f"Alpaca problem: {error}")
    if len(dates) < WARMUP + 60:
        sys.exit("Not enough shared price history to test.")
    data = {"demo": demo, "dates": dates[WARMUP:],
            "schemes": results(dates, prices)}
    blob = json.dumps(data).replace("<", "\\u003c")
    page = (HERE / "lab_page.html").read_text(encoding="utf-8")
    PAGE_FILE.write_text(page.replace("/*DATA*/null", blob), encoding="utf-8")
    print(f"Dashboard ready: {PAGE_FILE}")
    webbrowser.open(PAGE_FILE.resolve().as_uri())


if __name__ == "__main__":
    sys.modules["lab"] = sys.modules["__main__"]  # so schemes.py shares SCHEMES
    main(sys.argv[1:])
