"""Summer 2028 product internship watch.

Tracks the well-known PM internship programs and spots their Summer 2028 postings as early as
possible. Run by the cloud scanner after each regular scan.

Two alert levels, each sent as its own email (separate from the regular new-roles email):
  high     a program on the watchlist below opened
  regular  any other company posted a Summer 2028 product internship
"""

import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import direct

TARGET = 2028
LAST = TARGET - 1
FEED_URL = (f"https://raw.githubusercontent.com/SimplifyJobs/Summer{TARGET}-Internships/"
            "dev/.github/scripts/listings.json")

# name, company-name regex, category, tier, program, boards to scan directly
# tier "flagship": the best-known undergrad PM programs. Everything on this list gets a high alert.
WATCHLIST = [
    # Big tech
    ("Google", r"^google\b", "Big tech", "flagship", "Associate Product Manager / Product Manager Intern", []),
    ("Meta", r"^meta\b|^facebook", "Big tech", "flagship", "Rotational Product Manager Intern", []),
    ("Microsoft", r"^microsoft\b", "Big tech", "flagship", "Product Manager Intern", []),
    ("Amazon", r"^amazon\b", "Big tech", "flagship", "Product Manager (Technical) Intern", ["amazon:product manager intern"]),
    ("Apple", r"^apple\b", "Big tech", "known", "Product Management Intern", []),
    ("LinkedIn", r"^linkedin\b", "Big tech", "flagship", "Associate Product Manager Intern", []),
    ("Uber", r"^uber\b", "Big tech", "flagship", "Product Management Intern", []),
    ("Salesforce", r"^salesforce\b", "Big tech", "flagship", "Associate Product Manager Intern",
     ["workday:salesforce.wd12.myworkdayjobs.com/External_Career_Site"]),
    ("Adobe", r"^adobe\b", "Big tech", "known", "Product Manager Intern",
     ["workday:adobe.wd5.myworkdayjobs.com/external_experienced"]),
    ("Intuit", r"^intuit\b", "Big tech", "known", "Product Manager Intern", []),
    ("NVIDIA", r"^nvidia\b", "Big tech", "known", "Product Management Intern",
     ["workday:nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"]),
    ("Atlassian", r"^atlassian\b", "Big tech", "known", "Product Management Intern", []),
    ("ServiceNow", r"^servicenow\b", "Big tech", "known", "Associate Product Manager Intern", []),
    ("Workday", r"^workday\b", "Big tech", "known", "Product Manager Intern",
     ["workday:workday.wd5.myworkdayjobs.com/Workday_Early_Career"]),
    ("Oracle", r"^oracle\b", "Big tech", "known", "Product Manager Intern", []),
    ("TikTok / ByteDance", r"^tiktok\b|^bytedance\b", "Big tech", "known", "Product Manager Intern", []),
    # Consumer tech
    ("DoorDash", r"^doordash\b", "Consumer tech", "flagship", "Associate Product Manager Intern", ["greenhouse:doordashusa"]),
    ("Airbnb", r"^airbnb\b", "Consumer tech", "known", "Product Manager Intern", ["greenhouse:airbnb"]),
    ("Pinterest", r"^pinterest\b", "Consumer tech", "known", "Associate Product Manager Intern", ["greenhouse:pinterest"]),
    ("Snap", r"^snap\b", "Consumer tech", "known", "Product Manager Intern", ["workday:snapchat.wd1.myworkdayjobs.com/snap"]),
    ("Spotify", r"^spotify\b", "Consumer tech", "known", "Product Manager Intern", ["lever:spotify"]),
    ("Instacart", r"^instacart\b", "Consumer tech", "known", "Product Manager Intern", ["greenhouse:instacart"]),
    ("Lyft", r"^lyft\b", "Consumer tech", "known", "Product Manager Intern", ["greenhouse:lyft"]),
    ("Duolingo", r"^duolingo\b", "Consumer tech", "known", "Associate Product Manager Intern",
     ["greenhouse:duolingo", "greenhouse:duolingounirecruitment"]),
    ("Roblox", r"^roblox\b", "Consumer tech", "known", "Product Management Intern", ["greenhouse:roblox"]),
    ("Epic Games", r"^epic games\b", "Consumer tech", "known", "Product Management Intern", ["greenhouse:epicgames"]),
    ("Electronic Arts", r"^electronic arts\b|^ea\b", "Consumer tech", "known", "Product Manager Intern", []),
    ("Dropbox", r"^dropbox\b", "Consumer tech", "known", "Product Manager Intern", ["greenhouse:dropbox"]),
    ("eBay", r"^ebay\b", "Consumer tech", "known", "Product Manager Intern", []),
    ("Expedia", r"^expedia\b", "Consumer tech", "known", "Product Manager Intern", []),
    ("Zillow", r"^zillow\b", "Consumer tech", "known", "Product Manager Intern", []),
    # AI, data and developer tools
    ("Databricks", r"^databricks\b", "AI & dev tools", "known", "Product Management Intern", ["greenhouse:databricks"]),
    ("Datadog", r"^datadog\b", "AI & dev tools", "known", "Product Management Intern", ["greenhouse:datadog"]),
    ("Snowflake", r"^snowflake\b", "AI & dev tools", "known", "Product Management Intern", ["ashby:snowflake"]),
    ("Cloudflare", r"^cloudflare\b", "AI & dev tools", "known", "Product Manager Intern", ["greenhouse:cloudflare"]),
    ("Figma", r"^figma\b", "AI & dev tools", "known", "Product Manager Intern", ["greenhouse:figma"]),
    ("Notion", r"^notion\b", "AI & dev tools", "known", "Product Manager Intern", ["ashby:notion"]),
    ("HubSpot", r"^hubspot\b", "AI & dev tools", "known", "Associate Product Manager Intern", ["greenhouse:hubspotjobs"]),
    ("Twilio", r"^twilio\b", "AI & dev tools", "known", "Product Manager Intern", ["greenhouse:twilio"]),
    # Fintech and finance
    ("Jane Street", r"^jane street\b", "Fintech & finance", "flagship", "Strategy and Product (SP) Intern", ["janestreet:"]),
    ("Capital One", r"^capital one\b", "Fintech & finance", "flagship", "Product Development Intern",
     ["workday:capitalone.wd12.myworkdayjobs.com/Capital_One"]),
    ("Visa", r"^visa\b", "Fintech & finance", "flagship", "Associate Product Manager Intern",
     ["workday:visa.wd5.myworkdayjobs.com/Visa"]),
    ("Coinbase", r"^coinbase\b", "Fintech & finance", "flagship", "Associate Product Manager Intern", ["greenhouse:coinbase"]),
    ("Robinhood", r"^robinhood\b", "Fintech & finance", "known", "Associate Product Manager Intern", ["greenhouse:robinhood"]),
    ("Stripe", r"^stripe\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:stripe"]),
    ("Mastercard", r"^mastercard\b", "Fintech & finance", "known", "Product Management Intern",
     ["workday:mastercard.wd1.myworkdayjobs.com/Campus"]),
    ("American Express", r"^american express\b|^amex\b", "Fintech & finance", "known", "Product Management Intern", []),
    ("PayPal", r"^paypal\b|^venmo\b", "Fintech & finance", "known", "Product Manager Intern",
     ["workday:paypal.wd1.myworkdayjobs.com/jobs"]),
    ("Block / Cash App", r"^block\b|^square\b|^cash app\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:block"]),
    ("Ramp", r"^ramp\b", "Fintech & finance", "known", "Product Manager Intern", ["ashby:ramp"]),
    ("Plaid", r"^plaid\b", "Fintech & finance", "known", "Product Manager Intern", ["ashby:plaid"]),
    ("Affirm", r"^affirm\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:affirm"]),
    ("Chime", r"^chime\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:chime"]),
    ("SoFi", r"^sofi\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:sofi"]),
    ("Brex", r"^brex\b", "Fintech & finance", "known", "Product Manager Intern", ["greenhouse:brex"]),
    ("Goldman Sachs", r"^goldman sachs\b", "Fintech & finance", "known", "Product Management Summer Analyst", []),
    ("JPMorgan Chase", r"^jp ?morgan|^jpmorganchase|^chase\b", "Fintech & finance", "known", "Product Management Intern", []),
    ("Bloomberg", r"^bloomberg\b", "Fintech & finance", "known", "Product Management Intern", []),
    ("Fidelity", r"^fidelity investments\b|^fidelity$", "Fintech & finance", "known", "Product Management Intern", []),
]
WATCH = [dict(name=n, match=re.compile(m, re.I), category=c, tier=t, program=p, boards=b)
         for n, m, c, t, p, b in WATCHLIST]

PM_TITLE = re.compile(direct.PM_RE.pattern + r"|strategy (and|&) product|product development intern", re.I)
SKIP_TITLE = re.compile(r"\bmba\b|ph\.?d|master'?s|\bgraduate\b|senior|staff|principal|new grad|full[- ]time|"
                        r"marketing|class of 20\d\d", re.I)
UNDATED_AFTER = datetime(LAST, 6, 1, tzinfo=timezone.utc).timestamp()  # undated postings after this are for 2028


# ---------- extra fetchers for big companies with their own careers sites ----------

def fetch_amazon(query):
    q = urllib.request.quote(query)
    data = direct._get(f"https://www.amazon.jobs/en/search.json?base_query={q}&result_limit=50&sort=recent")
    for j in data.get("jobs", []):
        try:
            posted = datetime.strptime(j.get("posted_date", ""), "%B %d, %Y").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            posted = None
        yield {"title": j["title"], "company": "Amazon", "url": "https://www.amazon.jobs" + j["job_path"],
               "canon": f"amazon:{j.get('id_icims') or j['job_path']}", "ats": "amazon",
               "locations": [j.get("normalized_location") or j.get("location") or ""], "posted": posted,
               "text": j.get("description_short") or ""}


def fetch_janestreet(_):
    """Jane Street's own job list. The Strategy and Product role has no 'intern' in its title."""
    data = direct._get("https://www.janestreet.com/jobs/main.json")
    try:  # posting dates come from their Greenhouse board
        gh = direct._get("https://boards-api.greenhouse.io/v1/boards/janestreet/jobs").get("jobs", [])
        published = {j["id"]: direct._iso(j.get("first_published") or "") for j in gh}
    except Exception:
        published = {}
    city = {"NYC": "New York, NY", "LDN": "London, UK", "HKG": "Hong Kong", "SGP": "Singapore", "AMS": "Amsterdam"}
    for j in data:
        if j.get("availability") != "Summer Internship" or not re.search(r"product", j.get("position", ""), re.I):
            continue
        yield {"title": f"{j['position']} Intern", "company": "Jane Street",
               "url": f"https://www.janestreet.com/join-jane-street/position/{j['id']}/",
               "canon": f"gh:{j['id']}", "ats": "janestreet",
               "locations": [city.get(j.get("city"), j.get("city") or "")], "posted": published.get(j["id"]),
               "text": re.sub(r"<[^>]+>", " ", j.get("overview") or "")}


FETCHERS = {**direct.FETCHERS, "amazon": fetch_amazon, "janestreet": fetch_janestreet}


def watch_boards():
    """Boards the watchlist needs scanned, as {(ats, slug): company name}."""
    out = {}
    for w in WATCH:
        for b in w["boards"]:
            ats, _, slug = b.partition(":")
            out[(ats, slug)] = w["name"]
    return out


# ---------- deciding whether a posting is for Summer 2028 ----------

def which_summer(title, text="", terms=None, posted=None, first_seen=None):
    """TARGET, LAST or None (can't tell / other term)."""
    years = {int(y) for y in re.findall(r"\b(20\d\d)\b", re.sub(r"class of 20\d\d", "", title, flags=re.I))}
    if years:
        return TARGET if TARGET in years else LAST if LAST in years else None
    if direct.OTHER_TERM_RE.search(title) and not re.search(r"summer", title, re.I):
        return None
    if terms:
        if f"Summer {LAST}" in terms:
            return LAST
        if f"Summer {TARGET}" in terms:
            return TARGET
    if text:
        if re.search(rf"summer (of )?{TARGET}|{TARGET} summer", text, re.I):
            return TARGET
        if re.search(rf"summer (of )?{LAST}|{LAST} summer", text, re.I):
            return LAST
        # "Available to start full-time in September 2029" -> a Summer 2028 internship
        if re.search(rf"(full[- ]time|graduat\w*)[^.]{{0,40}}\b{TARGET + 1}\b", text, re.I):
            return TARGET
        if re.search(rf"(full[- ]time|graduat\w*)[^.]{{0,40}}\b{TARGET}\b", text, re.I):
            return LAST
    when = posted or first_seen
    if when:
        return TARGET if when >= UNDATED_AFTER else LAST
    return None


def watch_for(company):
    for w in WATCH:
        if w["match"].search((company or "").strip()):
            return w
    return None


def is_pm_intern(title):
    return bool(PM_TITLE.search(title)) and not SKIP_TITLE.search(title) and (
        direct.INTERN_RE.search(title) or re.search(r"strategy (and|&) product", title, re.I))


# ---------- gathering ----------

def feed_listings(current_listings):
    """The Summer 2028 community list once it exists, plus the current one (it tags some roles 2028)."""
    out = list(current_listings or [])
    try:
        req = urllib.request.Request(FEED_URL, headers={"User-Agent": "autoapply/0.2"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            seen = {x["id"] for x in out}
            out += [x for x in json.load(resp) if x["id"] not in seen]
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"::warning::Summer {TARGET} list: {e}")
    except Exception as e:
        print(f"::warning::Summer {TARGET} list: {e}")
    return out


def scan_watch_boards(skip):
    """Fetches the watchlist boards the main scan didn't already cover."""
    from concurrent.futures import ThreadPoolExecutor
    boards = {k: v for k, v in watch_boards().items() if k not in skip}

    def one(item):
        (ats, slug), name = item
        try:
            return [dict(p, company=p.get("company") or name) for p in FETCHERS[ats](slug)]
        except Exception as e:
            print(f"::warning::watch board {ats}:{slug}: {e}")
            return []
    with ThreadPoolExecutor(8) as ex:
        return [p for ps in ex.map(one, boards.items()) for p in ps]


def candidates(raw, prev_seen):
    """Every product internship we know of, with the summer it's for. raw = {"listings", "pm_posts"}."""
    out = {}
    for x in raw.get("listings") or []:
        if not PM_TITLE.search(x["title"]) or SKIP_TITLE.search(x["title"]):
            continue
        locs = x.get("locations") or []
        if direct.NON_US_RE.search(x["title"]) or (locs and all(direct.NON_US_RE.search(l) for l in locs)):
            continue
        jid = direct.canon(x["url"]) or f"simplify:{x['id']}"
        out[jid] = {
            "id": jid, "company": x["company_name"], "title": x["title"], "url": x["url"],
            "locations": x.get("locations") or [], "date_posted": x.get("date_posted"),
            "active": bool(x.get("active") and x.get("is_visible", True)),
            "summer": which_summer(x["title"], terms=x.get("terms") or [], posted=x.get("date_posted")),
        }
    for p in raw.get("pm_posts") or []:
        if not is_pm_intern(p["title"]):
            continue
        jid = p["canon"]
        locs = [l for l in p.get("locations") or [] if l]
        if not direct.is_us(locs, p["title"]):
            continue
        summer = which_summer(p["title"], p.get("text") or "", posted=p.get("posted"),
                              first_seen=prev_seen.get(jid) or time.time())
        prior = out.get(jid)
        out[jid] = {
            "id": jid, "company": (prior or {}).get("company") or p["company"], "title": p["title"], "url": p["url"],
            "locations": locs, "date_posted": int(p["posted"]) if p.get("posted") else (prior or {}).get("date_posted"),
            "active": True,
            # The community list's term tags beat our guess for undated postings.
            "summer": (prior or {}).get("summer") if prior and prior.get("summer") else summer,
        }
    return out


# ---------- the run ----------

def load_previous(site_url):
    if not site_url:
        return {}
    req = urllib.request.Request(f"{site_url}/forecast.json?t={int(time.time())}",
                                 headers={"User-Agent": "autoapply-cloud", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def build(raw, prev):
    """Works out the watchlist status and which postings need an alert.

    Returns (forecast data, [postings to alert on])."""
    now = int(time.time())
    seen = dict(prev.get("seen") or {})
    alerted = dict(prev.get("alerted") or {})
    known = {k["id"]: k for k in prev.get("postings") or []}   # every Summer 2028 PM posting ever spotted
    first_run = not prev

    cands = candidates(raw, seen)
    for jid in cands:
        seen.setdefault(jid, now)

    # Summer 2028 postings
    for jid, c in cands.items():
        if c["summer"] != TARGET:
            continue
        w = watch_for(c["company"])
        known[jid] = {**{k: c[k] for k in ("id", "company", "title", "url", "locations", "date_posted")},
                      "watch": w["name"] if w else None, "tier": w["tier"] if w else None,
                      "level": "high" if w else "regular", "first_seen": known.get(jid, {}).get("first_seen") or seen[jid]}
    for jid, k in known.items():
        k["active"] = bool(cands.get(jid, {}).get("active")) if jid in cands else False

    to_alert = []
    for jid, k in known.items():
        if jid in alerted:
            continue
        if first_run:
            alerted[jid] = now  # already open before tracking began: shown on the page, not emailed
        elif k["active"]:
            to_alert.append(k)
            alerted[jid] = now  # the caller removes this again if the email fails

    # Watchlist status
    watch = []
    for w in WATCH:
        opened = [k for k in known.values() if k["watch"] == w["name"]]
        last = [c for c in cands.values() if c["summer"] == LAST and w["match"].search(c["company"].strip())
                and (c.get("date_posted") or 0) >= datetime(LAST - 1, 4, 1, tzinfo=timezone.utc).timestamp()]
        last.sort(key=lambda c: c["date_posted"])
        prev_cycle = last[0] if last else None
        expected = None
        if prev_cycle:
            d = datetime.fromtimestamp(prev_cycle["date_posted"], timezone.utc)
            expected = d.replace(year=d.year + 1).strftime("%b %Y")
        status = "open" if any(k["active"] for k in opened) else "closed" if opened else "waiting"
        watch.append({
            "name": w["name"], "category": w["category"], "tier": w["tier"], "program": w["program"],
            "status": status,
            "opened": min((k["first_seen"] for k in opened), default=None),
            "postings": sorted((k["id"] for k in opened), key=lambda i: -known[i]["first_seen"]),
            "last_cycle": {"date": prev_cycle["date_posted"], "title": prev_cycle["title"], "url": prev_cycle["url"],
                           "open_now": prev_cycle["active"]} if prev_cycle else None,
            "expected": expected,
            "scanned_directly": bool(w["boards"]),
        })

    cutoff = now - 400 * 86400
    data = {
        "updated": now, "target": TARGET, "watch": watch,
        "postings": sorted(known.values(), key=lambda k: -k["first_seen"]),
        "seen": {k: v for k, v in seen.items() if v >= cutoff or k in cands},
        "alerted": alerted,
    }
    return data, to_alert


# ---------- emails ----------

def _rows(items, color):
    out = []
    for k in items:
        where = ", ".join(k["locations"][:2]) + (f" +{len(k['locations']) - 2}" if len(k["locations"]) > 2 else "")
        flag = (f"<span style='background:{color};color:#fff;border-radius:9px;padding:1px 7px;font-size:11px;"
                f"font-weight:700'>{'FLAGSHIP' if k.get('tier') == 'flagship' else 'WATCHLIST'}</span> ") if k.get("watch") else ""
        out.append(
            f"<tr><td style='padding:12px 0;border-bottom:1px solid #eee'>{flag}<b style='font-size:15px'>"
            f"{html.escape(k['company'])}</b><br><span style='font-size:14px'>{html.escape(k['title'])}</span><br>"
            f"<span style='color:#666;font-size:12px'>{html.escape(where)}</span></td>"
            f"<td style='padding:12px 0;border-bottom:1px solid #eee;text-align:right;vertical-align:middle'>"
            f"<a href='{html.escape(k['url'])}' style='background:{color};color:#fff;text-decoration:none;"
            f"border-radius:8px;padding:8px 14px;font-weight:700;font-size:13px;white-space:nowrap'>Apply now</a></td></tr>")
    return "".join(out)


def alert_email(level, items, site_url):
    """(subject, text, html) for one alert level."""
    names = list(dict.fromkeys(k["company"] for k in items))
    who = ", ".join(names[:3]) + (f" +{len(names) - 3} more" if len(names) > 3 else "")
    if level == "high":
        color, banner = "#dc2626", "HIGH ALERT · Summer 2028 PM internship open"
        subject = (f"🚨 HIGH ALERT: {items[0]['company']} {items[0]['title']} is open (Summer {TARGET})" if len(items) == 1
                   else f"🚨 HIGH ALERT: {len(items)} top Summer {TARGET} PM internships just opened: {who}")
        note = ("These are well-established PM programs from your watchlist. They fill fast and many "
                "review applications on a rolling basis, so apply today.")
    else:
        color, banner = "#d97706", "Summer 2028 PM internship posted"
        subject = (f"🔔 Summer {TARGET} PM internship: {items[0]['company']}, {items[0]['title']}" if len(items) == 1
                   else f"🔔 {len(items)} new Summer {TARGET} PM internships: {who}")
        note = "Product internships for Summer 2028 from companies outside your watchlist."
    body = (f"<div style='font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:640px'>"
            f"<div style='background:{color};color:#fff;border-radius:12px;padding:16px 18px;margin-bottom:6px'>"
            f"<div style='font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;opacity:.9'>{banner}</div>"
            f"<div style='font-size:20px;font-weight:800;margin-top:4px'>{html.escape(who)}</div></div>"
            f"<p style='color:#444;font-size:13px'>{note}</p>"
            f"<table style='width:100%;border-collapse:collapse'>{_rows(items, color)}</table>"
            f"<p style='color:#666;font-size:12px;margin-top:18px'><a href='{html.escape(site_url)}/watch.html'>"
            f"See the full Summer {TARGET} PM watchlist</a>.</p></div>")
    text = "\n".join(f"{k['company']} | {k['title']} | {k['url']}" for k in items)
    return subject, text, body
