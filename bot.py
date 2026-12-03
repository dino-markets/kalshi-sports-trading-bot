#!/usr/bin/env python3
"""Kalshi sports trading bot.

Reads sportsbook and Kalshi prices from the dino.markets odds API, removes
each sportsbook's margin to get a fair price, and prints the games where
Kalshi is at least --min-gap points away from it. With --trade it buys the
sides Kalshi prices below fair, capped by --stake and --max-orders.

Without --trade it only reads prices. Python 3.9+ and the standard library for
the table; --trade also needs `pip install cryptography` to sign requests.
"""

import argparse
import base64
import time
import uuid
import datetime
import json
import os
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.dino.markets/v2/odds"
VENUE = "kalshi"
VENUE_NAME = "Kalshi"
KALSHI = "https://external-api.kalshi.com"
ORDERS_PATH = "/trade-api/v2/portfolio/events/orders"
LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "orders.json")
HELD = ("sent", "bought", "unknown")  # states that stop a second order on a market

# The fair price is built from sportsbooks only, so prediction markets and
# betting exchanges are left out of it.
NOT_SPORTSBOOKS = {
    "kalshi", "polymarket", "polymarket_us", "limitless", "fanaticsmarkets",
    "betfair_ex_eu", "betfair_ex_uk", "smarkets", "matchbook",
}


def fetch(league, market, key, cursor=None):
    params = {"league": league, "markets": market, "limit": 100}
    if cursor:
        params["cursor"] = cursor
    request = urllib.request.Request(
        API + "?" + urllib.parse.urlencode(params),
        headers={"Authorization": "Bearer " + key, "User-Agent": "dino-markets-trading-bot"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error).get("message", "")
        except ValueError:
            message = ""
        sys.exit(f"dino.markets answered {error.code} for league '{league}': {message}")
    except urllib.error.URLError as error:
        sys.exit(f"Could not reach dino.markets: {error.reason}")


def main_market(book, market):
    for m in book.get("markets", []):
        if m.get("key") == market and m.get("period") == "game" and m.get("main"):
            return m
    return None


def implied(book, market):
    """Side -> implied probability (1 / decimal price) for one book."""
    m = main_market(book, market)
    out = {}
    for o in (m or {}).get("outcomes", []):
        price = float(o["price"])
        if price <= 1:
            return {}
        out[o.get("side") or o["name"]] = 1 / price
    return out


def fair_price(event, market, sides):
    """Median of each sportsbook's no-margin probability, scaled to sum to 1."""
    per_side = {side: [] for side in sides}
    books = 0
    for book in event.get("books", []):
        if book["key"] in NOT_SPORTSBOOKS:
            continue
        probs = implied(book, market)
        if set(probs) != set(sides):
            continue
        total = sum(probs.values())
        for side, p in probs.items():
            per_side[side].append(p / total)
        books += 1
    if books == 0:
        return {}, 0
    medians = {side: statistics.median(values) for side, values in per_side.items()}
    total = sum(medians.values())
    return {side: m / total for side, m in medians.items()}, books


def scan(events, market, min_books):
    rows = []
    for event in events:
        venue = next((b for b in event.get("books", []) if b["key"] == VENUE), None)
        m = main_market(venue, market) if venue else None
        if not m or len(m.get("outcomes", [])) < 2:
            continue
        quotes = implied(venue, market)
        fair, books = fair_price(event, market, list(quotes))
        if books < min_books:
            continue
        game = f"{event['away']['name']} at {event['home']['name']}"
        for o in m["outcomes"]:
            side = o.get("side") or o["name"]
            rows.append({
                "game": game,
                "start": event["start_time"][:16].replace("T", " "),
                "live": bool(event.get("live")),
                "side": o["name"],
                "price": quotes[side],
                "fair": fair[side],
                "gap": (fair[side] - quotes[side]) * 100,
                "books": books,
                "market_id": o.get("market_id"),
            })
    return rows


def print_table(rows):
    header = ["Game", "Starts (UTC)", "Side", VENUE_NAME, "Fair", "Gap", "Books"]
    lines = [[
        r["game"],
        r["start"] + (" live" if r["live"] else ""),
        r["side"],
        f"{r['price']:.3f}",
        f"{r['fair']:.3f}",
        f"{r['gap']:+.1f}",
        str(r["books"]),
    ] for r in rows]
    widths = [max(len(row[i]) for row in [header] + lines) for i in range(len(header))]
    for row in [header] + lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())


def hold_lock():
    """One trading run at a time: two runs must not read the same empty ledger."""
    lock = open(LEDGER + ".lock", "w")
    try:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass  # no file locks on this system: do not start two runs at once
    except OSError:
        sys.exit("Another run of this bot is trading right now. Wait for it to finish.")
    return lock


def load_ledger():
    if not os.path.exists(LEDGER):
        return {}
    try:
        with open(LEDGER) as f:
            ledger = json.load(f)
    except (OSError, ValueError) as error:
        sys.exit(f"{LEDGER} cannot be read ({error}). Fix or move it before trading: "
                 "without it the bot cannot tell what it already bought.")
    if not isinstance(ledger, dict):
        sys.exit(f"{LEDGER} is not in the bot's format. Fix or move it before trading.")
    return ledger


def save_ledger(ledger):
    with open(LEDGER + ".tmp", "w") as f:
        json.dump(ledger, f, indent=2)
    os.replace(LEDGER + ".tmp", LEDGER)


def open_client():
    key_id = os.environ.get("KALSHI_API_KEY_ID")
    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH")
    if not key_id or not key_path:
        sys.exit("--trade needs KALSHI_API_KEY_ID and KALSHI_PRIVATE_KEY_PATH (the key file Kalshi gave you).")
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        sys.exit("--trade needs the cryptography package: pip install cryptography")
    with open(os.path.expanduser(key_path), "rb") as f:
        return key_id, serialization.load_pem_private_key(f.read(), password=None)


def sign(private_key, message):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if isinstance(private_key, Ed25519PrivateKey):
        signature = private_key.sign(message)
    else:
        signature = private_key.sign(
            message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
    return base64.b64encode(signature).decode()


def place(client, row, stake):
    """Buy up to `stake` dollars of one outcome at the price we saw or better.

    Immediate-or-cancel: whatever does not fill at once is cancelled, so the
    bot leaves no resting orders behind. `market_id` is the ticker of the
    market whose YES side is this outcome, so a bid on it backs this side.
    """
    key_id, private_key = client
    cents = round(row["price"] * 100)  # the ask we saw, in cents
    count = int(stake * 100 // cents) if cents >= 1 else 0
    if count < 1:
        return "none", f"${stake:.2f} buys no contract at {cents} cents"
    body = json.dumps({
        "ticker": row["market_id"],
        "side": "bid",
        "count": str(count),
        "price": f"{cents / 100:.4f}",
        "time_in_force": "immediate_or_cancel",
        "self_trade_prevention_type": "taker_at_cross",
        "client_order_id": str(uuid.uuid4()),
    }).encode()
    stamp = str(int(time.time() * 1000))
    request = urllib.request.Request(KALSHI + ORDERS_PATH, data=body, method="POST", headers={
        "KALSHI-ACCESS-KEY": key_id,
        "KALSHI-ACCESS-TIMESTAMP": stamp,
        "KALSHI-ACCESS-SIGNATURE": sign(private_key, (stamp + "POST" + ORDERS_PATH).encode()),
        "Content-Type": "application/json",
        "User-Agent": "dino-markets-trading-bot",
    })
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code >= 500:
            raise  # Kalshi may or may not have taken the order
        return "none", f"Kalshi refused it ({error.code}): {error.read().decode(errors='replace')[:300]}"
    order = answer.get("order", answer)
    filled = float(order.get("fill_count") or 0)
    if filled > 0:
        return "bought", (f"{filled:g} of {count} contracts at {order.get('average_fill_price')} each, "
                          f"fee {order.get('average_fee_paid')} each, order {order.get('order_id')}")
    return "none", f"nothing was on offer at {cents} cents"


def trade(rows, args):
    """Buy each side the venue prices below fair, once per market.

    orders.json holds one entry per market with a state: "sent" (the order went
    out and the run died before the answer), "bought", "unknown" (the answer
    never came, so the order may have gone through) and "none" (nothing was
    bought). A market in one of the first three states is skipped.
    """
    lock = hold_lock()  # held until the program exits
    ledger = load_ledger()
    picks, seen = [], set()
    for r in rows:
        if r["gap"] < args.min_gap:
            continue  # the venue is dearer than fair: nothing to buy
        entry = ledger.get(r["market_id"] or "")
        if r["live"]:
            reason = "game is in play"
        elif not r["market_id"]:
            reason = "no market id in the answer"
        elif r["market_id"] in seen:
            continue
        elif entry and entry.get("state", "sent") in HELD:
            reason = f"already in orders.json as {entry.get('state', 'sent')}"
        else:
            seen.add(r["market_id"])
            picks.append(r)
            continue
        print(f"skip   {r['side']} ({r['game']}): {reason}")
    picks = picks[:args.max_orders]
    if not picks:
        print("Nothing to buy.")
        return lock
    client = open_client()
    for r in picks:
        label = f"{r['side']} at {r['price']:.3f} or better, ${args.stake:.2f} ({r['game']})"
        # Written before the order goes out: if the run dies mid-order, the
        # next run skips this market instead of buying it twice.
        entry = {"side": r["side"], "game": r["game"], "price": round(r["price"], 4), "stake": args.stake,
                 "at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "state": "sent"}
        ledger[r["market_id"]] = entry
        save_ledger(ledger)
        try:
            state, text = place(client, r, args.stake)
        except Exception as error:  # no answer: the order may or may not have gone through
            state, text = "unknown", f"{type(error).__name__}: {error}"
        entry["state"], entry["result"] = state, text
        save_ledger(ledger)
        if state == "bought":
            print(f"bought {label}: {text}")
        elif state == "none":
            print(f"none   {label}: {text}")
        else:
            print(f"check  {label}: {text}. The order may have gone through: look at your {VENUE_NAME} "
                  "account. This market is skipped until you remove it from orders.json.")
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--league", default="nba",
                        help="dino.markets league values, comma separated (default: nba)")
    parser.add_argument("--market", default="moneyline",
                        help="moneyline, or moneyline_3way for soccer (default: moneyline)")
    parser.add_argument("--min-gap", type=float, default=5.0,
                        help="smallest gap to act on, in points of probability (default: 5)")
    parser.add_argument("--min-books", type=int, default=3,
                        help="sportsbooks needed to trust a fair price (default: 3)")
    parser.add_argument("--pages", type=int, default=1,
                        help="pages of up to 100 games to read per league, 1 credit each (default: 1)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--trade", action="store_true",
                        help=f"place real orders on {VENUE_NAME} with your own account")
    parser.add_argument("--stake", type=float, default=5.0, help="dollars per order (default: 5)")
    parser.add_argument("--max-orders", type=int, default=3, help="most orders in one run (default: 3)")
    args = parser.parse_args()

    key = os.environ.get("DINO_API_KEY")
    if not key:
        sys.exit("Set DINO_API_KEY first. Get a free key at https://dino.markets/signup/")

    rows = []
    for league in [name.strip() for name in args.league.split(",") if name.strip()]:
        cursor = None
        for _ in range(args.pages):
            answer = fetch(league, args.market, key, cursor)
            rows += scan(answer.get("events", []), args.market, args.min_books)
            cursor = answer.get("next_cursor")
            if not cursor:
                break

    rows = [r for r in rows if abs(r["gap"]) >= args.min_gap]
    rows.sort(key=lambda r: -abs(r["gap"]))
    if args.json:
        print(json.dumps(rows, indent=2))
    elif rows:
        print_table(rows)
    else:
        print(f"No {VENUE_NAME} price is {args.min_gap:g}+ points from the sportsbook fair price right now.")
    if args.trade:
        print()
        lock = trade(rows, args)  # noqa: F841 (kept open so the lock holds)


if __name__ == "__main__":
    main()
