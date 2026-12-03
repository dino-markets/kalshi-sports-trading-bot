# Kalshi sports trading bot

A Kalshi trading bot for sports. It compares each Kalshi game price with the fair price from up to 70 sportsbooks, prints the games where Kalshi is 5 points or more away, and can buy the underpriced side with your own Kalshi account.

One Python file. Prices come from the [dino.markets](https://dino.markets) odds API, which returns sportsbook and Kalshi prices for the same game in one request. The step by step guide is at https://dino.markets/guides/kalshi-sports-trading-bot/

## What it prints

```
$ python3 bot.py --league nba,nfl --min-gap 3
Game                                         Starts (UTC)      Side                   Kalshi  Fair   Gap   Books
Green Bay Packers at New Orleans Saints      2026-12-06 18:00  Green Bay Packers      0.730   0.688  -4.1  57
Washington Commanders at Tennessee Titans    2026-12-06 18:00  Washington Commanders  0.680   0.642  -3.8  57
Memphis Grizzlies at Portland Trail Blazers  2026-12-06 03:00  Memphis Grizzlies      0.370   0.333  -3.7  62
Green Bay Packers at New Orleans Saints      2026-12-06 18:00  New Orleans Saints     0.280   0.312  +3.1  57
```

Output of 3 December 2026, with games in play left out.

- **Kalshi** is the price of one contract that pays $1 if that side wins.
- **Fair** is the sportsbook price with the bookmaker margin removed (see below).
- **Gap** is Fair minus Kalshi, in points of probability. A positive gap means Kalshi sells that side for less than the sportsbooks think it is worth. A negative gap means it is dearer.
- **Books** is how many sportsbook sites the fair price was built from. A brand's sites in different countries count separately.

## Run it

You need Python 3.9 or newer and a dino.markets API key. The Free plan gives 1,000 credits a month with no card, and one run costs 1 credit per league. Get a key at https://dino.markets/signup/

```bash
git clone https://github.com/dino-markets/kalshi-sports-trading-bot
cd kalshi-sports-trading-bot
export DINO_API_KEY=your-api-key
python3 bot.py
```

With no options it reads the NBA and prints gaps of 5 points or more.

## Options

| Option | Default | What it does |
|---|---|---|
| `--league` | `nba` | League values, comma separated: `nba,nfl,nhl,ncaab`. The full list is at https://dino.markets/odds |
| `--market` | `moneyline` | `moneyline`, or `moneyline_3way` for soccer |
| `--min-gap` | `5` | Smallest gap to print and trade, in points |
| `--min-books` | `3` | Sportsbooks needed before a fair price is trusted |
| `--pages` | `1` | Pages of up to 100 games to read per league, 1 credit each |
| `--json` | off | Print JSON in place of the table |
| `--trade` | off | Place real orders (next section) |
| `--stake` | `5` | Dollars per order |
| `--max-orders` | `3` | Most orders in one run |

## Trading

Without `--trade` the bot only reads prices. With it, the bot buys each side whose gap is `--min-gap` or more, which means Kalshi is cheaper than fair.

```bash
pip install cryptography                          # signs the requests to Kalshi
export KALSHI_API_KEY_ID=your-key-id              # Kalshi, Account and security, API Keys
export KALSHI_PRIVATE_KEY_PATH=~/kalshi-key.key   # the key file Kalshi gave you
python3 bot.py --league nba,nfl --trade --stake 5 --max-orders 3
```

What an order is:

- A buy of as many contracts as `--stake` dollars covers, at the price in the table or better. Fees come on top.
- Immediate or cancel. Whatever does not fill at once is cancelled, so no order is left resting on the book.
- One order per market. Each order is written to `orders.json`, next to `bot.py`, before it is sent. A market recorded there as bought is skipped on later runs. So is one whose answer never came back, because that order may have gone through: check your account, then remove its entry to let the bot try again. A market where nothing was bought is tried again on the next run.

What it skips: games in play and sides where Kalshi is dearer than fair. It never sells.

Your keys stay on your computer. The key file is read from your disk and only signs requests sent to Kalshi. dino.markets receives your dino.markets API key and nothing else.

The order step is new. Start with the default $5 stake. Each order prints `bought`, `none` or `check`, and `orders.json` keeps the same record.

## How the fair price is built

1. For each sportsbook, turn every decimal price into a probability (1 divided by the price). These add up to more than 1. The extra is the bookmaker's margin.
2. Divide each probability by the book's total, so the book adds up to exactly 1.
3. Take the median across all sportsbooks for each side, then scale the sides to add up to 1.

Prediction markets and betting exchanges are left out of the fair price, so it comes from sportsbooks only.

## Limits

- The gap and the price cap do not include Kalshi fees or the cost of moving money in and out.
- A big gap is sometimes a stale price or news one side has not caught up with. dino.markets reads Kalshi about every 10 seconds and sportsbooks every 30 seconds to 5 minutes.
- Sportsbooks can be wrong. A fair price from many books is a good estimate, and no more than that.
- You can lose money. This is a tool, not advice.

## Polymarket

The same bot for Polymarket: https://github.com/dino-markets/polymarket-sports-trading-bot

## License

MIT
