"""Early-career program tracker: sophomore/first-year internships, early-ID summits, quant
insight programs, fellowships.

The program list lives in programs.yaml. Each cloud scan checks every program three ways:

  board   the company's own job board (Greenhouse, Lever, Ashby, Workday, SmartRecruiters),
          looking for a posting whose title matches the program's `title` pattern
  list    the SimplifyJobs community lists (Summer 2027 and 2028)
  page    the program's own web page, read for "applications open" / "closed" wording

When a program goes from not-open to open you get an email:
  high      it's open to your class year (programs.class_year in search.yaml)
  regular   it opened, but for other class years
  reminder  an open program you qualify for closes within programs.remind_days days
"""

import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

import yaml

from . import direct
from .config import ROOT

BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

CLOSED_RE = re.compile(
    r"applications? (are|is|have|has) (now |been |currently )?closed|no longer (accepting|taking)|"
    r"not (currently )?(accepting|open)|(applications?|portal|registration) (will )?(re-?)?opens? "
    r"(in|on|this|next|later|soon|again)|check back|stay tuned|coming soon|"
    r"sign up (to|for) (be notified|get notified|updates|our)|join (our|the) (talent community|interest list|mailing list)|"
    r"deadline has passed|application (period|window|cycle) (has )?(ended|closed)|currently closed|"
    r"applications? closed", re.I)
OPEN_RE = re.compile(
    r"applications? (are |is )?(now )?open\b|now accepting|accepting applications|"
    r"apply (now|today|by|before)|applications? (are )?due|application deadline|"
    r"submit (your|an) application|start (your|an) application|register now|applications? close[sd]? (on )?\w+ \d", re.I)


def load_config(search):
    cfg = dict(search.get("programs") or {})
    cfg.setdefault("class_year", 2029)
    cfg.setdefault("remind_days", 5)
    return cfg


def load_programs():
    with open(ROOT / "programs.yaml") as f:
        data = yaml.safe_load(f) or {}
    out = []
    for p in data.get("programs") or []:
        p = dict(p)
        p["id"] = p.get("id") or re.sub(r"[^a-z0-9]+", "-", p["name"].lower()).strip("-")
        p["boards"] = p.get("boards") or []
        p["class_years"] = p.get("class_years") or []
        for k in ("deadline", "verified"):
            if p.get(k) is not None:
                p[k] = str(p[k])
        out.append(p)
    return out


def season(ts=None):
    """Recruiting season label: postings from July 2026 to June 2027 belong to '2026-27'."""
    d = datetime.fromtimestamp(ts or time.time(), timezone.utc)
    y = d.year if d.month >= 7 else d.year - 1
    return f"{y}-{str(y + 1)[2:]}"


def eligible(p, class_year):
    """True / False, or None when the program doesn't state a class year."""
    if not p["class_years"]:
        return None
    return class_year in p["class_years"]


# ---------- detection ----------

def _workday_search(slug, text):
    host, site = slug.split("/", 1)
    tenant = host.split(".")[0]
    data = direct._get(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                       {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": text})
    for j in data.get("jobPostings") or []:
        url = f"https://{host}/en-US/{site}{j.get('externalPath', '')}"
        age = direct._workday_age(j.get("postedOn"))
        yield {"title": j.get("title", ""), "url": url, "canon": direct.canon(url) or url,
               "locations": [j.get("locationsText") or ""],
               "posted": time.time() - age * 86400 if age is not None else None}


def _greenhouse_eu(slug):
    data = direct._get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    for j in data.get("jobs", []):
        yield {"title": j["title"], "url": j.get("absolute_url") or f"https://job-boards.eu.greenhouse.io/{slug}/jobs/{j['id']}",
               "canon": f"gh:{j['id']}", "locations": [(j.get("location") or {}).get("name") or ""],
               "posted": direct._iso(j.get("first_published") or j.get("updated_at") or "")}


def _avature(host, search_text):
    """Avature careers sites (e.g. bloomberg.avature.net): keyword job search plus the events list."""
    link = re.compile(r'<a[^>]+href="(https://' + re.escape(host) +
                      r'/(?:careers/JobDetail|events/EventDetail)[^"]+)"[^>]*>\s*([^<]{3,200}?)\s*</a>')
    def get(url):
        for attempt in range(2):
            try:
                time.sleep(1.5)   # Avature throttles bursts of requests
                req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.read().decode("utf-8", "replace")
            except (urllib.error.URLError, TimeoutError):
                if attempt:
                    raise
                time.sleep(10)

    seen = set()

    def parse(body):
        out = []
        for href, title in link.findall(body):
            title, href = html.unescape(title).strip(), html.unescape(href)
            if href in seen or re.fullmatch(r"apply|find out more\s*>?|learn more", title, re.I):
                continue
            seen.add(href)
            out.append({"title": title, "url": href, "canon": href, "locations": [], "posted": None})
        return out

    yield from parse(get(f"https://{host}/events/EventsList?jobRecordsPerPage=50"))
    for term in [t.strip() for t in (search_text or "").split(",") if t.strip()]:
        q = urllib.request.quote(term)
        for offset in (0, 12, 24):
            body = get(f"https://{host}/careers/SearchJobs/{q}?jobRecordsPerPage=12&jobOffset={offset}")
            yield from parse(body)
            if len(set(link.findall(body))) < 24:   # a full page has 12 jobs, each linked twice
                break


FETCHERS = {**direct.FETCHERS, "greenhouse_eu": _greenhouse_eu, "avature": None}


def _board_posts(ats, slug, search_text):
    if ats == "workday":
        return list(_workday_search(slug, search_text))
    if ats == "avature":
        return list(_avature(slug, search_text))
    return list(FETCHERS[ats](slug))


def scan_boards(programs):
    """{program id: [matching postings]} from the companies' own job boards."""
    jobs = []
    for p in programs:
        if not p.get("title"):
            continue
        rx = re.compile(p["title"], re.I)
        for b in p["boards"]:
            ats, _, slug = b.partition(":")
            if ats in FETCHERS:
                jobs.append((p, rx, ats, slug))
    cache = {}

    def fetch(key):
        ats, slug, text = key
        try:
            return key, _board_posts(ats, slug, text)
        except Exception as e:
            print(f"::warning::program board {ats}:{slug}: {e}")
            return key, None
    # Avature: one fetch per site, searching every term any program asks for.
    av_terms = {}
    for p, rx, ats, slug in jobs:
        if ats == "avature":
            av_terms.setdefault(slug, set()).update(t.strip() for t in (p.get("search") or "").split(",") if t.strip())

    def key_of(p, ats, slug):
        if ats == "avature":
            return (ats, slug, ", ".join(sorted(av_terms[slug])))
        return (ats, slug, p.get("search") or p["name"].split()[-1]) if ats == "workday" else (ats, slug, "")
    keys = {key_of(p, ats, slug) for p, rx, ats, slug in jobs}
    # Workday rate-limits across all its customers' sites (and the main scan just used it), so go one at a time.
    with ThreadPoolExecutor(8) as ex:
        cache.update(ex.map(fetch, [k for k in keys if k[0] != "workday"]))
    for k in sorted(k for k in keys if k[0] == "workday"):
        time.sleep(3)
        cache.update([fetch(k)])

    found, failed = {}, set()
    for p, rx, ats, slug in jobs:
        key = key_of(p, ats, slug)
        posts = cache.get(key)
        if posts is None:
            failed.add(p["id"])
            continue
        for x in posts:
            locs = [l for l in x.get("locations") or [] if l]
            if x.get("url") and rx.search(x.get("title") or "") and direct.is_us(locs, x["title"]):
                found.setdefault(p["id"], []).append({
                    "id": x.get("canon") or x["url"], "title": x["title"], "url": x["url"],
                    "locations": [l for l in x.get("locations") or [] if l],
                    "posted": int(x["posted"]) if x.get("posted") else None, "via": "board"})
    return found, failed


def scan_listings(programs, listings):
    """{program id: [matching postings]} from the community lists."""
    found = {}
    for p in programs:
        if not (p.get("title") and p.get("company")):
            continue
        co, rx = re.compile(p["company"], re.I), re.compile(p["title"], re.I)
        for x in listings or []:
            if not (x.get("active") and x.get("is_visible", True)):
                continue
            if co.search(x.get("company_name") or "") and rx.search(x.get("title") or ""):
                found.setdefault(p["id"], []).append({
                    "id": direct.canon(x["url"]) or f"simplify:{x['id']}", "title": x["title"], "url": x["url"],
                    "locations": x.get("locations") or [], "posted": x.get("date_posted"), "via": "list"})
    return found


def _page_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read(2_000_000).decode(resp.headers.get_content_charset() or "utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", text).strip()


def page_status(url):
    """('open' | 'closed' | 'unknown', evidence snippet, fingerprint of the application wording)."""
    text = _page_text(url)
    closed, opened = CLOSED_RE.search(text), OPEN_RE.search(text)
    y = int(season()[:4])
    if opened and not re.search(rf"\b({y + 1}|{y + 2})\b", text):
        opened = None   # "Apply now" with no current year on the page is usually boilerplate
    m = closed or opened
    snippet = text[max(0, m.start() - 60): m.end() + 80].strip() if m else ""
    # Fingerprint only the sentences that talk about applying, so unrelated page churn is ignored.
    about = " ".join(s for s in re.split(r"(?<=[.!?])\s+", text) if re.search(r"appl|deadline|regist", s, re.I))
    fp = hashlib.sha1(re.sub(r"\d{1,2}:\d\d|\b\d+ (days?|hours?) ago", "", about).encode()).hexdigest()[:12]
    status = "closed" if closed else "open" if opened else "unknown"
    return status, snippet, fp


def scan_pages(programs):
    def one(p):
        if not p.get("url") or p.get("page_check") is False:
            return p["id"], None
        try:
            return p["id"], page_status(p["url"])
        except Exception as e:
            return p["id"], ("error", str(e)[:120], None)
    with ThreadPoolExecutor(8) as ex:
        return dict(ex.map(one, programs))


# ---------- the run ----------

def load_previous(site_url):
    if not site_url:
        return {}
    req = urllib.request.Request(f"{site_url}/programs.json?t={int(time.time())}",
                                 headers={"User-Agent": "autoapply-cloud", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def _deadline_ts(p):
    d = p.get("deadline")
    if not d:
        return None
    try:
        return datetime.combine(date.fromisoformat(str(d)), datetime.max.time(), timezone.utc).timestamp()
    except ValueError:
        return None


def build(programs, boards, listings, pages, prev, cfg, failed_boards=()):
    """Status for every program, and the alerts to send. Returns (data, alerts)."""
    now = int(time.time())
    first_run = not prev.get("programs") or bool(prev.get("digest_pending"))
    prev_by_id = {p["id"]: p for p in prev.get("programs") or []}
    alerted = dict(prev.get("alerted") or {})
    cy = cfg["class_year"]
    out, alerts = [], []
    for p in programs:
        old = prev_by_id.get(p["id"]) or {}
        postings = {}
        for x in (listings.get(p["id"]) or []) + (boards.get(p["id"]) or []):
            postings[x["id"]] = {**postings.get(x["id"], {}), **x}
        first_seen = dict(old.get("first_seen") or {})
        for k in postings:
            first_seen.setdefault(k, now)
            postings[k]["first_seen"] = first_seen[k]
        pg = pages.get(p["id"])
        page = {"status": pg[0], "evidence": pg[1], "fp": pg[2]} if pg else None
        old_page = old.get("page") or {}
        if page and page["status"] == "error" and old_page:
            page = {**old_page, "error": pg[1]}          # keep last good reading
        if page and page.get("fp") and old_page.get("fp") and page["fp"] != old_page["fp"]:
            page["changed"] = now
        elif page:
            page["changed"] = old_page.get("changed")

        # Page wording alone is unreliable (menu "Apply now" buttons, last year's dates), so a page only
        # counts as open when it changes from not-open to open between scans, and stays open until it doesn't.
        if page and page["status"] in ("open", "closed", "unknown"):
            flipped = (page["status"] == "open" and old_page.get("status") in ("closed", "unknown")
                       and old_page.get("fp") and page.get("fp") != old_page.get("fp"))
            page["flip_open"] = bool(flipped or (page["status"] == "open" and old_page.get("flip_open")))

        manual = p.get("status") or "unknown"
        deadline = _deadline_ts(p)
        if postings:
            status, how = "open", "board" if any(x["via"] == "board" for x in postings.values()) else "list"
        elif page and page.get("flip_open"):
            status, how = "open", "page"
        elif manual == "open" and deadline and deadline < now:
            status, how = "closed", "deadline"
        else:
            status, how = manual, "verified"

        el = eligible(p, cy)
        row = {
            "id": p["id"], "name": p["name"], "org": p.get("org") or p["name"], "bucket": p.get("bucket"),
            "url": p.get("url"), "eligibility": p.get("eligibility"), "class_years": p["class_years"],
            "eligible": el, "status": status, "detected_by": how, "deadline": p.get("deadline"),
            "typical_open": p.get("typical_open"), "note": p.get("note"), "verified": p.get("verified"),
            "colorstack": bool(p.get("colorstack")), "cost": bool(p.get("cost")),
            "postings": sorted(postings.values(), key=lambda x: -x["first_seen"]),
            "page": page, "first_seen": {k: v for k, v in first_seen.items() if k in postings},
            "opened": old.get("opened") if old.get("status") == "open" and status == "open" else (now if status == "open" else None),
            "tracked": bool(p["boards"] or p.get("company")) and p["id"] not in failed_boards,
        }
        out.append(row)

        # Alerts: newly open (each posting once; a page or manual opening once per season).
        keys = [f"{p['id']}:{k}" for k in postings] if postings else (
            [f"{p['id']}:open:{season()}"] if status == "open" else [])
        fresh = [k for k in keys if k not in alerted]
        if fresh and not first_run:
            alerts.append({"kind": "high" if el is not False else "regular", "program": row})
        for k in fresh:
            alerted[k] = now
        # Deadline reminder
        if status == "open" and el is not False and deadline and 0 < deadline - now < cfg["remind_days"] * 86400:
            k = f"{p['id']}:remind:{p['deadline']}"
            if k not in alerted:
                alerts.append({"kind": "reminder", "program": row})
                alerted[k] = now

    cutoff = now - 500 * 86400
    data = {"updated": now, "class_year": cy, "season": season(), "programs": out,
            "alerted": {k: v for k, v in alerted.items() if v >= cutoff}}
    return data, alerts, first_run


# ---------- emails ----------

KIND = {
    "high": ("#dc2626", "Open to your class"),
    "regular": ("#d97706", "Program opened"),
    "reminder": ("#2563eb", "Deadline soon"),
    "digest": ("#4f46e5", "Open right now"),
}


def _row(a, color):
    p = a["program"]
    link = (p["postings"][0]["url"] if p["postings"] else p["url"]) or ""
    title = p["postings"][0]["title"] if p["postings"] else p["name"]
    extra = [p.get("eligibility") or "", f"Due {p['deadline']}" if p.get("deadline") else "",
             "ColorStack access" if p["colorstack"] else "", "Has a cost" if p["cost"] else ""]
    return (f"<tr><td style='padding:12px 0;border-bottom:1px solid #eee'>"
            f"<span style='color:#666;font-size:11px;text-transform:uppercase;letter-spacing:.05em'>{html.escape(p.get('bucket') or '')}</span><br>"
            f"<b style='font-size:15px'>{html.escape(p['name'])}</b><br>"
            f"<span style='font-size:13px'>{html.escape(title)}</span><br>"
            f"<span style='color:#666;font-size:12px'>{html.escape(' · '.join(x for x in extra if x))}</span></td>"
            f"<td style='padding:12px 0;border-bottom:1px solid #eee;text-align:right;vertical-align:middle'>"
            f"<a href='{html.escape(link)}' style='background:{color};color:#fff;text-decoration:none;border-radius:8px;"
            f"padding:8px 14px;font-weight:700;font-size:13px;white-space:nowrap'>Open</a></td></tr>")


def alert_email(kind, alerts, site_url, class_year):
    color, banner = KIND[kind]
    names = [a["program"]["name"] for a in alerts]
    who = ", ".join(names[:3]) + (f" +{len(names) - 3} more" if len(names) > 3 else "")
    if kind == "high":
        subject = f"🚨 Open for Class of {class_year}: {who}"
        note = "These early-career programs just opened and you're in the eligible class year. Many review on a rolling basis, so apply soon."
    elif kind == "regular":
        subject = f"🔔 Early-career program opened (other class years): {who}"
        note = f"These opened, but their stated class years don't include {class_year}. Check the eligibility line."
    elif kind == "reminder":
        subject = f"⏰ Closing soon: {who}"
        note = "Open programs you qualify for with a deadline in the next few days."
    else:
        subject = f"📋 {len(alerts)} early-career programs are open now for Class of {class_year}"
        note = "Tracking has started. These are already open; from now on you'll get an email the moment another one opens."
    body = (f"<div style='font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:640px'>"
            f"<div style='background:{color};color:#fff;border-radius:12px;padding:16px 18px;margin-bottom:6px'>"
            f"<div style='font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;opacity:.9'>{banner}</div>"
            f"<div style='font-size:20px;font-weight:800;margin-top:4px'>{html.escape(who)}</div></div>"
            f"<p style='color:#444;font-size:13px'>{note}</p>"
            f"<table style='width:100%;border-collapse:collapse'>{''.join(_row(a, color) for a in alerts)}</table>"
            f"<p style='color:#666;font-size:12px;margin-top:18px'><a href='{html.escape(site_url)}/programs.html'>"
            f"See every tracked program</a>.</p></div>")
    text = "\n".join(f"{a['program']['name']} | {a['program'].get('eligibility') or ''} | "
                     f"{(a['program']['postings'][0]['url'] if a['program']['postings'] else a['program']['url'])}"
                     for a in alerts)
    return subject, text, body


def run(raw, site_url, search, deliver, email_on):
    """Scans, builds programs.json data and sends alerts. Returns (data, ok)."""
    from . import forecast
    cfg = load_config(search)
    programs = load_programs()
    prev = load_previous(site_url)
    listings = forecast.feed_listings(raw.get("listings"))
    boards, failed = scan_boards(programs)
    pages = scan_pages(programs)
    data, alerts, first_run = build(programs, boards, scan_listings(programs, listings), pages, prev, cfg, failed)
    ok = True
    if not email_on:
        if alerts:
            print("Email not configured; program alerts not sent.")
        return data, ok
    batches = [(k, [a for a in alerts if a["kind"] == k]) for k in ("high", "regular", "reminder")]
    if first_run:   # one summary of what's already open for you
        now_open = [{"program": p} for p in data["programs"] if p["status"] == "open" and p["eligible"] is not False]
        batches = [("digest", now_open)] if now_open else []
    for kind, items in batches:
        if not items:
            continue
        try:
            deliver(*alert_email(kind, items, site_url, cfg["class_year"]))
            print(f"Sent {kind} program alert for {len(items)} program(s).")
        except Exception as e:
            print(f"::error::{kind} program alert failed: {e}")
            ok = False
            if kind == "digest":   # keep the page; send the summary again next run
                data["digest_pending"] = True
            for a in items:
                pid = a["program"]["id"]
                data["alerted"] = {k: v for k, v in data["alerted"].items()
                                   if not (k.startswith(pid + ":") and v == data["updated"])}
    return data, ok
