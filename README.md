# Markets Made Simple bot · @abedikingsley1

Posts three image cards to X every weekday, free, through Buffer:

| Lagos time | Post | Data |
|---|---|---|
| 7:30 am | Morning Market Card | NGX ASI, naira (official), 1-year T-bill, Bitcoin, Brent oil |
| 12:30 pm | Investing Lesson (30 lessons, in order) | `lessons.json` |
| 4:30 pm | Market Close Card (trading days only) | NGX index, breadth, value traded, top 3 gainers/losers |
| ~6:10 pm | Telegram helper for your own "What this means for investors" post | Market headlines |

Buffer's free plan allows 15 posts a week. This bot uses exactly 15 (3 × 5 weekdays).
Your own posts made directly on X don't count.

## Files
- `mms_bot.py`: the bot (modes: `check`, `preview`, `morning`, `close`, `evening`)
- `render.py`: draws the cards
- `lessons.json`: the 30 Investing Lessons (edit to add more; they repeat after #30)
- `state.json`: memory (what's been posted, last naira and T-bill rates)
- `fonts/`: Fira Sans (SIL Open Font License)
- `posts/`: today's card images (Buffer collects them from here; older than 21 days are removed)
- `.github/workflows/markets.yml`: the schedule

## Secrets needed (Settings → Secrets and variables → Actions)
`BUFFER_API_KEY`, `NGN_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`

## Run by hand
Actions → Markets Made Simple → Run workflow → choose a mode.
- `check`: tests every connection and sends the result to Telegram
- `preview`: makes today's cards and sends them to Telegram only (nothing posted)
- `morning` / `close`: schedule the real posts (tick *Force* to run at a weekend or again today)

## Rules the bot follows
Education, not advice: no buy/sell calls, no price targets, no links in posts, every card shows its sources.
