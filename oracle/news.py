"""Новости: RSS и GDELT. Оценки тональности и влияния - словарная эвристика, в прогнозы НЕ входят."""
import calendar
import html
import re
import time

import feedparser
import httpx

FEEDS = {
    "CoinDesk": ("https://www.coindesk.com/arc/outboundfeeds/rss/", 0.8),
    "Cointelegraph": ("https://cointelegraph.com/rss", 0.7),
    "Decrypt": ("https://decrypt.co/feed", 0.7),
    "Bitcoin Magazine": ("https://bitcoinmagazine.com/feed", 0.6),
}
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"

TOPICS = [  # тема, шаблон, сила, горизонт
    ("Взлом / инцидент биржи", r"hack|exploit|breach|stolen|halts? withdrawals|outage", 3, "1h-24h"),
    ("Банкротство", r"bankrupt|insolven|chapter 11|liquidat(ion|ed) of", 3, "24h-7d"),
    ("ETF", r"\betfs?\b", 2, "24h-7d"),
    ("Регулирование", r"\bsec\b|regulat|lawsuit|court|\bban(s|ned)?\b|congress|senate|cftc", 2, "24h-7d"),
    ("Центробанки и макро", r"\bfed\b|fomc|interest rate|inflation|\bcpi\b|central bank|ecb|jobs report", 2, "1h-7d"),
    ("Институционалы", r"microstrategy|\bstrategy\b|blackrock|fidelity|treasury|institution|acquires|buys", 2, "7d"),
    ("Геополитика", r"\bwar\b|sanction|tariff|election|geopolit", 2, "24h-7d"),
    ("Майнинг", r"\bminers?\b|mining|hashrate|difficulty", 1, "7d"),
]
POSITIVE = r"surge|rall(y|ies)|soar|jump|gain|approv|inflows?|record high|adopt|buys|acquir|bullish|rebound"
NEGATIVE = r"crash|plunge|drop|falls?\b|slump|hack|ban|lawsuit|outflows?|reject|bankrupt|sell-?off|bearish|fraud|stolen"
RUMOR = r"rumou?r|reportedly|sources say|could|may\b|might|speculat|unconfirmed"
OPINION = r"opinion|analyst|predicts?|says|expects?|price prediction|forecast|\?"
RELEVANT = r"bitcoin|\bbtc\b|crypto|\bfed\b|fomc|\bsec\b|\betfs?\b"


def _clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def classify(item, reliability):
    text = item["title"].lower()
    topic, power, horizon = "Прочее", 1, "24h"
    for name, pattern, p, h in TOPICS:
        if re.search(pattern, text):
            topic, power, horizon = name, p, h
            break
    pos, neg = len(re.findall(POSITIVE, text)), len(re.findall(NEGATIVE, text))
    tone = 0.0 if pos == neg else (pos - neg) / (pos + neg)
    kind = "слух / не подтверждено" if re.search(RUMOR, text) else \
        "мнение / прогноз" if re.search(OPINION, text) else "сообщение о событии"
    conf = "низкая" if kind != "сообщение о событии" or tone == 0 or reliability < 0.7 else "средняя"
    return {**item, "topic": topic, "reliability": reliability, "tone": tone,
            "direction": "позитивное" if tone > 0 else "негативное" if tone < 0 else "неясно",
            "power": power, "horizon": horizon, "kind": kind, "confidence": conf}


def _tokens(title):
    return set(re.findall(r"[a-zа-я0-9]{3,}", title.lower()))


def dedupe(items):
    """Один материал на событие; считаем, сколько изданий о нём написали."""
    out = []
    for it in sorted(items, key=lambda x: x["published"]):
        url, tok = it["url"].split("?")[0].rstrip("/"), _tokens(it["title"])
        for kept in out:
            other = _tokens(kept["title"])
            if url == kept["url"].split("?")[0].rstrip("/") or \
                    len(tok & other) / max(len(tok | other), 1) > 0.55:
                if it["source"] != kept["source"]:
                    kept.setdefault("also", []).append(it["source"])
                break
        else:
            out.append(dict(it))
    return sorted(out, key=lambda x: -x["published"])


def parse_feed(content, source):
    items = []
    for e in feedparser.parse(content).entries:
        when = e.get("published_parsed") or e.get("updated_parsed")
        title, url = _clean(e.get("title")), e.get("link", "")
        if when and title and url.startswith(("https://", "http://")):
            items.append({"title": title, "url": url, "source": source,
                          "published": calendar.timegm(when)})
    return items


def parse_gdelt(payload):
    items = []
    for a in payload.get("articles", []):
        try:
            when = calendar.timegm(time.strptime(a["seendate"], "%Y%m%dT%H%M%SZ"))
        except (KeyError, ValueError):
            continue
        if a.get("url", "").startswith(("https://", "http://")) and a.get("title"):
            items.append({"title": _clean(a["title"]), "url": a["url"],
                          "source": a.get("domain", "GDELT"), "published": when})
    return items


def collect(client=None, now_s=None, limit=80):
    now_s = int(now_s or time.time())
    own = client is None
    client = client or httpx.Client(timeout=20, follow_redirects=True,
                                    headers={"User-Agent": "btc-oracle/1.0"})
    raw, errors = [], []
    try:
        for name, (url, rel) in FEEDS.items():
            try:
                r = client.get(url)
                r.raise_for_status()
                got = parse_feed(r.content, name)
                if not got:
                    errors.append(f"{name}: лента пуста или не разобрана")
                raw += [classify(i, rel) for i in got]
            except httpx.HTTPError as e:
                errors.append(f"{name}: {type(e).__name__}")
        try:
            r = client.get(GDELT_URL, params={"query": "bitcoin sourcelang:english", "mode": "artlist",
                                              "format": "json", "maxrecords": 50, "timespan": "24h"})
            r.raise_for_status()
            raw += [classify(i, 0.5) for i in parse_gdelt(r.json())]
        except (httpx.HTTPError, ValueError) as e:
            errors.append(f"GDELT: {type(e).__name__}")
    finally:
        if own:
            client.close()
    fresh = [i for i in raw if now_s - 3 * 86400 <= i["published"] <= now_s + 600
             and re.search(RELEVANT, i["title"].lower())]
    return dedupe(fresh)[:limit], errors
