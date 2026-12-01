#!/usr/bin/env python3
"""Check of the place pages (docs/places/, written by build_place_pages.py) against the data API they are built from.

It does not import the generator: every expected figure is formatted here, separately, from docs/api/all_*.json and national.json,
and then looked up in the page. So a slip in the generator's wording or number formatting fails this check instead of reaching a
reader or a search engine. It also follows every link between the pages and into the rest of the site, and checks the sitemap.

    python3 tests/place_pages_check.py        exit code 1 if anything fails; prints the first examples of each failure
"""
import html, json, re, sys
from collections import defaultdict
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
API, OUT = DOCS / "api", DOCS / "places"
SITE = "https://cancertrialaccess.org/"
fails = defaultdict(list)


def bad(kind, detail):
    fails[kind].append(detail)


def commas(x):
    return "{:,}".format(int(round(x)))


def share(x):
    s = "%.1f" % x
    return (s[:-2] if s.endswith(".0") else s) + "%"


def fig(text, key):
    m = re.search(r'data-fig="%s"><dt>([^<]*)</dt><dd>(.*?)</dd>' % key, text, re.S)
    return (m.group(1), m.group(2)) if m else (None, "")


def block(text, key):
    m = re.search(r'<(\w+)[^>]*data-fig="%s"[^>]*>(.*?)</\1>' % key, text, re.S)
    return m.group(2) if m else None


def visible(text):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def main():
    load = lambda f: json.loads((API / f).read_text(encoding="utf-8"))
    nat = load("national.json"); idx = load("index.json")
    recs = {"US": nat}
    for f in ("all_states.json", "all_districts.json", "all_counties.json"):
        for r in load(f): recs[r["id"]] = r
    man = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
    pages = man["pages"]

    # ---- one page for every place, and no page for anything else
    want = 1 + sum(idx["counts"].values())
    if len(pages) != want: bad("page count", f"{len(pages)} pages in the manifest, {want} places in the API")
    if {p["id"] for p in pages} != set(recs): bad("page ids", f"manifest and API differ by {len({p['id'] for p in pages} ^ set(recs))} ids")
    on_disk = {str(p.relative_to(DOCS)).replace("\\", "/") for p in OUT.rglob("*.html")}
    if on_disk != {p["path"] for p in pages}: bad("files", f"{len(on_disk ^ {p['path'] for p in pages})} files on disk and in the manifest do not match")
    if man["data_as_of"] != nat["data_as_of"]: bad("data date", f"manifest {man['data_as_of']}, API {nat['data_as_of']}")

    sitemap = (DOCS / "sitemap.xml").read_text(encoding="utf-8") if (DOCS / "sitemap.xml").exists() else ""
    link_cache = {}
    checked = 0
    for p in pages:
        f = DOCS / p["path"]
        if not f.exists(): bad("missing file", p["path"]); continue
        text = f.read_text(encoding="utf-8"); r = recs[p["id"]]; vis = visible(text); checked += 1
        url = SITE + p["path"].replace("index.html", "")
        if f'<link rel="canonical" href="{url}">' not in text: bad("canonical", p["path"])
        if f"<loc>{url}</loc>" not in sitemap: bad("not in sitemap", p["path"])
        h1 = re.search(r"<h1>(.*?)</h1>", text, re.S)
        if not h1 or (p["level"] != "national" and html.unescape(p["name"]) not in html.unescape(h1.group(1))): bad("h1 lacks the place name", p["path"])
        m = re.search(r"\b(None|nan|NaN|undefined|null)\b|\[object|[{}]", vis)
        if m: bad("stray text", f"{p['path']}: {m.group(0)!r}")
        if r["data_as_of"] != nat["data_as_of"]: bad("record date", p["path"])

        # the four access figures every page leads with
        for key, exp, people in (("zero", share(r["pct_zero_trials_within_60rdmi"]), r["people_zero_trials_within_60rdmi"]),
                                 ("lt20", share(r["pct_lt20_trials_within_60rdmi"]), r["people_lt20_trials_within_60rdmi"]),
                                 ("mean", commas(r["wmean_trials_within_60rdmi"]), None), ("pop", commas(r["pop55"]), None)):
            got, dd = fig(text, key)
            if got != exp: bad(f"figure {key}", f"{p['path']}: page {got!r}, API {exp!r}")
            if people is not None and f"({commas(people)} " not in dd: bad(f"people {key}", f"{p['path']}: {commas(people)} not in {dd[:80]!r}")

        # who lives here, and access by group (the API's demographics field)
        dm = r.get("demographics")
        if dm:
            who = re.search(r'<section data-block="who">(.*?)</section>', text, re.S)
            if not who: bad("who lives here missing", p["path"])
            else:
                w = who.group(1); shown = dict(re.findall(r'<tr data-group="(\w+)"><th scope="row">[^<]*</th><td>([\d,]+)</td><td>[\d.]+%</td>', w))
                for k, v in dm["residents_55_plus_by_group"].items():
                    if k == "multi": continue
                    if v.get("too_few"):
                        if k in shown: bad("who: a too-few group is shown", f"{p['path']} {k}")
                    elif shown.get(k) != commas(v["people"]): bad("who: people", f"{p['path']} {k}: page {shown.get(k)!r}, API {commas(v['people'])!r}")
                if "multi" in shown: bad("who: two or more races shown", p["path"])
                inc = dm.get("median_household_income")
                if inc is not None and f"<dt>${commas(inc)}</dt>" not in w: bad("who: median income", f"{p['path']}: ${commas(inc)}")
                ab = dm.get("access_by_group"); tb = re.search(r'data-fig="access-by-group">(.*?)</table>', w, re.S)
                if bool(ab) != bool(tb): bad("access by group present/absent", p["path"])
                if ab and tb:
                    rows = {k: (a, b, c) for k, a, b, c in re.findall(r'<tr data-group="(\w+)"><th scope="row">[^<]*</th><td>([\d.]+%)</td><td>([\d,]+)</td><td>([\d.]+%)</td>', tb.group(1))}
                    for k in ("all", "hispanic", "white_nh", "black", "asian", "aian", "nhpi", "income_q1", "income_q5"):
                        v = ab[k]
                        if v.get("too_few"):
                            if k in rows: bad("access: a too-few group is shown", f"{p['path']} {k}")
                        elif rows.get(k) != (share(v["pct_zero_trials_within_60rdmi"]), commas(v["median_trials_within_60rdmi"]), share(v["pct_gt60rdmi_nci"])): bad("access by group figures", f"{p['path']} {k}: {rows.get(k)}")
                if "not who enrolls" not in w: bad("who: the 'not who enrolls' sentence", p["path"])

        if p["level"] == "county":
            n = r["trials_listed_here"]; lede = html.unescape(re.search(r'<p class="lede">(.*?)</p>', text, re.S).group(1))
            if (n == 0 and not lede.startswith("No recruiting")) or (n > 0 and not lede.startswith(commas(n) + " recruiting")): bad("county trials", f"{p['path']}: {lede[:60]!r} for {n}")
            if n > 0 and f"at {commas(r['facilities'])} trial site" not in lede: bad("county sites", p["path"])
            nci = block(text, "nci")
            if r["road_mi_nci_from_center"] is not None and r["no_road_route_reason"] is None:
                if not nci or f"<b>{commas(r['road_mi_nci_from_center'])} road-miles</b>" not in nci or html.escape(r["nearest_nci"]) not in nci: bad("county NCI distance", p["path"])
            elif nci: bad("county NCI distance shown without a road route", p["path"])
            for key, rec, field in (("inc", r["incidence"], "all"), ("mort", r["mortality"], "all")):
                b = block(text, key) or ""
                if rec["status"] == "ok" and rec[field] is not None:
                    if f"<b>{rec[field]:.1f}</b>" not in b: bad(f"county {key}", f"{p['path']}: {rec[field]}")
                elif html.escape(rec["status_text"]) not in b: bad(f"county {key} status", p["path"])
            if f"<b>{commas(r['oncologists']['count'])}</b>" not in (block(text, "onc") or ""): bad("county oncologists", p["path"])
            for d in r["districts"]:
                if html.escape(recs[d]["name"]) not in text: bad("county district link", f"{p['path']}: {d}")
        elif p["level"] == "district":
            mem = block(text, "member") or ""; m_ = r["member"]
            if m_.get("name"):
                if html.escape(m_["name"]) not in mem: bad("district member", p["path"])
                yes = m_["ctma_hr3521"] in ("sponsor", "original", "cosponsor")
                if ("has not cosponsored" in mem) == yes: bad("district cosponsorship", f"{p['path']}: {m_['ctma_hr3521']}")
            elif "vacant" not in mem: bad("district vacancy", p["path"])
            if len(re.findall(r"<li><a href=", re.search(r"<h2>Counties in the district</h2>(.*?)</section>", text, re.S).group(1))) != len(r["counties"]): bad("district county list", p["path"])
            t = r["trials_within_60rdmi_by_cancer_type"]
            if len(re.findall(r"<tr><th scope=\"row\">", re.search(r'<table class="types">(.*?)</table>', text, re.S).group(1))) != len(t): bad("district cancer types", p["path"])
        elif p["level"] == "state":
            for s in r["senators"]:
                sen = block(text, "senators") or ""
                if html.escape(s["name"]) not in sen: bad("state senator", f"{p['path']}: {s['name']}")
            nc = sum(1 for x in recs.values() if x.get("level") == "county" and x["state"] == r["id"])
            nd = sum(1 for x in recs.values() if x.get("level") == "district" and x["state"] == r["id"])
            for name, n in (("counties", nc), ("districts", nd)):
                tb = re.search(r'data-list="%s">(.*?)</table>' % name, text, re.S)
                rows = len(re.findall(r"<tr><th scope=\"row\"><a ", tb.group(1))) if tb else 0
                if rows != n: bad(f"state {name} list", f"{p['path']}: {rows} rows, {n} in the API")
            if f"{commas(r['trials_listed_here'])} recruiting" not in vis: bad("state trials", p["path"])

        # every link from the page to the site resolves to a file
        for href in set(re.findall(r'href="([^"]+)"', text)):
            if re.match(r"https?:|mailto:|#", href): continue
            target = (f.parent / href.split("?")[0].split("#")[0]).resolve()
            if target not in link_cache: link_cache[target] = (target / "index.html").exists() if target.is_dir() else target.exists()
            if not link_cache[target]: bad("broken link", f"{p['path']} -> {href}")

    for kind, items in sorted(fails.items()):
        print(f"FAIL {kind}: {len(items)}" + "".join(f"\n     {x}" for x in items[:5]))
    print(f"place pages check: {checked:,} pages read, {len(link_cache):,} link targets followed, " + ("all pass" if not fails else f"{sum(len(v) for v in fails.values()):,} failures in {len(fails)} kinds"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
