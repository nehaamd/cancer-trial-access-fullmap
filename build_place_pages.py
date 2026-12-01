#!/usr/bin/env python3
"""Place pages: one plain page per state, congressional district and county, written from the data API (docs/api/).

The map draws its figures with JavaScript, which search engines read poorly, so a person searching "cancer clinical trials Hidalgo
County" could not land on that county's figures. These pages state the same figures in ordinary sentences and tables, with no script
needed to read them, and link into the map, the trial list, the ZIP finder and the printable brief.

    docs/places/index.html                      the nation and the list of states
    docs/places/texas/index.html                one per state and DC
    docs/places/texas/district-15.html          one per congressional district (district-at-large.html where there is one seat)
    docs/places/texas/hidalgo-county.html       one per county
    docs/places/manifest.json                   every page written (path, id, level, name): read by make_sitemap.py and the checks

Every figure comes from docs/api/all_states.json, all_districts.json, all_counties.json and national.json, so the pages cannot disagree
with the data API; tests/place_pages_check.py re-reads each page against those files with its own formatting. The header and footer
are taken from docs/about.html at build time, so a change to the site's menu reaches these pages at the next build. The whole
docs/places/ folder is rewritten on each run (a renamed or dropped place leaves no stale page).

Runs after build_api.py in run_refresh.sh and in the cosponsor workflow (the district and state pages carry cosponsorship).
Usage: python3 build_place_pages.py
"""
import datetime, html, json, re, shutil, sys, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
API = DOCS / "api"
OUT = DOCS / "places"
SITE = "https://cancertrialaccess.org/"   # keep in step with build_api.py and make_sitemap.py
SITE_NAME = "Cancer Clinical Trial Access Map"

try:
    from classify_cancer_type import LABEL as TYPE_LABEL
except Exception:   # the labels are a convenience: without them a key is shown in plain words
    TYPE_LABEL = {}

esc = lambda s: html.escape(str(s), quote=True)


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def num(x):
    return f"{int(round(x)):,}"


def pct(x):
    return (f"{x:.1f}".rstrip("0").rstrip(".")) + "%"


def rate(x):
    return f"{x:.1f}"


def nice_date(iso):
    d = datetime.date.fromisoformat(iso[:10])
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def plural(n, one, many=None):
    return one if n == 1 else (many or one + "s")


def type_label(k):
    return TYPE_LABEL.get(k) or k.replace("_", " ").capitalize()


# ---------------------------------------------------------------- the shared frame (header and footer come from about.html)
def site_frame():
    src = (DOCS / "about.html").read_text(encoding="utf-8")
    head = re.search(r"<header class=\"site\">.*?</header>", src, re.S)
    foot = re.search(r"<footer class=\"site\">.*?</footer>", src, re.S)
    if not head or not foot: sys.exit("build_place_pages: docs/about.html has no <header class=\"site\"> or <footer class=\"site\">")
    clean = lambda h: re.sub(r"\s+aria-current=\"page\"", "", h).replace('class="hdr-group on"', 'class="hdr-group"')
    return clean(head.group(0)), clean(foot.group(0))


def rebase(fragment, prefix):
    """Point the site's own relative links at the site root from a page `prefix` levels down."""
    return re.sub(r'(href|src)="(?!https?:|mailto:|#|/|\.\./)([^"]*)"', lambda m: f'{m.group(1)}="{prefix}{m.group(2)}"', fragment)


def page(*, path, prefix, title, description, h1, kicker, crumbs, body, level, place_id, header, footer, data_date):
    canonical = SITE + path.replace("index.html", "")
    crumb_ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": name, **({"item": SITE + url} if url is not None else {})} for i, (name, url, _) in enumerate(crumbs)]}
    crumb_html = " <span aria-hidden=\"true\">›</span> ".join(
        (f'<a href="{esc(href)}">{esc(name)}</a>' if href is not None else f'<span aria-current="page">{esc(name)}</span>') for name, _, href in crumbs)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="preload" as="font" type="font/woff2" crossorigin href="{prefix}assets/fonts/source-sans-3-latin-400-normal.woff2">
<link rel="preload" as="font" type="font/woff2" crossorigin href="{prefix}assets/fonts/source-sans-3-latin-600-normal.woff2">
<link rel="stylesheet" href="{prefix}site.css">
<link rel="stylesheet" href="{prefix}places.css">
<link rel="icon" href="{prefix}assets/favicon.svg" type="image/svg+xml">
<link rel="icon" href="{prefix}assets/favicon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="{prefix}assets/apple-touch-icon.png">
<meta name="theme-color" content="#0B3C5D">
<link rel="canonical" href="{esc(canonical)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{SITE_NAME}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:image" content="{SITE}assets/og-image.png">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">{json.dumps(crumb_ld, ensure_ascii=False)}</script>
</head>
<body data-page="{esc(level)}" data-place="{esc(place_id)}">
{rebase(header, prefix)}
<main class="place">
  <nav class="crumbs" aria-label="Breadcrumb">{crumb_html}</nav>
  <p class="kicker">{esc(kicker)} · data as of {esc(nice_date(data_date))}</p>
  <h1>{esc(h1)}</h1>
{body}
  <section class="about-figures">
    <h2>About these figures</h2>
    <p>Trials are recruiting, interventional cancer <em>treatment</em> trials listed on ClinicalTrials.gov with a United States site and open to at least some adults aged 55 or older, as of {esc(nice_date(data_date))}. “Within 60 road-miles” is measured on the road network from where residents aged 55 and older live to recruiting trial sites; trial sites are placed at the center of their ZIP code or city, so distances are approximate. A listed trial is not a trial a given person qualifies for: eligibility is decided by each study team. Definitions and limits are on the <a href="{prefix}methods.html">Methods &amp; data</a> page, and the same figures are in the <a href="{prefix}api.html">data API</a>.</p>
    <p class="cite">Agrawal N. {SITE_NAME} (beta). {esc(canonical)}</p>
  </section>
</main>
{rebase(footer, prefix)}
<script src="{prefix}site.js"></script>
</body>
</html>
"""


# ---------------------------------------------------------------- pieces shared by the three kinds of page
def access_rows(r):
    """The four access figures every level has."""
    return [
        ("zero", pct(r["pct_zero_trials_within_60rdmi"]), f"of residents aged 55 and older have <b>no recruiting trial within 60 road-miles</b> of home ({num(r['people_zero_trials_within_60rdmi'])} {plural(r['people_zero_trials_within_60rdmi'], 'person', 'people')})"),
        ("lt20", pct(r["pct_lt20_trials_within_60rdmi"]), f"have <b>fewer than 20 trials</b> within 60 road-miles ({num(r['people_lt20_trials_within_60rdmi'])} {plural(r['people_lt20_trials_within_60rdmi'], 'person', 'people')})"),
        ("mean", num(r["wmean_trials_within_60rdmi"]), "recruiting trials within 60 road-miles of home, <b>on average</b> across residents"),
        ("pop", num(r["pop55"]), "residents aged 55 and older"),
    ]


def figures(rows):
    return '  <dl class="figs">\n' + "".join(f'    <div data-fig="{k}"><dt>{v}</dt><dd>{d}</dd></div>\n' for k, v, d in rows) + "  </dl>\n"


def compare_table(cols):
    """cols: [(heading, record)], the place first. One row per access measure."""
    rows = [("No recruiting trial within 60 road-miles", lambda r: pct(r["pct_zero_trials_within_60rdmi"])),
            ("Fewer than 20 trials within 60 road-miles", lambda r: pct(r["pct_lt20_trials_within_60rdmi"])),
            ("Fewer than 100 trials within 60 road-miles", lambda r: pct(r["pct_lt100_trials_within_60rdmi"])),
            ("More than 60 road-miles from an NCI-designated cancer center", lambda r: pct(r["pct_gt60rdmi_nci"])),
            ("Average trials within 60 road-miles", lambda r: num(r["wmean_trials_within_60rdmi"]))]
    head = "".join(f"<th scope=\"col\">{esc(h)}</th>" for h, _ in cols)
    body = "".join(f"<tr><th scope=\"row\">{esc(lab)}</th>" + "".join(f"<td>{f(r)}</td>" for _, r in cols) + "</tr>\n      " for lab, f in rows)
    return f"""  <div class="tbl"><table class="cmp">
      <caption>Share of residents aged 55 and older, and the average number of trials within reach</caption>
      <thead><tr><th scope="col">Measure</th>{head}</tr></thead>
      <tbody>{body}</tbody>
    </table></div>
"""


def type_table(r):
    t = r.get("trials_within_60rdmi_by_cancer_type") or {}
    if not t: return ""
    rows = sorted(t.items(), key=lambda kv: (-kv[1], type_label(kv[0])))
    body = "".join(f"<tr><th scope=\"row\">{esc(type_label(k))}</th><td>{num(v)}</td></tr>\n      " for k, v in rows)
    return f"""  <section>
    <h2>Trials within reach, by cancer type</h2>
    <p>The average number of recruiting trials within 60 road-miles of residents aged 55 and older, for each cancer type. A trial open to several cancer types is counted under each.</p>
    <div class="tbl"><table class="types">
      <thead><tr><th scope="col">Cancer type</th><th scope="col">Average trials within 60 road-miles</th></tr></thead>
      <tbody>{body}</tbody>
    </table></div>
  </section>
"""


def context_list(c):
    rows = [("Households with no vehicle", c["no_vehicle"]), ("People without health insurance", c["uninsured"]),
            ("People aged 55 to 64 without health insurance", c["uninsured_55_64"]), ("People below the poverty line", c["poverty"]),
            ("Households with broadband internet", c["broadband"])]
    return '    <ul class="ctx">' + "".join(f"<li><b>{pct(v)}</b> {esc(lab.lower())}</li>" for lab, v in rows if v is not None) + "</ul>\n"


def position_text(code, bill, url):
    link = f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(bill)}</a>'
    return {"sponsor": f"is the sponsor of the Clinical Trial Modernization Act ({link})", "original": f"is an original cosponsor of the Clinical Trial Modernization Act ({link})",
            "cosponsor": f"is a cosponsor of the Clinical Trial Modernization Act ({link})"}.get(code, f"has not cosponsored the Clinical Trial Modernization Act ({link})")


# Who lives here, and access by group (the API's `demographics` field, from build_demographics.py). "Two or more races" is in the API
# but not shown: since the 2020 change in how race answers are coded it overlaps heavily with Hispanic or Latino and reads as an error.
GROUP_LABEL = [("hispanic", "Hispanic or Latino"), ("white_nh", "White, not Hispanic or Latino"), ("black", "Black or African American"), ("asian", "Asian"),
               ("aian", "American Indian and Alaska Native"), ("nhpi", "Native Hawaiian and Other Pacific Islander")]
ACCESS_ROWS = [("all", "All residents 55 and older")] + GROUP_LABEL + [("income_q1", "Lowest-income fifth of neighborhoods"), ("income_q5", "Highest-income fifth of neighborhoods")]


def money(x):
    return "$" + num(x)


def who_lives(r, compare):
    """compare: [(label, record)] for the income comparison, the place first."""
    d = r.get("demographics")
    if not d: return ""
    g = d["residents_55_plus_by_group"]
    shown = [(k, lab) for k, lab in GROUP_LABEL if not g[k].get("too_few")]; few = [lab for k, lab in GROUP_LABEL if g[k].get("too_few")]
    shown.sort(key=lambda kl: -g[kl[0]]["people"])
    rows = "".join(f'<tr data-group="{k}"><th scope="row">{esc(lab)}</th><td>{num(g[k]["people"])}</td><td>{pct(g[k]["pct"])}</td><td class="bar"><span style="width:{max(1, round(g[k]["pct"]))}%"></span></td></tr>\n      ' for k, lab in shown)
    s = '  <section data-block="who">\n    <h2>Who lives here</h2>\n'
    if shown:
        s += f"""    <div class="tbl"><table class="who">
      <caption>Residents aged 55 and older, by race and ethnicity</caption>
      <thead><tr><th scope="col">Group</th><th scope="col">People</th><th scope="col">Share</th><th scope="col"><span class="sr">Share as a bar</span></th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
"""
    if few: s += f'    <p class="fine" data-fig="too-few">Too few residents to estimate reliably: {esc(", ".join(few))}.</p>\n'
    s += '    <p class="fine">Hispanic or Latino residents can be of any race, and the race groups include them, so the groups overlap and do not add to 100%.</p>\n'
    inc = [(lab, x["demographics"]["median_household_income"]) for lab, x in compare if x.get("demographics") and x["demographics"].get("median_household_income") is not None]
    if inc and inc[0][0] == compare[0][0]:
        s += '    <dl class="figs three" data-fig="income">\n' + "".join(f"      <div><dt>{money(v)}</dt><dd>median household income, {esc(lab)}</dd></div>\n" for lab, v in inc) + "    </dl>\n"
    elif d.get("median_household_income") is None:
        s += '    <p class="fine" data-fig="income">The Census Bureau publishes no median household income for this county (Connecticut’s former counties).</p>\n'
    a = d.get("access_by_group")
    if a:
        body = ""
        for k, lab in ACCESS_ROWS:
            v = a.get(k)
            if not v or v.get("too_few"): continue
            body += f'<tr data-group="{k}"><th scope="row">{esc(lab)}</th><td>{pct(v["pct_zero_trials_within_60rdmi"])}</td><td>{num(v["median_trials_within_60rdmi"])}</td><td>{pct(v["pct_gt60rdmi_nci"])}</td></tr>\n      '
        s += f"""    <h3>Access by group</h3>
    <div class="tbl"><table class="cmp" data-fig="access-by-group">
      <caption>Residents aged 55 and older in each group</caption>
      <thead><tr><th scope="col">Group</th><th scope="col">No recruiting trial within 60 road-miles</th><th scope="col">Typical number of trials within 60 road-miles</th><th scope="col">More than 60 road-miles from an NCI-designated center</th></tr></thead>
      <tbody>{body}</tbody>
    </table></div>
    <p class="fine">The typical number is the median: half of the group’s residents have more trials within reach and half have fewer. Neighborhoods are census tracts, ranked nationally by median household income. Groups with too few residents to estimate are left out.</p>
"""
    s += f'    <p class="fine">These figures describe who lives near trials, not who enrolls in them. Source: {esc(d["source"])}; calculated by this site from census-tract counts.</p>\n  </section>\n'
    return s


def reach_sentence(r, who):
    """The lead sentence of a district or state page: plain words when nobody, or everybody, is without a trial within reach."""
    z, l20 = r["people_zero_trials_within_60rdmi"], pct(r["pct_lt20_trials_within_60rdmi"])
    if z == 0: first = f"All {who} have at least one recruiting cancer treatment trial within 60 road-miles of home"
    else: first = f"{pct(r['pct_zero_trials_within_60rdmi'])} of {who} have no recruiting cancer treatment trial within 60 road-miles of home ({num(z)} {plural(z, 'person', 'people')})"
    return first + (", and none have fewer than 20." if r["people_lt20_trials_within_60rdmi"] == 0 else f", and {l20} have fewer than 20.")


def actions(prefix, links):
    return '  <p class="actions">' + "".join(f'<a class="btn{" primary" if i == 0 else ""}" href="{esc(prefix + href)}">{esc(lab)}</a>' for i, (lab, href) in enumerate(links)) + "</p>\n"


# ---------------------------------------------------------------- county
def county_page(c, st, nat, D, paths, frame, data_date):
    short = c["name"].rsplit(", ", 1)[0]; prefix = "../../"; fips = c["id"]
    n, fac = c["trials_listed_here"], c["facilities"]
    if n == 0: lede = f"No recruiting cancer treatment trial lists a site in {short}."
    else: lede = f"{num(n)} recruiting cancer treatment {plural(n, 'trial lists', 'trials list')} a site in {short}, at {num(fac)} trial {plural(fac, 'site')}."
    if c["only_site_address_unverified"]: lede += " The registry’s address for the only site is uncertain, so it may be in another county."
    if c["trials_within_60rdmi_of_center"] is not None and c["no_road_route_reason"] is None:
        t60, f60 = c["trials_within_60rdmi_of_center"], c["facilities_within_60rdmi_of_center"]
        if t60 == 0: lede += " No recruiting trial has a site within 60 road-miles of the county’s population center."
        else: lede += f" Within 60 road-miles of the county’s population center there {plural(t60, 'is', 'are')} {num(t60)} {plural(t60, 'trial')} at {num(f60)} {plural(f60, 'site')}."
    body = f'  <p class="lede">{esc(lede)}</p>\n'
    body += actions(prefix, [("See the trials", f"trials.html?county={fips}"), ("Open on the map", f"map.html?c={fips}"), ("Find trials near a ZIP code", "find.html"), ("Printable brief", f"brief.html?c={fips}")])
    body += "  <section>\n    <h2>How far residents are from trials</h2>\n" + figures(access_rows(c)) + compare_table([(short, c), (st["name"], st), ("United States", nat)]) + "  </section>\n"

    # nearest centers
    s = "  <section>\n    <h2>Nearest major trial centers</h2>\n"
    if c["no_road_route_reason"] == "island": s += f"    <p>{esc(short)} has no road connection to an NCI-designated cancer center or to a county with 100 or more recruiting trials, so no road distance is reported.</p>\n"
    elif c["no_road_route_reason"] == "off": s += f"    <p>The population center of {esc(short)} is more than 30 miles from any primary or secondary road, so no road distance is reported.</p>\n"
    else:
        if c["road_mi_nci_from_center"] is not None:
            mi, hrs = c["road_mi_nci_from_center"], c["drive_hours_nci"]
            s += f"    <p data-fig=\"nci\">The NCI-designated cancer center nearest to most residents is <b>{esc(c['nearest_nci'])}</b>. From the county’s population center the nearest NCI-designated center is <b>{num(mi)} road-miles</b> away" + (f", about {hrs:g} {plural(hrs, 'hour')} of driving" if hrs else "") + "."
            if mi >= 30: s += f" For a trial with visits every two weeks over six months, that is about {num(mi * 2 * 13)} miles of driving."
            s += "</p>\n"
        if c["road_mi_broad_menu_from_center"] is not None:
            mi = c["road_mi_broad_menu_from_center"]
            if mi == 0: s += f"    <p data-fig=\"broad\">{esc(short)} itself has 100 or more recruiting trials.</p>\n"
            else: s += f"    <p data-fig=\"broad\">The nearest county with 100 or more recruiting trials is <b>{num(mi)} road-miles</b> from the population center. The one nearest to most residents is {esc(c['nearest_broad_menu'])}.</p>\n"
    body += s + "  </section>\n" + who_lives(c, [(short, c), (st["name"], st), ("United States", nat)])

    # burden and care
    s = "  <section>\n    <h2>Cancer burden and cancer care</h2>\n    <ul class=\"facts\">\n"
    inc, mor, onc = c["incidence"], c["mortality"], c["oncologists"]
    if inc["status"] == "ok" and inc["all"] is not None:
        s += f"      <li data-fig=\"inc\"><b>{rate(inc['all'])}</b> new cancer cases per 100,000 residents a year (age-adjusted, all ages, {esc(inc['period'])}), about {num(inc['cases_per_year'])} cases a year" + (". Small numbers: interpret with caution" if inc["small_numbers"] else "") + ".</li>\n"
    else: s += f"      <li data-fig=\"inc\">Cancer incidence: {esc(inc['status_text'])}.</li>\n"
    if mor["status"] == "ok" and mor["all"] is not None:
        s += f"      <li data-fig=\"mort\"><b>{rate(mor['all'])}</b> cancer deaths per 100,000 residents a year (age-adjusted, all ages, {esc(mor['period'])}), about {num(mor['deaths_per_year'])} deaths a year" + (". Small numbers: interpret with caution" if mor["small_numbers"] else "") + (". This is in the top third of US counties" if c["mortality_top_third"] else "") + ".</li>\n"
    else: s += f"      <li data-fig=\"mort\">Cancer deaths: {esc(mor['status_text'])}.</li>\n"
    oc = onc["count"]
    s += f"      <li data-fig=\"onc\"><b>{num(oc)}</b> medical {plural(oc, 'oncologist or hematologist has', 'oncologists and hematologists have')} a Medicare practice location in the county" + (f" ({num(onc['within_60rdmi'])} within 60 road-miles of the population center)" if onc.get("within_60rdmi") is not None else "") + f". On the map’s oncologists-and-trials layer the county is “{esc(onc['class_label'])}”.</li>\n"
    if c["rucc_label"]: s += f"      <li>Rural-urban classification (USDA): {esc(c['rucc_label'])}.</li>\n"
    s += "    </ul>\n    <h3>Household context</h3>\n" + context_list(c["context"]) + "  </section>\n"
    body += s

    # congress
    ds = [D[d] for d in c["districts"] if d in D]
    if ds:
        items = []
        for d in ds:
            m = d["member"]; who = f"{m['name']} ({m['party']})" if m.get("name") else "seat vacant"
            items.append(f'<li><a href="{esc(Path(paths[d["id"]]).name)}">{esc(d["name"])}</a>: {esc(who)}</li>')
        body += f"  <section>\n    <h2>In Congress</h2>\n    <p>{esc(short)} lies in {len(ds)} congressional {plural(len(ds), 'district')}. Boundaries: {esc(ds[0]['plan'])}.</p>\n    <ul class=\"links\">{''.join(items)}</ul>\n  </section>\n"
    body += f'  <section>\n    <h2>More for {esc(short)}</h2>\n    <ul class="links"><li><a href="{prefix}community.html?c={fips}">Your community: this county’s figures with explanations</a></li><li><a href="./">All counties and districts in {esc(st["name"])}</a></li><li><a href="{prefix}learn.html">Understand clinical trials</a></li></ul>\n  </section>\n'

    desc = lede + f" {pct(c['pct_zero_trials_within_60rdmi'])} of residents 55+ have no trial within 60 road-miles."
    return page(path=paths[fips], prefix=prefix, title=f"Cancer clinical trials near {c['name']} — {SITE_NAME}", description=desc,
                h1=f"Cancer clinical trials near {c['name']}", kicker="County profile",
                crumbs=[("Places", "places/", "../"), (st["name"], paths[st["id"]].replace("index.html", ""), "./"), (short, None, None)],
                body=body, level="place-county", place_id=fips, header=frame[0], footer=frame[1], data_date=data_date)


# ---------------------------------------------------------------- district
def district_page(d, st, nat, C, paths, frame, data_date):
    prefix = "../../"; m = d["member"]; label = f"the {d['name']} congressional district"
    if m.get("name"): rep = f"The district is represented by <b>{esc(m['name'])}</b> ({esc(m['party'])}), who {position_text(m['ctma_hr3521'], m['bill'], m['bill_url'])}."
    else: rep = "The seat is vacant."
    body = f'  <p class="lede">{esc(reach_sentence(d, "residents aged 55 and older in " + label))}</p>\n'
    body += f'  <p data-fig="member">{rep} Boundaries: {esc(d["plan"])}.</p>\n'
    body += actions(prefix, [("Open on the map", f"map.html?d={d['geoid']}"), ("Printable brief", f"brief.html?d={d['geoid']}"), ("What could help", f"act.html?d={d['geoid']}")])
    body += "  <section>\n    <h2>How far residents are from trials</h2>\n" + figures(access_rows(d)) + compare_table([(d["name"], d), (st["name"], st), ("United States", nat)])
    extra = []
    if d["median_road_mi_nci"] is not None: extra.append(f"The median resident lives <b>{num(d['median_road_mi_nci'])} road-miles</b> from the nearest NCI-designated cancer center; the center nearest to most residents is {esc(d['nearest_nci'])}.")
    extra.append(f"{num(d['trials_listed_here'])} recruiting {plural(d['trials_listed_here'], 'trial lists', 'trials list')} a site in a county that overlaps the district.")
    extra.append(f"{pct(d['nonmetro_pct'])} of residents 55+ live in nonmetro counties.")
    body += "    <p data-fig=\"extra\">" + " ".join(extra) + "</p>\n  </section>\n" + who_lives(d, [(d["name"], d), (st["name"], st), ("United States", nat)]) + type_table(d)
    o = d["oncologists"]
    body += f"  <section>\n    <h2>Cancer burden and cancer care</h2>\n    <ul class=\"facts\">\n      <li data-fig=\"inc\"><b>{rate(d['incidence_all_sites'])}</b> new cancer cases per 100,000 residents a year (age-adjusted; the mean of county rates weighted by residents 55+), about {num(d['incidence_all_sites_cases_per_year'])} cases a year.</li>\n"
    body += f"      <li data-fig=\"onc\"><b>{num(o['count'])}</b> medical {plural(o['count'], 'oncologist or hematologist', 'oncologists and hematologists')} with a Medicare practice location in the district’s counties. {pct(o['pct_pop55_in_counties_with_oncologists_no_trials'])} of residents 55+ live in a county where oncologists practice and no listed trial recruits.</li>\n    </ul>\n    <h3>Household context</h3>\n" + context_list(d["context"]) + "  </section>\n"
    cs = sorted((C[f] for f in d["counties"] if f in C), key=lambda c: c["name"])
    if cs:
        body += f"  <section>\n    <h2>Counties in the district</h2>\n    <p>{len(cs)} {plural(len(cs), 'county overlaps', 'counties overlap')} the district. A county split between districts appears on each.</p>\n    <ul class=\"links cols\">" + "".join(
            f'<li><a href="{esc(("../" + paths[c["id"]].split("/", 1)[1]) if c["state"] != d["state"] else Path(paths[c["id"]]).name)}">{esc(c["name"].rsplit(", ", 1)[0])}</a></li>' for c in cs) + "</ul>\n  </section>\n"
    body += f'  <section>\n    <h2>More for this district</h2>\n    <ul class="links"><li><a href="{prefix}community.html?d={d["geoid"]}">Your community: this district’s figures with explanations</a></li><li><a href="./">All counties and districts in {esc(st["name"])}</a></li><li><a href="{prefix}act.html?d={d["geoid"]}">What could help, and the bills before Congress</a></li></ul>\n  </section>\n'
    desc = reach_sentence(d, "residents 55+ in " + label) + " Figures, cancer types, counties and the member of Congress."
    return page(path=paths[d["id"]], prefix=prefix, title=f"Cancer clinical trial access in {label} — {SITE_NAME}", description=desc,
                h1=f"Cancer clinical trial access in {label}", kicker="Congressional district profile",
                crumbs=[("Places", "places/", "../"), (st["name"], paths[st["id"]].replace("index.html", ""), "./"), (d["name"], None, None)],
                body=body, level="place-district", place_id=d["geoid"], header=frame[0], footer=frame[1], data_date=data_date)


# ---------------------------------------------------------------- state
def state_page(st, nat, C, D, paths, frame, data_date):
    prefix = "../../"; name = st["name"]; the = "the " + name if st["id"] == "DC" else name
    body = f'  <p class="lede">{esc(reach_sentence(st, "residents aged 55 and older in " + the))} {num(st["trials_listed_here"])} recruiting {plural(st["trials_listed_here"], "trial lists", "trials list")} a site in {esc(the)}.</p>\n'
    body += actions(prefix, [("Open on the map", f"map.html?s={st['id']}"), ("Find trials near a ZIP code", "find.html"), ("Printable brief", f"brief.html?s={st['id']}")])
    body += "  <section>\n    <h2>How far residents are from trials</h2>\n" + figures(access_rows(st)) + compare_table([(name, st), ("United States", nat)])
    if st["median_road_mi_nci"] is not None: body += f"    <p data-fig=\"extra\">The median resident lives <b>{num(st['median_road_mi_nci'])} road-miles</b> from the nearest NCI-designated cancer center; the center nearest to most residents is {esc(st['nearest_nci'])}.</p>\n"
    body += "  </section>\n"
    if st.get("metro") and st.get("nonmetro"):
        me, no = st["metro"], st["nonmetro"]
        body += f"""  <section>
    <h2>Metro and nonmetro counties</h2>
    <p>{pct(st['nonmetro_pct'])} of {esc(name)} residents aged 55 and older live in nonmetro counties.</p>
    <div class="tbl"><table class="cmp" data-fig="rural">
      <thead><tr><th scope="col">Measure</th><th scope="col">Metro counties ({num(me['counties'])})</th><th scope="col">Nonmetro counties ({num(no['counties'])})</th></tr></thead>
      <tbody><tr><th scope="row">Residents aged 55 and older</th><td>{num(me['pop55'])}</td><td>{num(no['pop55'])}</td></tr>
      <tr><th scope="row">No recruiting trial within 60 road-miles</th><td>{pct(me['pct_zero_trials_within_60rdmi'])}</td><td>{pct(no['pct_zero_trials_within_60rdmi'])}</td></tr>
      <tr><th scope="row">Fewer than 20 trials within 60 road-miles</th><td>{pct(me['pct_lt20_trials_within_60rdmi'])}</td><td>{pct(no['pct_lt20_trials_within_60rdmi'])}</td></tr>
      <tr><th scope="row">Average trials within 60 road-miles</th><td>{num(me['mean_trials_within_60rdmi'])}</td><td>{num(no['mean_trials_within_60rdmi'])}</td></tr></tbody>
    </table></div>
  </section>
"""
    body += who_lives(st, [(name, st), ("United States", nat)]) + type_table(st)
    o, ip = st["oncologists"], st.get("incidence_published") or {}
    body += "  <section>\n    <h2>Cancer burden and cancer care</h2>\n    <ul class=\"facts\">\n"
    if ip.get("all") is not None: body += f"      <li data-fig=\"inc\"><b>{rate(ip['all'])}</b> new cancer cases per 100,000 residents a year (age-adjusted, all ages, {esc(ip.get('period', ''))}), about {num(ip['cases_per_year'])} cases a year.</li>\n"
    body += f"      <li data-fig=\"onc\"><b>{num(o['count'])}</b> medical oncologists and hematologists with a Medicare practice location. {pct(o['pct_pop55_in_counties_with_oncologists_no_trials'])} of residents 55+ live in a county where oncologists practice and no listed trial recruits ({num(o['counties_with_oncologists_no_trials'])} {plural(o['counties_with_oncologists_no_trials'], 'county', 'counties')}).</li>\n    </ul>\n    <h3>Household context</h3>\n" + context_list(st["context"]) + "  </section>\n"
    if st["senators"]:
        body += "  <section>\n    <h2>In Congress</h2>\n    <ul class=\"facts\" data-fig=\"senators\">" + "".join(f"<li>Senator <b>{esc(s['name'])}</b> ({esc(s['party'])}) {position_text(s['s4440'], s['bill'], s['bill_url'])}.</li>" for s in st["senators"]) + "</ul>\n  </section>\n"
    ds = sorted((d for d in D.values() if d["state"] == st["id"]), key=lambda d: d["id"])
    if ds:
        rows = "".join(f'<tr><th scope="row"><a href="{esc(Path(paths[d["id"]]).name)}">{esc(d["name"])}</a></th><td>{esc(d["member"]["name"] + " (" + d["member"]["party"] + ")" if d["member"].get("name") else "Vacant")}</td><td>{pct(d["pct_zero_trials_within_60rdmi"])}</td><td>{pct(d["pct_lt20_trials_within_60rdmi"])}</td></tr>\n      ' for d in ds)
        body += f"""  <section>
    <h2>Congressional districts</h2>
    <div class="tbl"><table class="list" data-list="districts">
      <thead><tr><th scope="col">District</th><th scope="col">Member</th><th scope="col">No trial within 60 road-miles</th><th scope="col">Fewer than 20 trials</th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
  </section>
"""
    cs = sorted((c for c in C.values() if c["state"] == st["id"]), key=lambda c: c["name"])
    rows = "".join(f'<tr><th scope="row"><a href="{esc(Path(paths[c["id"]]).name)}">{esc(c["name"].rsplit(", ", 1)[0])}</a></th><td>{num(c["pop55"])}</td><td>{num(c["trials_listed_here"])}</td><td>{pct(c["pct_zero_trials_within_60rdmi"])}</td><td>{pct(c["pct_lt20_trials_within_60rdmi"])}</td></tr>\n      ' for c in cs)
    body += f"""  <section>
    <h2>Counties</h2>
    <p>Shares are of residents aged 55 and older.</p>
    <div class="tbl"><table class="list" data-list="counties">
      <thead><tr><th scope="col">County</th><th scope="col">Residents 55+</th><th scope="col">Trials with a site in the county</th><th scope="col">No trial within 60 road-miles</th><th scope="col">Fewer than 20 trials</th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
  </section>
"""
    desc = reach_sentence(st, "residents 55+ in " + the) + " Figures for every county and congressional district."
    return page(path=paths[st["id"]], prefix=prefix, title=f"Cancer clinical trial access in {the}, by county and congressional district — {SITE_NAME}", description=desc,
                h1=f"Cancer clinical trial access in {the}", kicker="State profile" if st["id"] != "DC" else "Profile", crumbs=[("Places", "places/", "../"), (name, None, None)],
                body=body, level="place-state", place_id=st["id"], header=frame[0], footer=frame[1], data_date=data_date)


# ---------------------------------------------------------------- the index
def index_page(nat, S, paths, frame, data_date):
    prefix = "../"
    body = f'  <p class="lede">{pct(nat["pct_zero_trials_within_60rdmi"])} of Americans aged 55 and older, {num(nat["people_zero_trials_within_60rdmi"])} people, have no recruiting cancer treatment trial within 60 road-miles of home. Choose a state for its counties and congressional districts.</p>\n'
    body += actions(prefix, [("Open the map", "map.html"), ("Find trials near a ZIP code", "find.html"), ("Key findings", "findings.html")])
    body += "  <section>\n    <h2>The United States</h2>\n" + figures(access_rows(nat)) + "  </section>\n" + who_lives(nat, [("United States", nat)])
    rows = "".join(f'<tr><th scope="row"><a href="{esc(paths[s["id"]].split("/", 1)[1].replace("index.html", ""))}">{esc(s["name"])}</a></th><td>{num(s["pop55"])}</td><td>{num(s["trials_listed_here"])}</td><td>{pct(s["pct_zero_trials_within_60rdmi"])}</td><td>{pct(s["pct_lt20_trials_within_60rdmi"])}</td></tr>\n      ' for s in sorted(S.values(), key=lambda s: s["name"]))
    body += f"""  <section>
    <h2>States</h2>
    <p>Shares are of residents aged 55 and older.</p>
    <div class="tbl"><table class="list" data-list="states">
      <thead><tr><th scope="col">State</th><th scope="col">Residents 55+</th><th scope="col">Trials with a site in the state</th><th scope="col">No trial within 60 road-miles</th><th scope="col">Fewer than 20 trials</th></tr></thead>
      <tbody>{rows}</tbody>
    </table></div>
  </section>
"""
    desc = f"Cancer clinical trial access for every US state, congressional district and county: {pct(nat['pct_zero_trials_within_60rdmi'])} of Americans 55+ have no recruiting cancer treatment trial within 60 road-miles of home."
    return page(path="places/index.html", prefix=prefix, title=f"Cancer clinical trial access by state, congressional district and county — {SITE_NAME}", description=desc,
                h1="Cancer clinical trial access by state, district and county", kicker="Places", crumbs=[("Places", None, None)],
                body=body, level="places", place_id="US", header=frame[0], footer=frame[1], data_date=data_date)


# ---------------------------------------------------------------- main
def main():
    load = lambda f: json.loads((API / f).read_text(encoding="utf-8"))
    nat = load("national.json")
    S = {r["id"]: r for r in load("all_states.json")}
    D = {r["id"]: r for r in load("all_districts.json")}
    C = {r["id"]: r for r in load("all_counties.json")}
    data_date = nat["data_as_of"]
    frame = site_frame()

    # addresses: stable from one refresh to the next (they depend only on names and ids)
    paths, manifest, seen = {}, [], set()
    def claim(pid, level, name, path):
        if path in seen: sys.exit(f"build_place_pages: two places would share the address {path}")
        seen.add(path); paths[pid] = path; manifest.append({"path": path, "id": pid, "level": level, "name": name})
    claim("US", "national", "United States", "places/index.html")
    st_slug = {sid: slug(s["name"]) for sid, s in S.items()}
    for sid, s in sorted(S.items()): claim(sid, "state", s["name"], f"places/{st_slug[sid]}/index.html")
    for did, d in sorted(D.items()):
        nn = did.split("-")[1]; claim(did, "district", d["name"], f"places/{st_slug[d['state']]}/district-{'at-large' if nn == '00' else str(int(nn))}.html")
    for fips, c in sorted(C.items()): claim(fips, "county", c["name"], f"places/{st_slug[c['state']]}/{slug(c['name'].rsplit(', ', 1)[0])}.html")

    if OUT.exists(): shutil.rmtree(OUT)
    def write(path, text):
        p = DOCS / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8")
    write("places/index.html", index_page(nat, S, paths, frame, data_date))
    for sid, s in S.items(): write(paths[sid], state_page(s, nat, C, D, paths, frame, data_date))
    for did, d in D.items(): write(paths[did], district_page(d, S[d["state"]], nat, C, paths, frame, data_date))
    for fips, c in C.items(): write(paths[fips], county_page(c, S[c["state"]], nat, D, paths, frame, data_date))
    (OUT / "manifest.json").write_text(json.dumps({"data_as_of": data_date, "pages": manifest}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    size = sum(f.stat().st_size for f in OUT.rglob("*.html"))
    print(f"place pages: {len(manifest):,} pages ({len(S)} states, {len(D)} districts, {len(C):,} counties, 1 index), {size / 1e6:.1f} MB, data as of {data_date} -> docs/places/")


if __name__ == "__main__":
    main()
