"""
Your schemes. Add one, save, then run:  python lab.py

A scheme is asked once per trading day: "what should I own?" It answers with
shares of the account, and anything left over stays in cash:

    {"SPY": 1.0}                 everything in SPY
    {"SPY": 0.6, "TLT": 0.4}     60% SPY, 40% TLT
    {"KO": 0.5, "PEP": -0.5}     buy KO, short PEP
    {}                           all cash
    None                         change nothing today

What a scheme can ask about (it can never see the future):

    m.price("SPY")          latest closing price
    m.average("SPY", 50)    average close over the last 50 trading days
    m.high("SPY", 50)       highest close over the last 50 trading days
    m.low("SPY", 50)        lowest close over the last 50 trading days
    m.change("SPY", 20)     change over 20 trading days (0.05 means +5%)
    m.new_month             True on the first trading day of a month
    m.date                  the date, e.g. m.date.month or m.date.weekday()
    m.owned                 what it last asked for, e.g. {"SPY": 1.0}
    m.random()              a random number from 0 to 1
    m.memory                a dict for remembering things between days

Look back at most 252 trading days. List every symbol you use in uses=[...].
"""
from lab import scheme


@scheme("Buy the dip", uses=["SPY"])
def buy_the_dip(m):
    """Half in SPY. Goes all in after a 10% drop, until SPY is near its high."""
    drop = m.price("SPY") / m.high("SPY", 252) - 1
    if drop <= -0.10:
        return {"SPY": 1.0}
    if drop >= -0.01:
        return {"SPY": 0.5}
    return None if m.owned else {"SPY": 0.5}


@scheme("Chase the winner", uses=["SPY", "QQQ", "TLT", "GLD"])
def chase_the_winner(m):
    """Each month, moves into whichever of four funds rose most in 6 months."""
    if m.owned and not m.new_month:
        return None
    best = max(["SPY", "QQQ", "TLT", "GLD"], key=lambda s: m.change(s, 126))
    return {best: 1.0}


@scheme("60/40 mix", uses=["SPY", "TLT"])
def sixty_forty(m):
    """The classic: 60% stocks, 40% long-term government bonds. Bought once, left alone."""
    return {"SPY": 0.6, "TLT": 0.4}


@scheme("Coin flip", uses=["SPY"])
def coin_flip(m):
    """Flips a coin each month: SPY or cash. Can your idea beat luck?"""
    if not m.new_month:
        return None
    return {"SPY": 1.0} if m.random() < 0.5 else {}
