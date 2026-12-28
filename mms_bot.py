"""Markets Made Simple bot  (X: @abedikingsley1)

Modes (python mms_bot.py <mode>):
  check    - test Buffer + Telegram connections, show the X channel found
  preview  - build today's cards from live data and send them to Telegram only
  morning  - schedule the 7:30am Morning Market Card + 12:30pm Investing Lesson
  close    - schedule the 4:30pm Market Close Card (only on NGX trading days)
  evening  - send you a Telegram "investor story" helper to post yourself
  approvals- (APPROVAL_MODE=telegram) read your Post/Skip taps and schedule approved cards

Posts go to X through Buffer (free plan: 15 posts a week; this bot uses 15).
Secrets (GitHub > Settings > Secrets and variables > Actions):
  BUFFER_API_KEY, NGN_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
"""
import csv, io, json, os, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

import requests
import render

LAGOS = ZoneInfo("Africa/Lagos")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")
LESSONS_FILE = os.path.join(HERE, "lessons.json")
POSTS_DIR = os.path.join(HERE, "posts")

BUFFER_KEY = os.environ.get("BUFFER_API_KEY", "").strip()
NGN_KEY = os.environ.get("NGN_API_KEY", "").strip()
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
REPO = os.environ.get("GITHUB_REPOSITORY", "ABEDIKINGSLEY/markets-made-simple")
FORCE = os.environ.get("FORCE", "") == "1"          # run even at weekends / if already done
NO_GIT = os.environ.get("NO_GIT", "") == "1"        # local testing only
# auto     = posts automatically; you can delete it in Buffer before it goes out
# buffer   = saved as a Buffer DRAFT; you open Buffer and tap Schedule
# telegram = sent to Telegram with Post / Skip buttons; nothing posts without your tap
APPROVAL_MODE = (os.environ.get("APPROVAL_MODE", "") or "auto").strip().lower()
if APPROVAL_MODE not in ("auto", "buffer", "telegram"):
    APPROVAL_MODE = "auto"

NGN_BASE = "https://api.ngnmarket.com/v1"
BUFFER_GQL = "https://api.buffer.com"
BUFFER_UPLOAD = "https://uploads.buffer.com/uploads/url"
UA = {"User-Agent": "MarketsMadeSimpleBot/1.0 (+github.com/%s)" % REPO}

POST_TIMES = {"morning": (7, 30), "lesson": (12, 30), "close": (16, 30)}


def log(*a):
    print(datetime.now(LAGOS).strftime("%H:%M:%S"), *a, flush=True)


def now():
    return datetime.now(LAGOS)


# ------------------------------------------------------------------ helpers
def http(method, url, tries=3, **kw):
    kw.setdefault("timeout", 30)
    last = None
    for i in range(tries):
        try:
            r = requests.request(method, url, **kw)
            if r.status_code >= 500 or r.status_code == 429:
                last = "HTTP %s" % r.status_code
                time.sleep(3 * (i + 1)); continue
            return r
        except requests.RequestException as e:
            last = str(e); time.sleep(3 * (i + 1))
    raise RuntimeError("%s %s failed: %s" % (method, url, last))


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st):
    with open(STATE_FILE, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)


def num(x):
    try:
        if isinstance(x, str):
            x = x.replace(",", "").replace("₦", "").replace("%", "").strip()
        return float(x)
    except Exception:
        return None


def fmt_pct(p, dp=2):
    if p is None: return "—"
    return ("+" if p > 0 else "") + ("%.*f%%" % (dp, p)).replace("-", "-")


def fmt_money_short(v):
    if v is None: return "—"
    for div, suf in ((1e12, "tn"), (1e9, "bn"), (1e6, "m")):
        if v >= div: return "₦%.1f%s" % (v / div, suf)
    return "₦{:,.0f}".format(v)


def date_label(d):
    return d.strftime("%a %-d %b %Y")


def short_date(iso):
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%-d %b")
    except Exception:
        return iso


# ------------------------------------------------------------------ data
def ngn(path, params=None):
    if not NGN_KEY:
        raise RuntimeError("NGN_API_KEY secret is missing")
    r = http("GET", NGN_BASE + path, params=params,
             headers={"Authorization": "Bearer " + NGN_KEY, **UA})
    try:
        body = r.json()
    except Exception:
        raise RuntimeError("NGN Market %s: not JSON (HTTP %s)" % (path, r.status_code))
    if r.status_code != 200 or not body.get("success", True):
        msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
        raise RuntimeError("NGN Market %s: HTTP %s %s" % (path, r.status_code, msg))
    return body.get("data"), body.get("meta") or {}


def get_snapshot():
    d, _ = ngn("/market/snapshot")
    b = d.get("breadth") or {}
    return {
        "date": str(d.get("date", ""))[:10],
        "asi": num(d.get("asi")), "chg": num(d.get("asi_change")), "pct": num(d.get("asi_change_percent")),
        "value": num(d.get("value_traded")), "volume": num(d.get("volume")),
        "adv": b.get("advancers"), "dec": b.get("decliners"),
    }


def _find_list(d):
    if isinstance(d, list): return d
    if isinstance(d, dict):
        for k in ("companies", "items", "results", "data", "rows"):
            if isinstance(d.get(k), list): return d[k]
    return []


def get_companies():
    out, page = [], 1
    while page <= 6:
        d, meta = ngn("/companies", {"page": page, "limit": 100})
        rows = _find_list(d)
        out += rows
        pag = (meta.get("pagination") if isinstance(meta, dict) else None) or (d.get("pagination") if isinstance(d, dict) else None) or {}
        total_pages = pag.get("total_pages") or pag.get("pages")
        if not rows or len(rows) < 100 or (total_pages and page >= int(total_pages)):
            break
        page += 1
    clean = []
    for c in out:
        sym = c.get("symbol") or c.get("ticker")
        price = num(c.get("current_price", c.get("price", c.get("close"))))
        pct = num(c.get("price_change_percent", c.get("change_percent")))
        vol = num(c.get("volume")) or 0
        if sym and price and pct is not None:
            clean.append({"symbol": sym, "price": price, "pct": pct, "volume": vol})
    return clean


def movers(companies):
    traded = [c for c in companies if c["volume"] > 0] or companies
    g = sorted([c for c in traded if c["pct"] > 0], key=lambda c: -c["pct"])[:3]
    l = sorted([c for c in traded if c["pct"] < 0], key=lambda c: c["pct"])[:3]
    f = lambda c: (c["symbol"], "₦{:,.2f}".format(c["price"]), fmt_pct(c["pct"]))
    return [f(c) for c in g], [f(c) for c in l]


def get_naira_ngn():
    """USD rate from NGN Market /forex/current (tolerant parser). May not be the official rate."""
    d, _ = ngn("/forex/current")
    keys = ("official", "cbn", "nfem", "central", "mid", "rate", "value", "price", "sell", "selling", "buy")

    def pick(obj):
        if isinstance(obj, (int, float)): return float(obj)
        if isinstance(obj, dict):
            for k in keys:
                for kk, v in obj.items():
                    if kk.lower() == k and num(v): return num(v)
        return None

    cands = []
    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k).upper() in ("USD", "USDNGN", "USD/NGN"):
                    cands.append(pick(v))
            tag = " ".join(str(o.get(k, "")) for k in ("currency", "code", "source", "pair", "symbol", "from", "base")).upper()
            if "USD" in tag:
                cands.append(pick(o))
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(d)
    for v in cands:
        if v and 300 < v < 10000:
            return v
    raise RuntimeError("could not find USD/NGN in /forex/current")


def get_naira_cbn():
    """Official CBN rate via Frankfurter (free, no key): returns (rate, date)."""
    r = http("GET", "https://api.frankfurter.dev/v2/providers/cbn/rate/usd/ngn", headers=UA)
    d = r.json()
    rate = num(d.get("rate"))
    if not rate or not 300 < rate < 10000:
        raise RuntimeError("CBN rate missing or out of range: %s" % d)
    return rate, str(d.get("date", ""))[:10]


def get_naira(st, alerts):
    """Verified naira rate. Official CBN figure first; cross-checked against NGN Market and yesterday."""
    cbn = ngnm = None
    try: cbn = get_naira_cbn()
    except Exception as e: alerts.append("Naira: CBN source failed (%s)" % e)
    try: ngnm = get_naira_ngn()
    except Exception as e: log("NGN Market forex failed:", e)
    last = (st.get("naira") or {}).get("rate")
    if cbn:
        rate, dt = cbn
        if ngnm and abs(ngnm / rate - 1) > 0.015:
            log("note: NGN Market forex %.2f differs from CBN %.2f (different rate type); using CBN" % (ngnm, rate))
        if last and abs(rate / last - 1) > 0.05:
            alerts.append("Naira: CBN rate ₦%.2f moved over 5%% from last ₦%.2f, row skipped. Please check." % (rate, last))
            return None
        return rate, dt, "CBN"
    alerts.append("Naira row skipped: the official CBN rate was not available today.")
    return None


def get_tbill(st):
    """1-year (364-day) T-bill stop rate, read from news headlines; falls back to last known."""
    feeds = ["https://nairametrics.com/feed/", "https://nairametrics.com/category/markets/feed/",
             "https://businessday.ng/feed/"]
    pat = re.compile(r"(364-day|one-year|1-year)[^%]*?(?:to|at|of|hits|climbs|rises|falls)\s*(\d{1,2}\.\d{1,2})\s?%", re.I)
    for url in feeds:
        try:
            r = http("GET", url, tries=2, headers=UA)
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                title = (it.findtext("title") or "")
                if "bill" not in title.lower() and "stop rate" not in title.lower(): continue
                m = pat.search(title)
                if not m: continue
                rate = float(m.group(2))
                if not 3 < rate < 40: continue
                pub = it.findtext("pubDate") or ""
                try:
                    pd = datetime.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S").strftime("%Y-%m-%d")
                except Exception:
                    pd = now().strftime("%Y-%m-%d")
                old = st.get("tbill") or {}
                if old.get("rate") != rate:
                    st["tbill"] = {"rate": rate, "prev": old.get("rate"), "date": pd}
                return st["tbill"]
        except Exception as e:
            log("T-bill feed", url, "failed:", e)
    return st.get("tbill")


def get_bitcoin():
    r = http("GET", "https://api.coingecko.com/api/v3/simple/price",
             params={"ids": "bitcoin", "vs_currencies": "usd", "include_24hr_change": "true"}, headers=UA)
    b = r.json()["bitcoin"]
    return float(b["usd"]), float(b.get("usd_24h_change") or 0)


def get_brent():
    """Brent crude: Yahoo Finance chart (BZ=F) first, Stooq as backup."""
    errs = []
    try:
        r = http("GET", "https://query1.finance.yahoo.com/v8/finance/chart/BZ=F",
                 params={"range": "10d", "interval": "1d"}, headers={"User-Agent": "Mozilla/5.0"})
        res = r.json()["chart"]["result"][0]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c]
        ts = [t for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c]
        if len(closes) >= 2 and 20 < closes[-1] < 250:
            d = datetime.fromtimestamp(ts[-1], timezone.utc).strftime("%Y-%m-%d")
            return closes[-1], (closes[-1] / closes[-2] - 1) * 100, d
        errs.append("Yahoo: not enough data")
    except Exception as e:
        errs.append("Yahoo: %s" % e)
    try:
        r = http("GET", "https://stooq.com/q/d/l/", params={"s": "cb.f", "i": "d"}, headers=UA)
        rows = [x for x in csv.DictReader(io.StringIO(r.text)) if num(x.get("Close"))]
        if len(rows) >= 2:
            last, prev = num(rows[-1]["Close"]), num(rows[-2]["Close"])
            if 20 < last < 250:
                return last, (last / prev - 1) * 100, rows[-1]["Date"]
        errs.append("Stooq: no data")
    except Exception as e:
        errs.append("Stooq: %s" % e)
    raise RuntimeError("; ".join(errs))


# ------------------------------------------------------------------ git (images must be public for Buffer)
def git(*args):
    return subprocess.run(["git", *args], cwd=HERE, check=True, capture_output=True, text=True).stdout.strip()


def commit_and_push(msg):
    if NO_GIT: return "local"
    git("config", "user.name", "markets-bot"); git("config", "user.email", "markets-bot@users.noreply.github.com")
    os.makedirs(POSTS_DIR, exist_ok=True)
    keep = os.path.join(POSTS_DIR, ".gitkeep")
    if not os.path.exists(keep):
        open(keep, "w").close()
    git("add", "-A", "posts", "state.json")
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=HERE).returncode != 0:
        git("commit", "-m", msg)
        for i in range(3):
            try:
                git("push"); break
            except subprocess.CalledProcessError:
                git("pull", "--rebase", "-X", "theirs"); time.sleep(2)
    return git("rev-parse", "HEAD")


def raw_url(sha, path):
    rel = os.path.relpath(path, HERE).replace(os.sep, "/")
    return "https://raw.githubusercontent.com/%s/%s/%s" % (REPO, sha, rel)


def tidy_posts(days=21):
    os.makedirs(POSTS_DIR, exist_ok=True)
    cutoff = time.time() - days * 86400
    for f in os.listdir(POSTS_DIR):
        p = os.path.join(POSTS_DIR, f)
        if f.endswith(".png") and os.path.getmtime(p) < cutoff:
            os.remove(p)


# ------------------------------------------------------------------ Buffer
def gql(query, variables=None):
    if not BUFFER_KEY: raise RuntimeError("BUFFER_API_KEY secret is missing")
    r = http("POST", BUFFER_GQL, json={"query": query, "variables": variables or {}},
             headers={"Authorization": "Bearer " + BUFFER_KEY, "Content-Type": "application/json", **UA})
    body = r.json() if r.content else {}
    if r.status_code != 200 or body.get("errors"):
        raise RuntimeError("Buffer API error (HTTP %s): %s" % (r.status_code, body.get("errors") or r.text[:300]))
    return body["data"]


def buffer_ids(st):
    if st.get("buffer_org") and st.get("buffer_channel"):
        return st["buffer_org"], st["buffer_channel"]
    orgs = gql("query { account { organizations { id name } } }")["account"]["organizations"]
    for o in orgs:
        chans = gql('query { channels(input: {organizationId: "%s"}) { id name service } }' % o["id"])["channels"]
        for ch in chans:
            if str(ch.get("service", "")).lower() in ("twitter", "x"):
                st["buffer_org"], st["buffer_channel"], st["buffer_channel_name"] = o["id"], ch["id"], ch.get("name")
                return o["id"], ch["id"]
    raise RuntimeError("No X (Twitter) channel found in Buffer. Connect @abedikingsley1 in Buffer first.")


def buffer_upload(org, url, filename):
    for attempt in range(4):
        r = http("POST", BUFFER_UPLOAD, json={"url": url, "metadata": {"filename": filename, "organizationId": org}},
                 headers={"Authorization": "Bearer " + BUFFER_KEY, "Content-Type": "application/json", "Prefer": "wait=30", **UA})
        if r.status_code in (200, 201, 202):
            a = r.json(); aid = a.get("id")
            if a.get("status") in (None, "ready") and r.status_code != 202:
                return aid
            wait = 5
            for _ in range(8):
                time.sleep(wait); wait = min(wait * 2, 60)
                q = 'query { assets(input: {organizationId: "%s", ids: ["%s"]}) { edges { node { id status } } } }' % (org, aid)
                edges = gql(q)["assets"]["edges"]
                stt = edges[0]["node"]["status"] if edges else "processing"
                if stt == "ready": return aid
                if stt == "failed": raise RuntimeError("Buffer could not process the image")
            raise RuntimeError("Buffer image still processing after waiting")
        if r.status_code in (404, 422) and attempt < 3:
            log("upload not ready (%s), retrying..." % r.status_code); time.sleep(10); continue
        raise RuntimeError("Buffer upload failed HTTP %s: %s" % (r.status_code, r.text[:300]))


CREATE = """mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id dueAt } }
    ... on MutationError { message }
  }
}"""


def buffer_prepare(st, image_path):
    """Publish the image in the repo and upload it to Buffer. Returns the asset id."""
    org, chan = buffer_ids(st)
    sha = commit_and_push("cards %s" % now().strftime("%Y-%m-%d %H:%M"))
    return buffer_upload(org, raw_url(sha, image_path), os.path.basename(image_path))


def buffer_create(st, text, asset_id, when, draft=False):
    org, chan = buffer_ids(st)
    due = max(when, now() + timedelta(minutes=3)).astimezone(timezone.utc)
    inp = {"text": text, "channelId": chan, "schedulingType": "automatic", "mode": "customScheduled",
           "dueAt": due.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "assets": [{"image": {"id": asset_id}}]}
    if draft:
        inp["saveToDraft"] = True
    res = gql(CREATE, {"input": inp})["createPost"]
    if res.get("__typename") != "PostActionSuccess":
        raise RuntimeError("Buffer refused the post: %s" % res.get("message"))
    post = res["post"]; post["_due_local"] = due.astimezone(LAGOS)
    return post


def buffer_schedule(st, text, image_path, when):
    return buffer_create(st, text, buffer_prepare(st, image_path), when)


def hm(dt):
    return dt.strftime("%-I:%M%p").lower()


def deliver(st, key, label, text, path, when, alerts=None):
    """Send a card out according to APPROVAL_MODE."""
    note = ("\n\n⚠️ " + "\n⚠️ ".join(alerts)) if alerts else ""
    aid = buffer_prepare(st, path)
    if APPROVAL_MODE == "auto":
        post = buffer_create(st, text, aid, when)
        tg_photo(path, "✅ %s posts on X at %s. Something wrong? Open Buffer, go to Queue and delete it before then.%s\n\n%s"
                 % (label, hm(post["_due_local"]), note, text))
    elif APPROVAL_MODE == "buffer":
        buffer_create(st, text, aid, when, draft=True)
        tg_photo(path, "📝 %s saved as a DRAFT in Buffer (planned for %s). To post it: open Buffer, go to Drafts, tap the post, then Schedule.%s\n\n%s"
                 % (label, hm(max(when, now())), note, text))
    else:
        pid = "%s-%s" % (now().strftime("%Y%m%d"), key)
        st.setdefault("pending", {})[pid] = {"text": text, "asset": aid, "due": when.isoformat(), "label": label}
        save_state(st)
        kb = {"inline_keyboard": [[{"text": "✅ Post it", "callback_data": "ok|" + pid},
                                   {"text": "❌ Skip", "callback_data": "no|" + pid}]]}
        tg_photo(path, "👀 Approve %s for %s?%s\n\nTap a button below. Nothing posts without your OK.\n\n%s"
                 % (label, hm(max(when, now())), note, text), markup=kb)


# ------------------------------------------------------------------ Telegram
def tg_text(msg):
    if not (TG_TOKEN and TG_CHAT): log("[telegram]", msg); return
    try:
        http("POST", "https://api.telegram.org/bot%s/sendMessage" % TG_TOKEN,
             data={"chat_id": TG_CHAT, "text": msg[:4000], "disable_web_page_preview": "true"})
    except Exception as e:
        log("telegram failed:", e)


def tg_photo(path, caption="", markup=None):
    if not (TG_TOKEN and TG_CHAT): log("[telegram photo]", path, markup); return
    try:
        data = {"chat_id": TG_CHAT, "caption": caption[:1000]}
        if markup: data["reply_markup"] = json.dumps(markup)
        with open(path, "rb") as f:
            http("POST", "https://api.telegram.org/bot%s/sendPhoto" % TG_TOKEN, data=data, files={"photo": f}, timeout=60)
    except Exception as e:
        log("telegram photo failed:", e)


# ------------------------------------------------------------------ builders
def build_morning(st, path, alerts):
    d = now(); rows = []; srcs = []; cap = []
    try:
        s = get_snapshot()
        age = (d.date() - datetime.strptime(s["date"], "%Y-%m-%d").date()).days
        if age > 7:
            alerts.append("NGX row skipped: latest data is %s days old (%s)." % (age, s["date"]))
        elif s["pct"] is not None and abs(s["pct"]) > 8:
            alerts.append("NGX row skipped: ASI change %.2f%% looks abnormal. Please check." % s["pct"])
        else:
            rows.append({"name": "NGX ASI", "desc": "All-Share Index · " + short_date(s["date"]),
                         "value": "{:,.0f}".format(s["asi"]), "change": fmt_pct(s["pct"]), "good": (s["pct"] or 0) >= 0})
            srcs.append("NGX"); cap.append("NGX ASI: {:,.0f} ({})".format(s["asi"], fmt_pct(s["pct"])))
    except Exception as e:
        alerts.append("NGX row skipped: %s" % e)
    nv = get_naira(st, alerts)
    if nv:
        rate, dt, _ = nv
        n = st.get("naira") or {}
        if n.get("date") != dt:
            if n.get("rate"): n["prev"] = n["rate"]
            n.update({"rate": rate, "date": dt}); st["naira"] = n
        prev = n.get("prev"); pct = (rate / prev - 1) * 100 if prev else None
        rows.append({"name": "Naira", "desc": "₦ per US$ (CBN official) · " + short_date(dt), "value": "₦{:,.2f}".format(rate),
                     "change": fmt_pct(pct) if pct is not None else "—", "good": (None if pct is None or abs(pct) < 0.005 else pct < 0)})
        srcs.append("CBN"); cap.append("Naira: ₦{:,.2f}/$".format(rate))
    t = get_tbill(st)
    if t:
        ch = "%+.2f pts" % (t["rate"] - t["prev"]) if t.get("prev") else "latest"
        rows.append({"name": "T-bill", "desc": "1-year stop rate · " + short_date(t["date"]),
                     "value": "%.2f%%" % t["rate"], "change": ch, "good": None})
        srcs.append("CBN auction"); cap.append("1-yr T-bill: %.2f%%" % t["rate"])
    try:
        p, c = get_bitcoin()
        if abs(c) > 25:
            alerts.append("Bitcoin row skipped: 24h change %.1f%% looks abnormal." % c)
        else:
            rows.append({"name": "Bitcoin", "desc": "US$ · 24-hour change", "value": "${:,.0f}".format(p),
                         "change": fmt_pct(c, 1), "good": c >= 0})
            srcs.append("CoinGecko"); cap.append("Bitcoin: ${:,.0f}".format(p))
    except Exception as e:
        log("bitcoin failed:", e)
    try:
        p, c, dt = get_brent()
        if abs(c) > 12:
            alerts.append("Oil row skipped: daily change %.1f%% looks abnormal." % c)
        else:
            rows.append({"name": "Brent oil", "desc": "US$ per barrel · " + short_date(dt), "value": "${:,.2f}".format(p),
                         "change": fmt_pct(c, 1), "good": c >= 0})
            srcs.append("Yahoo Finance"); cap.append("Brent: ${:,.2f}".format(p))
    except Exception as e:
        log("brent failed:", e)
    if len(rows) < 3:
        raise RuntimeError("Too little verified market data for the Morning Market Card (%d rows). %s" % (len(rows), " | ".join(alerts)))
    render.morning_card(path, date_label(d), rows, "Sources: " + ", ".join(srcs) + ".")
    text = "Morning Market Card · %s\n\n%s\n\n#NGX #Naira #NigerianStocks" % (d.strftime("%a %-d %b"), "\n".join(cap))
    return text[:280]


def build_lesson(st, path):
    """Lessons run in order forever. After the last one they come back as numbered recaps
    (e.g. #36, a recap of #6) with fresh wording, because X rejects identical repeat posts."""
    lessons = json.load(open(LESSONS_FILE))
    total = st.get("lesson_index", 0)
    i = total % len(lessons); rnd = total // len(lessons)
    L = dict(lessons[i]); n = total + 1
    if rnd == 0:
        render.lesson_card(path, n, L)
        text = "Investing Lesson #%d: %s\n\n%s.\n\n#InvestingTips #NGX #PersonalFinance" % (n, L["title"], L["subtitle"])
    else:
        hooks = ["Back to basics", "Worth repeating", "In case you missed it", "Quick refresher"]
        hook = hooks[(rnd - 1) % len(hooks)]
        L["subtitle"] = "%s: a recap of Lesson #%d" % (hook, i + 1)
        render.lesson_card(path, n, L)
        text = "Investing Lesson #%d (%s, recap of #%d): %s\n\n%s.\n\n#InvestingTips #NGX #PersonalFinance" % (
            n, hook.lower(), i + 1, L["title"], lessons[i]["subtitle"])
    return text[:280], total


def build_close(path):
    s = get_snapshot()
    if s["asi"] is None or not 10000 < s["asi"] < 10000000:
        raise RuntimeError("ASI value looks wrong: %s" % s["asi"])
    if s["pct"] is not None and abs(s["pct"]) > 8:
        raise RuntimeError("ASI change %.2f%% looks abnormal; close card held back for you to check" % s["pct"])
    g, l = movers(get_companies())
    # NGX caps most daily moves at about 10%; anything far beyond that is bad data
    g = [x for x in g if num(x[2]) is not None and num(x[2]) <= 11]
    l = [x for x in l if num(x[2]) is not None and num(x[2]) >= -11]
    d = datetime.strptime(s["date"], "%Y-%m-%d")
    adv = s["adv"] if s["adv"] is not None else len(g)
    dec = s["dec"] if s["dec"] is not None else len(l)
    render.close_card(path, date_label(d), "{:,.2f}".format(s["asi"]), "%+.2f" % (s["chg"] or 0), fmt_pct(s["pct"]),
                      adv, dec, fmt_money_short(s["value"]), g, l, "Source: NGX data via NGN Market.")
    lines = ["NGX close · %s" % d.strftime("%a %-d %b"), "",
             "ASI {:,.2f} ({})".format(s["asi"], fmt_pct(s["pct"])), "%s gainers, %s losers" % (adv, dec)]
    if g: lines.append("Top gainer: %s %s" % (g[0][0], g[0][2]))
    if l: lines.append("Top loser: %s %s" % (l[0][0], l[0][2]))
    lines += ["", "#NGX #NigerianStocks"]
    return "\n".join(lines)[:280], s


# ------------------------------------------------------------------ modes
def is_weekday():
    return now().weekday() < 5


def done_today(st, key):
    return st.get("done", {}).get(key) == now().strftime("%Y-%m-%d")


def mark(st, key):
    st.setdefault("done", {})[key] = now().strftime("%Y-%m-%d")


def at(h, m):
    return now().replace(hour=h, minute=m, second=0, microsecond=0)


def mode_morning(st):
    if not FORCE and not is_weekday(): log("weekend: nothing to post"); return
    tidy_posts(); stamp = now().strftime("%Y-%m-%d")
    if FORCE or not done_today(st, "morning"):
        p = os.path.join(POSTS_DIR, stamp + "-morning.png"); alerts = []
        text = build_morning(st, p, alerts)
        deliver(st, "morning", "Morning Market Card", text, p, at(*POST_TIMES["morning"]), alerts)
        mark(st, "morning"); save_state(st)
    if FORCE or not done_today(st, "lesson"):
        p = os.path.join(POSTS_DIR, stamp + "-lesson.png")
        text, total = build_lesson(st, p)
        deliver(st, "lesson", "Investing Lesson #%d" % (total + 1), text, p, at(*POST_TIMES["lesson"]))
        st["lesson_index"] = total + 1; mark(st, "lesson"); save_state(st)
    commit_and_push("state %s" % stamp)


def mode_close(st):
    if not FORCE and not is_weekday(): log("weekend: nothing to post"); return
    if not FORCE and done_today(st, "close"): log("close card already scheduled today"); return
    tidy_posts(); stamp = now().strftime("%Y-%m-%d")
    s = get_snapshot()
    if not FORCE and s["date"] != stamp:
        if now().hour >= 18:
            mark(st, "close"); save_state(st); commit_and_push("no trading %s" % stamp)
            tg_text("ℹ️ No NGX trading data for today (%s). Public holiday? Market Close Card skipped." % stamp)
        else:
            log("NGX data for today not out yet (latest is %s); will try again on the next run" % s["date"])
        return
    p = os.path.join(POSTS_DIR, stamp + "-close.png")
    text, _ = build_close(p)
    deliver(st, "close", "Market Close Card", text, p, at(*POST_TIMES["close"]))
    mark(st, "close"); save_state(st); commit_and_push("state %s close" % stamp)


def headlines(limit=6):
    feeds = ["https://nairametrics.com/category/markets/feed/", "https://businessday.ng/markets/feed/",
             "https://nairametrics.com/feed/"]
    seen, out = set(), []
    for url in feeds:
        try:
            root = ET.fromstring(http("GET", url, tries=2, headers=UA).content)
            for it in root.iter("item"):
                t = (it.findtext("title") or "").strip(); link = (it.findtext("link") or "").strip()
                key = t.lower()[:60]
                if t and key not in seen:
                    seen.add(key); out.append((t, link))
        except Exception as e:
            log("feed failed", url, e)
        if len(out) >= limit: break
    return out[:limit]


def mode_evening(st):
    if not FORCE and not is_weekday(): return
    hs = headlines()
    msg = ["📝 Your evening post helper (post it yourself on X, around 6:30pm)", ""]
    try:
        s = get_snapshot()
        msg.append("Today: ASI {:,.2f} ({}), {} gainers / {} losers.".format(s["asi"], fmt_pct(s["pct"]), s["adv"], s["dec"]))
        msg.append("")
    except Exception:
        pass
    msg.append("Today's market stories:")
    for i, (t, link) in enumerate(hs, 1):
        msg.append("%d. %s\n%s" % (i, t, link))
    msg += ["", "Pick ONE story and fill this in (keep under 280 characters):", "",
            "What this means for investors 👇",
            "1) What happened: …",
            "2) Why it matters: …",
            "3) What to watch: …",
            "", "Rules: facts + your view as opinion. No 'buy/sell' calls, no price targets. No links needed."]
    tg_text("\n".join(msg))


def mode_preview(st):
    import tempfile
    tdir = tempfile.mkdtemp(); stamp = now().strftime("%Y-%m-%d")
    tmp = json.loads(json.dumps(st))
    a = os.path.join(tdir, "preview-morning.png"); al = []; t1 = build_morning(tmp, a, al)
    tg_photo(a, "PREVIEW (not posted)" + (("\n⚠️ " + "\n⚠️ ".join(al)) if al else "") + "\n\n" + t1)
    b = os.path.join(tdir, "preview-lesson.png"); t2, _ = build_lesson(tmp, b); tg_photo(b, "PREVIEW (not posted)\n\n" + t2)
    try:
        c = os.path.join(tdir, "preview-close.png"); t3, _ = build_close(c); tg_photo(c, "PREVIEW (not posted)\n\n" + t3)
    except Exception as e:
        tg_text("Preview: close card failed: %s" % e)
    log("preview done", stamp)


def tg_api(method, **data):
    r = http("POST", "https://api.telegram.org/bot%s/%s" % (TG_TOKEN, method), data=data)
    return r.json()


def mode_approvals(st):
    """Read your Post/Skip taps from Telegram and act on them. Runs every 15 minutes in the day."""
    pend = st.get("pending") or {}
    if not pend:
        log("nothing waiting for approval"); return
    if not (TG_TOKEN and TG_CHAT):
        raise RuntimeError("Telegram secrets are missing, so approvals can't be read")
    res = tg_api("getUpdates", offset=str(st.get("tg_offset", 0)), timeout="0",
                 allowed_updates=json.dumps(["callback_query", "message"]))
    changed = False
    for u in res.get("result", []):
        st["tg_offset"] = u["update_id"] + 1; changed = True
        cq = u.get("callback_query")
        if not cq or str(cq.get("message", {}).get("chat", {}).get("id")) != str(TG_CHAT):
            continue
        action, _, pid = (cq.get("data") or "").partition("|")
        item = pend.get(pid)
        if not item:
            tg_api("answerCallbackQuery", callback_query_id=cq["id"], text="Already handled or expired"); continue
        if action == "ok":
            try:
                post = buffer_create(st, item["text"], item["asset"], datetime.fromisoformat(item["due"]))
                tg_api("answerCallbackQuery", callback_query_id=cq["id"], text="Scheduled ✅")
                tg_text("✅ Approved: %s posts on X at %s." % (item["label"], hm(post["_due_local"])))
            except Exception as e:
                tg_api("answerCallbackQuery", callback_query_id=cq["id"], text="Problem, see message")
                tg_text("⚠️ Could not schedule %s: %s" % (item["label"], e)); continue
        else:
            tg_api("answerCallbackQuery", callback_query_id=cq["id"], text="Skipped")
            tg_text("❌ Skipped: %s will not be posted." % item["label"])
        pend.pop(pid, None)
    for pid, item in list(pend.items()):
        if now() > datetime.fromisoformat(item["due"]) + timedelta(hours=4):
            pend.pop(pid); changed = True
            tg_text("⌛ No answer for %s, so it was not posted." % item["label"])
    st["pending"] = pend
    if changed:
        save_state(st); commit_and_push("approvals %s" % now().strftime("%Y-%m-%d %H:%M"))


def mode_check(st):
    out = []
    try:
        org, chan = buffer_ids(st); save_state(st)
        out.append("✅ Buffer: connected. X channel: %s" % st.get("buffer_channel_name"))
    except Exception as e:
        out.append("❌ Buffer: %s" % e)
    try:
        s = get_snapshot(); out.append("✅ NGN Market: ASI {:,.2f} on {}".format(s["asi"], s["date"]))
    except Exception as e:
        out.append("❌ NGN Market: %s" % e)
    try:
        r, dt = get_naira_cbn(); out.append("✅ Naira (CBN official): ₦{:,.2f} on {}".format(r, dt))
    except Exception as e:
        out.append("❌ Naira (CBN official): %s" % e)
    try:
        out.append("ℹ️ Naira (NGN Market feed, not used on cards): ₦{:,.2f}".format(get_naira_ngn()))
    except Exception as e:
        out.append("ℹ️ NGN Market forex: %s" % e)
    for name, fn in (("Bitcoin", get_bitcoin), ("Brent oil", get_brent)):
        try:
            out.append("✅ %s: %s" % (name, fn()))
        except Exception as e:
            out.append("⚠️ %s: %s (card will skip this row)" % (name, e))
    t = get_tbill(st)
    out.append("✅ T-bill: %s" % t if t else "⚠️ T-bill: not found yet (row skipped until found)")
    out.append("ℹ️ Approval mode: %s" % APPROVAL_MODE)
    msg = "Markets Made Simple bot check\n\n" + "\n".join(out)
    log(msg); tg_text(msg)
    commit_and_push("check")


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else "check").strip().lower()
    st = load_state()
    fn = {"morning": mode_morning, "close": mode_close, "evening": mode_evening,
          "preview": mode_preview, "check": mode_check, "approvals": mode_approvals}.get(mode)
    if not fn:
        print(__doc__); sys.exit(2)
    try:
        fn(st)
    except Exception as e:
        log("ERROR:", e)
        tg_text("⚠️ Markets bot (%s) problem: %s" % (mode, e))
        save_state(st)
        raise


if __name__ == "__main__":
    main()
