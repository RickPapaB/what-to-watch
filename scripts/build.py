"""What to Watch: monthly catalogue builder.

Runs in GitHub Actions. Steps:
1. (monthly) Find everything streaming in Israel on Rick's services via TMDB,
   and match the YES titles (photographed/filmed menus) to TMDB.
2. (every run) Look up IMDb rating, votes and Metascore via OMDb, within the
   daily OMDb budget; results are cached in data/omdb_cache.json.
3. Write docs/data/catalog.json (qualifying series, movies and kids titles)
   and docs/data/index.json (every available title, for the app's search).
4. (daily) Read YES's monthly new-additions article on gadgety.co.il and add
   any new titles to data/yes_additions.json; new titles trigger a rebuild.

Seen / not-interested lists are NOT stored here (this repo is public);
the app filters them out using the private database.
"""
import json, os, re, sys, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = lambda *p: os.path.join(ROOT, *p)
TODAY = dt.date.today().isoformat()
TMDB = "https://api.themoviedb.org/3"
TOKEN = os.environ.get("TMDB_TOKEN", "").strip()
OMDB_KEY = os.environ.get("OMDB_KEY", "").strip()
OMDB_BUDGET = int(os.environ.get("OMDB_DAILY_BUDGET", "20000"))
FORCE = os.environ.get("FORCE_REFRESH", "") == "true"
REGION = "IL"
# Services missing from TMDB's Israel data: use a nearby catalogue as an approximation.
PROXY_REGION = {"Disney+": "GB"}

# Services Rick subscribes to, matched against TMDB's provider names for Israel.
SERVICES = {
    "Netflix": [r"^netflix$"],
    "Disney+": [r"^disney plus$", r"^disney\+$"],
    "Apple TV+": [r"^apple tv\+?$", r"^apple tv plus$"],
    "Prime Video": [r"^amazon prime video$"],
    "HBO Max": [r"^hbo max$", r"^max$"],
    "YES": [r"^yes$", r"^yes ?(vod|tv|\+)$", r"^yes go$"],
}

# Genre rules (TMDB genre ids)
MOVIE_IN = {18, 80, 9648, 53, 36, 10752}            # drama, crime, mystery, thriller, history, war
MOVIE_OUT = {16, 99, 10751}                           # animation, documentary, family
TV_IN = {18, 80, 9648, 10768}                         # drama, crime, mystery, war & politics
TV_OUT = {16, 99, 10751, 10762, 10763, 10764, 10766, 10767}
KIDS = {10751, 16}

# Languages: Indian-language titles are left out everywhere (plus Thai and Malay, as first asked).
# YES subtitles are Hebrew only, so YES counts only for English, Hebrew, French, Italian and Spanish titles.
EXCLUDED_LANGS = {"hi", "ta", "te", "ml", "kn", "bn", "mr", "pa", "gu", "or", "as", "th", "ms"}
YES_LANGS = {"en", "he", "fr", "it", "es"}
GADGETY_TAG = "https://www.gadgety.co.il/tag/yes/"
YES_START_MONTH = "2026-11"      # menus were filmed in late November 2026
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}

log_lines = []
def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    log_lines.append(s)

def load(path, default):
    try:
        with open(D(path)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default

def save(path, obj, indent=None):
    os.makedirs(os.path.dirname(D(path)), exist_ok=True)
    with open(D(path), "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, sort_keys=True)

S = requests.Session()
S.headers.update({"Authorization": f"Bearer {TOKEN}", "accept": "application/json"})

def tmdb(path, **params):
    for attempt in range(5):
        r = S.get(TMDB + path, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(2 + attempt * 2); continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    raise RuntimeError("TMDB rate limit: " + path)

# ---------- step 1: catalogue ----------
def providers():
    found = {}
    names = set()
    for kind in ("movie", "tv"):
        for p in tmdb(f"/watch/providers/{kind}", watch_region=REGION)["results"]:
            names.add(p["provider_name"])
            for svc, pats in SERVICES.items():
                if any(re.search(pt, p["provider_name"].strip().lower()) for pt in pats):
                    found.setdefault(svc, set()).add(p["provider_id"])
    log("TMDB providers in Israel matched:", {k: sorted(v) for k, v in found.items()})
    missing = [s for s in SERVICES if s not in found and s != "YES"]
    if missing:
        log("WARNING: not found in TMDB Israel provider list:", missing)
        log("All provider names:", sorted(names))
    proxies = {}
    for svc in missing:
        reg = PROXY_REGION.get(svc)
        if not reg: continue
        for kind in ("movie", "tv"):
            for p in tmdb(f"/watch/providers/{kind}", watch_region=reg)["results"]:
                if any(re.search(pt, p["provider_name"].strip().lower()) for pt in SERVICES[svc]):
                    proxies.setdefault(svc, (reg, set()))[1].add(p["provider_id"])
    log("Approximated from other regions:", {k: (v[0], sorted(v[1])) for k, v in proxies.items()})
    return found, proxies

def discover(kind, prov_id, region=REGION):
    ids, page = set(), 1
    while True:
        res = tmdb(f"/discover/{kind}", watch_region=region, with_watch_providers=prov_id,
                   with_watch_monetization_types="flatrate", **{"vote_count.gte": 50,
                   "vote_average.gte": 6.0}, sort_by="vote_count.desc", page=page)
        ids.update(r["id"] for r in res["results"])
        if page >= min(res.get("total_pages", 1), 500):
            return ids
        page += 1

def norm(s):
    s = s.lower().replace("&", "and")
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"\b(aka)\b.*$", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

ROMAN = {2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII", 9: "IX", 10: "X"}

def clean_title(query):
    """Undo the usual misreads of the YES menus. Returns (title, year or None)."""
    q = re.sub(r"\((heb|hebrew|english|israe.*?)\)?$", "", query, flags=re.I).strip()
    q = re.sub(r"\s+\(?aka\b.*$", "", q, flags=re.I).strip()        # "X Aka Y", "X (Aka" (cut off)
    year = None
    m = re.search(r"\s*\((19|20)(\d\d)\)$", q)
    if m:
        year, q = m.group(1) + m.group(2), q[:m.start()].strip()
    q = re.sub(r"^1 (?=[A-Z])", "I ", q)                               # "1 Still Believe" -> "I Still Believe"
    q = re.sub(r"\b(lll|iil|Ill|IIl|lII)$", "III", q)                  # "Rambo lll" -> "Rambo III"
    m = re.match(r"^(.*), (The|A|An)$", q)                              # "Tasters, The" -> "The Tasters"
    if m:
        q = f"{m.group(2)} {m.group(1)}"
    return re.sub(r"\s+", " ", q).strip(), year

def variants(q):
    """Sequels: TMDB writes "Creed II", "The Godfather Part II", not "Creed 2"."""
    out = [q]
    m = re.match(r"^(.*\S) (\d+)$", q)
    if m and int(m.group(2)) in ROMAN:
        out += [f"{m.group(1)} {ROMAN[int(m.group(2))]}", f"{m.group(1)} Part {ROMAN[int(m.group(2))]}"]
    return out

def best_match(q, kind, year):
    best, nq = None, norm(q)
    params = {"query": q, "include_adult": "false"}
    if year:
        params["year" if kind == "movie" else "first_air_date_year"] = year
    res = tmdb(f"/search/{kind}", **params) or {"results": []}
    for r in res["results"][:10]:
        for t in (r.get("title") or r.get("name"), r.get("original_title") or r.get("original_name")):
            if not t:
                continue
            nt = norm(t)
            score = SequenceMatcher(None, nq, nt).ratio()
            if len(nq) >= 8 and nt.startswith(nq):     # cut-off title on screen
                score = max(score, 0.9)
            if score >= 0.85:
                cand = (score >= 0.97, r.get("vote_count", 0), r["id"])
                if not best or cand > best:
                    best = cand
    return best

SKIP = object()   # alias says: not a readable title

def match(query, kind, search_cache, aliases):
    """TMDB id for a YES title, None if not found, SKIP if the alias list says it is unreadable."""
    key = f"{kind}:{query}"
    if key in aliases and aliases[key] is None:
        return SKIP
    if not query.strip():
        return SKIP
    if search_cache.get(key) is not None:        # failures are retried on every refresh
        return search_cache[key]
    q, year = clean_title(aliases.get(key) or query)
    best = None
    for v in variants(q):
        best = best_match(v, kind, year)
        if best:
            break
    search_cache[key] = best[2] if best else None
    return search_cache[key]

def refresh_catalogue(state):
    prov, proxies = providers()
    avail = {}   # "movie:123" -> {services:set, rental:bool, yes_seasons}
    jobs = [(svc, pid, REGION) for svc, pids in prov.items() for pid in pids]
    jobs += [(svc, pid, reg) for svc, (reg, pids) in proxies.items() for pid in pids]
    for svc, pid, reg in jobs:
        for kind in ("movie", "tv"):
            ids = discover(kind, pid, reg)
            log(f"{svc} ({pid}, {reg}) {kind}: {len(ids)} titles")
            for i in ids:
                a = avail.setdefault(f"{kind}:{i}", {"services": set()})
                a["services"].add(svc)
                if reg != REGION:
                    a.setdefault("approx", []).append(svc)
    # YES lists
    sc = load("data/search_cache.json", {})
    yes_series = load("data/yes_series.json", [])
    yes_movies = load("data/yes_movies.json", [])
    for a in load("data/yes_additions.json", []):
        if a["kind"] == "tv":
            yes_series.append({"title": a["title"] + (f' ({a["year"]})' if a.get("year") else ""),
                               "seasons_listed": a.get("seasons", [])})
        else:
            yes_movies.append({"title": a["title"] + (f' ({a["year"]})' if a.get("year") else ""),
                               "rental": a.get("rental", False)})
    aliases = {k: v for k, v in load("data/yes_aliases.json", {}).items() if not k.startswith("_")}
    def m_series(s): return s, match(s["title"], "tv", sc, aliases)
    def m_movie(m): return m, match(m["title"], "movie", sc, aliases)
    with ThreadPoolExecutor(8) as ex:
        ys = list(ex.map(m_series, yes_series))
        ym = list(ex.map(m_movie, yes_movies))
    unmatched, skipped = [], [f"{k}: {t['title']}" for k, lst in (("tv", ys), ("movie", ym))
                              for t, i in lst if i is SKIP]
    ys = [(t, i) for t, i in ys if i is not SKIP]
    ym = [(t, i) for t, i in ym if i is not SKIP]
    for s, i in ys:
        if not i: unmatched.append("tv: " + s["title"]); continue
        a = avail.setdefault(f"tv:{i}", {"services": set()})
        a["services"].add("YES")
        a["yes_seasons"] = sorted(set(a.get("yes_seasons", [])) | set(s["seasons_listed"]))
    for m, i in ym:
        if not i: unmatched.append("movie: " + m["title"]); continue
        a = avail.setdefault(f"movie:{i}", {"services": set()})
        a["services"].add("YES")
        a["yes_rental"] = a.get("yes_rental", True) and m["rental"]
    save("data/search_cache.json", sc, 0)
    log(f"YES matched: {sum(1 for _, i in ys if i)}/{len(ys)} series, {sum(1 for _, i in ym if i)}/{len(ym)} movies;"
        f" {len(skipped)} unreadable skipped")
    with open(D("data/yes_unmatched.txt"), "w") as f:
        f.write("# Not found on TMDB. Add a fix to data/yes_aliases.json.\n" + "\n".join(sorted(unmatched))
                + "\n\n# Unreadable on the menus (alias set to null)\n" + "\n".join(sorted(skipped)) + "\n")
    # details
    det = load("data/tmdb_details.json", {})
    def get(key):
        d = det.get(key)
        if d and d.get("fetched", "") > (dt.date.today() - dt.timedelta(days=60)).isoformat():
            return key, d
        kind, i = key.split(":")
        r = tmdb(f"/{kind}/{i}", append_to_response="external_ids")
        if not r:
            return key, None
        d = {
            "kind": kind, "tmdb_id": int(i),
            "title": r.get("title") or r.get("name"),
            "original_title": r.get("original_title") or r.get("original_name"),
            "year": (r.get("release_date") or r.get("first_air_date") or "")[:4],
            "genres": [g["id"] for g in r.get("genres", [])],
            "genre_names": [g["name"] for g in r.get("genres", [])],
            "overview": r.get("overview", ""),
            "runtime": r.get("runtime"),
            "seasons": r.get("number_of_seasons"),
            "last_air_date": r.get("last_air_date"),
            "status": r.get("status"),
            "language": r.get("original_language"),
            "countries": r.get("origin_country") or [c["iso_3166_1"] for c in r.get("production_countries", [])],
            "imdb_id": (r.get("external_ids") or {}).get("imdb_id") or r.get("imdb_id"),
            "tmdb_votes": r.get("vote_count", 0), "tmdb_rating": r.get("vote_average", 0),
            "poster": r.get("poster_path"),
            "fetched": TODAY,
        }
        return key, d
    with ThreadPoolExecutor(8) as ex:
        for key, d in ex.map(get, list(avail)):
            if d: det[key] = d
    save("data/tmdb_details.json", det)
    avail_out = {k: {**v, "services": sorted(v["services"])} for k, v in avail.items() if k in det}
    save("data/availability.json", avail_out)
    state["catalogue_refreshed"] = TODAY
    log(f"Catalogue: {len(avail_out)} titles available")

# ---------- YES monthly additions (gadgety.co.il) ----------
def parse_yes_article(html):
    """Titles from one monthly article. Each entry is a bold run like
    "מאסר / Time, עונה 3 –" (series) or "שם / Title (2025) –" (movie),
    grouped under H2 headings for series, movies and paid VOD (Movie Store)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    body = soup.find("article") or soup
    out, section = [], None
    for el in body.find_all(["h2", "h3", "p", "li"]):
        if el.name in ("h2", "h3"):
            t = el.get_text(" ", strip=True)
            if "סדרות" in t: section = ("tv", False)
            elif "בתשלום" in t or "Movie Store" in t or "מוביסטור" in t: section = ("movie", True)
            elif "סרט" in t: section = ("movie", False)
            elif el.name == "h2": section = None
            continue
        if not section: continue
        b = el.find(["strong", "b"])
        if not b: continue
        raw = b.get_text(" ", strip=True)
        if "/" not in raw: continue
        eng = raw.split("/", 1)[1]
        year = re.search(r"\((19|20)\d\d\)", eng)
        eng = re.split(r"\s[–—-]\s|[–—]|,|\((?:19|20)\d\d\)", eng)[0].strip(" -–—,:")
        if not re.search(r"[A-Za-z0-9]", eng): continue
        seasons = []
        m = re.search(r"עונ(?:ה|ות)\s*(\d+)(?:\s*[-–]\s*(\d+))?", raw + " " + el.get_text(" ", strip=True)[:120])
        if m:
            a, z = int(m.group(1)), int(m.group(2) or m.group(1))
            seasons = list(range(a, z + 1))[:40]
        kind, rental = section
        out.append({"kind": kind, "title": eng, "year": year.group(0)[1:-1] if year and kind == "movie" else None,
                    "seasons": seasons, "rental": rental})
    return out

def yes_additions(state):
    """Read any new monthly YES articles. Returns True if new titles were added."""
    done = set(state.get("yes_months_done", []))
    try:
        hdr = {"User-Agent": "Mozilla/5.0 (what-to-watch personal list)"}
        # Prefer the site's news feed (meant for automated readers); fall back to the page.
        tag = None
        for url in (GADGETY_TAG + "feed/", GADGETY_TAG):
            r = requests.get(url, headers=hdr, timeout=30)
            if r.ok:
                tag = r; break
            log(f"YES additions: {url} answered {r.status_code}")
        if tag is None:
            log("YES additions: gadgety.co.il is not available to the job; add new months to data/yes_additions.json by hand")
            return False
        feed_html = {}
        if "<rss" in tag.text[:1000]:
            from bs4 import BeautifulSoup
            for item in BeautifulSoup(tag.text, "xml").find_all("item"):
                link = item.find("link")
                enc = item.find("encoded")
                if link and enc:
                    feed_html[link.get_text(strip=True).rstrip("/") + "/"] = enc.get_text()
        urls = dict()
        for m in re.finditer(r"https://www\.gadgety\.co\.il/\d+/yes-([a-z]{3})-(\d{4})/?", tag.text):
            mon, yr = m.group(1), m.group(2)
            if mon in MONTHS:
                urls.setdefault(f"{yr}-{MONTHS[mon]:02d}", m.group(0))
        adds = load("data/yes_additions.json", [])
        new = 0
        for month in sorted(urls):
            if month < YES_START_MONTH or month in done: continue
            url = urls[month].rstrip("/") + "/"
            if url in feed_html:
                html = "<article>" + feed_html[url] + "</article>"
            else:
                r = requests.get(url, headers=hdr, timeout=30)
                if not r.ok:
                    log(f"YES {month}: {url} answered {r.status_code}; add this month to data/yes_additions.json by hand")
                    continue
                html = r.text
            items = parse_yes_article(html)
            if not items:
                log(f"YES {month}: no titles found in {urls[month]} (page layout changed?)")
                continue
            for it in items: it["month"] = month
            adds += items; new += len(items)
            done.add(month)
            log(f"YES {month}: {len(items)} titles added from {urls[month]}")
        if new:
            save("data/yes_additions.json", adds, 1)
        state["yes_months_done"] = sorted(done)
        if not urls:
            log("YES additions: no monthly articles found on", GADGETY_TAG)
        return new > 0
    except Exception as e:
        log("YES additions: could not read gadgety.co.il:", repr(e))
        return False

def apply_language_rules(d, a):
    """Services that count for this title after the language rules (empty = leave it out)."""
    lang = d.get("language")
    if lang in EXCLUDED_LANGS:
        return []
    svcs = list(a["services"])
    if lang not in YES_LANGS and "YES" in svcs:
        svcs.remove("YES")
    return svcs

# ---------- classification ----------
def category(d):
    g = set(d["genres"])
    if d["kind"] == "movie":
        if g & KIDS and 27 not in g:
            return "kids"
        if g & MOVIE_OUT: return None
        if 10749 in g and (35 in g or (d["genres"] and d["genres"][0] == 10749)): return None
        return "movies" if g & MOVIE_IN else None
    if g & TV_OUT: return None
    return "series" if g & TV_IN else None

# ---------- step 2: ratings ----------
def omdb_fill(cands, cache):
    stale = (dt.date.today() - dt.timedelta(days=60)).isoformat()
    todo = [d for d in cands if d.get("imdb_id") and
            (d["imdb_id"] not in cache or cache[d["imdb_id"]].get("fetched", "") < stale)]
    # titles that can make the lists first, then the rest (search index only)
    todo.sort(key=lambda d: (d["imdb_id"] in cache, not (d.get("category") and d.get("services")),
                             -d["tmdb_rating"] * min(d["tmdb_votes"], 2000)))
    log(f"OMDb: {len(todo)} lookups needed, budget {OMDB_BUDGET}")
    used = 0
    for d in todo:
        if used >= OMDB_BUDGET: break
        r = requests.get("https://www.omdbapi.com/", params={"i": d["imdb_id"], "apikey": OMDB_KEY}, timeout=30)
        used += 1
        try:
            j = r.json()
        except ValueError:
            log("OMDb bad response", r.status_code); break
        if j.get("Response") == "False":
            if "limit" in j.get("Error", "").lower() or "key" in j.get("Error", "").lower():
                log("OMDb stopped:", j.get("Error")); break
            cache[d["imdb_id"]] = {"fetched": TODAY, "missing": True}; continue
        num = lambda v: float(v.replace(",", "")) if v and v != "N/A" else None
        cache[d["imdb_id"]] = {"fetched": TODAY, "imdb": num(j.get("imdbRating")),
                               "votes": int(num(j.get("imdbVotes")) or 0), "meta": num(j.get("Metascore")),
                               "rated": j.get("Rated"), "plot": j.get("Plot")}
    remaining = len(todo) - used
    log(f"OMDb used {used}; still to look up: {max(remaining, 0)}")
    return max(remaining, 0)

def main():
    if not TOKEN or not OMDB_KEY:
        sys.exit("Missing TMDB_TOKEN or OMDB_KEY secret")
    state = load("data/state.json", {})
    last = state.get("catalogue_refreshed", "")
    new_yes = yes_additions(state)
    # Full rebuild on the 5th of each month (or the first run after it), when YES titles change,
    # or if the catalogue is more than 40 days old for any reason.
    today = dt.date.today()
    fifth = today.replace(day=5)
    due = today >= fifth and last < fifth.isoformat()
    stale = last <= (today - dt.timedelta(days=40)).isoformat()
    if FORCE or new_yes or not last or due or stale:
        refresh_catalogue(state)
    det = load("data/tmdb_details.json", {})
    avail = load("data/availability.json", {})
    cands, everything = [], []
    for k, a in avail.items():
        d = det.get(k)
        if not d: continue
        svcs = apply_language_rules(d, a)
        c = category(d)
        row = {**d, **a, "services": svcs, "all_services": a["services"], "category": c}
        everything.append(row)
        if not svcs or not c: continue
        if d["tmdb_votes"] < 50 or d["tmdb_rating"] < (5.5 if c == "kids" else 6.0): continue
        cands.append(row)
    cache = load("data/omdb_cache.json", {})
    cand_ids = {d["imdb_id"] for d in cands}
    remaining = omdb_fill(cands + [d for d in everything if d["imdb_id"] not in cand_ids], cache)
    save("data/omdb_cache.json", cache)
    out = {"series": [], "movies": [], "kids": []}
    for d in cands:
        o = cache.get(d.get("imdb_id") or "", {})
        imdb, meta, votes = o.get("imdb"), o.get("meta"), o.get("votes", 0)
        c = d["category"]
        if c == "kids":
            ok = imdb is not None and imdb >= 6.0 and votes >= 1000
        else:
            ok = votes >= 5000 and ((imdb or 0) > 7.0 or (meta or 0) > 70)
        if not ok: continue
        plot = o.get("plot") if o.get("plot") not in (None, "N/A") else d["overview"]
        out[c].append({
            "id": f'{d["kind"]}:{d["tmdb_id"]}', "imdb_id": d["imdb_id"],
            "title": d["title"], "year": d["year"], "services": d["services"],
            "rental": bool(d.get("yes_rental")) and d["services"] == ["YES"],
            "approx_services": sorted(set(d.get("approx", []))),
            "imdb": imdb, "votes": votes, "meta": meta, "rated": o.get("rated"),
            "genres": d["genre_names"], "plot": plot,
            "runtime": d.get("runtime"), "seasons": d.get("seasons"),
            "yes_seasons": d.get("yes_seasons"), "last_air_date": d.get("last_air_date"),
            "language": d.get("language"), "countries": d.get("countries"),
            "poster": d.get("poster"),
        })
    for c in out:
        out[c].sort(key=lambda x: (-(x["imdb"] or 0), -(x["meta"] or 0), -x["votes"]))
    # search index: every available title, with the reason it is not in the lists
    listed = {x["id"] for c in out.values() for x in c}
    index = []
    for d in everything:
        o = cache.get(d.get("imdb_id") or "", {})
        iid = f'{d["kind"]}:{d["tmdb_id"]}'
        if iid in listed:
            why = None
        elif d.get("language") in EXCLUDED_LANGS:
            why = "language"
        elif not d["services"]:
            why = "yes_language"
        elif not d["category"]:
            why = "genre"
        elif not o or o.get("missing"):
            why = "no_rating"
        elif (o.get("votes") or 0) < (1000 if d["category"] == "kids" else 5000):
            why = "votes"
        else:
            why = "rating"
        index.append({
            "id": iid, "imdb_id": d["imdb_id"], "title": d["title"], "year": d["year"],
            "cat": d["category"] or ("series" if d["kind"] == "tv" else "movies"),
            "services": d["all_services"], "rental": bool(d.get("yes_rental")) and d["all_services"] == ["YES"],
            "approx_services": sorted(set(d.get("approx", []))),
            "imdb": o.get("imdb"), "votes": o.get("votes", 0), "meta": o.get("meta"),
            "genres": d["genre_names"][:3], "seasons": d.get("seasons"), "runtime": d.get("runtime"),
            "yes_seasons": d.get("yes_seasons"), "language": d.get("language"),
            "poster": d.get("poster"), "why": why,
        })
    index.sort(key=lambda x: (-(x["votes"] or 0)))
    save("docs/data/index.json", {"updated": TODAY, "titles": index})
    meta = {"updated": TODAY, "catalogue_refreshed": state.get("catalogue_refreshed"),
            "ratings_pending": remaining, "counts": {c: len(v) for c, v in out.items()}}
    save("docs/data/catalog.json", {"meta": meta, **out})
    state["last_run"] = TODAY
    save("data/state.json", state, 1)
    log("Output:", meta)
    with open(D("data/run_log.txt"), "w") as f:
        f.write(f"Run {dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}\n" + "\n".join(log_lines) + "\n")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("ERROR:", repr(e))
        with open(D("data/run_log.txt"), "w") as f:
            f.write("\n".join(log_lines) + "\n")
        raise
