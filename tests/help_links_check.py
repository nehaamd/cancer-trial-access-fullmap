#!/usr/bin/env python3
"""Do the outside links under "People who can help" on the patient page (docs/find.html) still open?

The page sends patients to other organizations' pages. Those pages move: a renamed address would leave a patient on an error page, and
nothing on this site would show it. This script requests every outside link in the help list once and sorts the answers:

    opens          the page answered
    moved          it answered, but only after being sent to another address: worth a look, and the new address is given
    home page      it answered with the site's home page instead of the page asked for: the page was probably removed
    did not open   "not found" (404, 410), or the site's name no longer exists
    could not tell the site refused an automated request, or did not answer in time: a person has to open it

Many of these sites refuse a plain automated request, and at least one answers "not found" to it while showing the page to a person
(mds-foundation.org, 1 Dec 2026). So every link that does not simply open is tried a second time in a real browser (Chromium, through
Playwright, when it is installed), and a "not found" counts only if the page shown says so or is nearly empty.

It never stops a refresh. Links that did not open, or now land on a home page, are reported as a warning on the run's page and in its
summary. Every result is written to out/help_links.json, which the refresh commits, so the latest result can be read in the repository.
It checks that a page opens, not that it still says what the help list says: tests/help_groups.md has what each page said and when.

    python3 tests/help_links_check.py            # check, report, exit 0
    python3 tests/help_links_check.py --strict   # exit 1 if any link did not open (for a run by hand)
"""
import datetime, json, os, re, sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "find.html"
OUT = ROOT / "out" / "help_links.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}


def links():
    """Every outside link in the help list's code, in page order, with the cancer-type key or the row it belongs to."""
    s = PAGE.read_text(encoding="utf-8")
    a = s.index("// People who can help"); b = s.index("getElementById('help-list').innerHTML", a)
    out, seen = [], set()
    for line in s[a:b].splitlines():
        if line.lstrip().startswith("//"): continue
        key = re.match(r"\s*(\w+): \[", line); row = re.search(r'data-help="(\w+)"', line)
        for url in re.findall(r"https://[^\s'\"`<>)]+", line):
            if url not in seen: seen.add(url); out.append(((key.group(1) if key else row.group(1) if row else "list"), url))
    return out


def norm(u):
    p = urlsplit(u); return re.sub(r"^www\.", "", p.netloc.lower()), p.path.rstrip("/")


def look(url):
    import requests
    last = ""
    for attempt in (1, 2):
        try:
            r = requests.get(url, headers=UA, timeout=25, allow_redirects=True, stream=True); code, final = r.status_code, r.url; r.close()
        except requests.exceptions.ConnectionError as e:
            last = "the site's name was not found" if re.search(r"Name or service not known|getaddrinfo|NameResolution|nodename nor servname", str(e)) else "no connection"
            if last.startswith("the site"): return "did not open", last, ""
            continue
        except requests.exceptions.RequestException as e:
            last = type(e).__name__; continue
        if code in (404, 410): return "did not open", f"status {code}", final
        if code >= 400: last = f"status {code}"; continue
        (h0, p0), (h1, p1) = norm(url), norm(final)
        if (h0, p0) == (h1, p1): return "opens", "", ""
        if p0 and not p1: return "home page", "sent to the site's home page", final
        return "moved", "sent to another address", final
    return "could not tell", last or "no answer", ""


# Sites whose "not found" cannot be believed from GitHub's servers. mds-foundation.org answered 404 with an empty page to both the plain
# request and the browser in two runs on 1 Dec 2026, while the same address opened in full for a person that day. A "did not open" from
# such a site is reported as "could not tell": open it by hand. Remove an entry if the site starts answering.
UNRELIABLE = {"mds-foundation.org": "this site answers 'not found' to automated requests although the page opens for a person (1 Dec 2026): open it by hand"}
GONE = re.compile(r"not found|404|can.?t be found|cannot be found|doesn.?t exist|does not exist|no longer (available|exists)|page (is )?missing", re.I)
WALL = re.compile(r"just a moment|attention required|access denied|are you a robot|verify you are human|security check", re.I)


def browser_pass(rows):
    """Second look, in a real browser, at the links a plain request could not settle. Changes the rows in place."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "Playwright is not installed, so no link was tried in a browser"
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(user_agent=UA["User-Agent"], locale="en-US", viewport={"width": 1280, "height": 900})
        for r in rows:
            pg = ctx.new_page()
            try:
                resp = pg.goto(r["url"], wait_until="domcontentloaded", timeout=45000); pg.wait_for_timeout(3000)
                code = resp.status if resp else 0; final = pg.url; title = " ".join((pg.title() or "").split())[:100]
                h1 = pg.locator("h1").first.inner_text(timeout=2000) if pg.locator("h1").count() else ""; size = len(pg.inner_text("body", timeout=5000))
            except Exception as e:
                r["detail"] = f"{r.get('detail', '')}; in a browser: {type(e).__name__}".strip("; "); continue
            finally:
                pg.close()
            r.pop("now_at", None)
            if code in (404, 410):
                if GONE.search(title) or GONE.search(h1) or size < 600: r["result"], r["detail"] = "did not open", f"status {code} in a browser too, page titled '{title}'"
                else: r["result"], r["detail"] = "could not tell", f"answers 'not found' (status {code}) but shows a page titled '{title}': open it by hand"
            elif code >= 400 or code == 0 or WALL.search(title):
                r["result"], r["detail"] = "could not tell", f"status {code or 'none'} in a browser too" + (f", page titled '{title}'" if title else "")
            else:
                (h0, p0), (h1n, p1) = norm(r["url"]), norm(final)
                if (h0, p0) == (h1n, p1): r["result"], r["detail"] = "opens", "in a browser; the site refuses a plain automated request"
                elif p0 and not p1: r["result"], r["detail"], r["now_at"] = "home page", "sent to the site's home page", final
                else: r["result"], r["detail"], r["now_at"] = "moved", "sent to another address", final
        b.close()
    return ""


def main():
    todo = links()
    if len(todo) < 15: print(f"help links: only {len(todo)} links found in {PAGE.name}; the page's code changed and this check must be updated"); sys.exit(1 if "--strict" in sys.argv else 0)
    rows = []
    for key, url in todo:
        status, why, final = look(url); rows.append({"for": key, "url": url, "result": status, **({"detail": why} if why else {}), **({"now_at": final} if final else {})})
    again = [r for r in rows if r["result"] in ("could not tell", "did not open") and "name was not found" not in r.get("detail", "")]
    note = browser_pass(again) if again else ""
    if note: print("help links: " + note)
    for r in rows:
        if r["result"] == "did not open" and norm(r["url"])[0] in UNRELIABLE: r["result"], r["detail"] = "could not tell", UNRELIABLE[norm(r["url"])[0]]
    for r in rows: print(f"{r['result']:14} {r['for']:26} {r['url']}" + (f"  ({r.get('detail', '')}{': ' + r['now_at'] if r.get('now_at') else ''})" if r.get("detail") else ""), flush=True)
    n = lambda k: sum(r["result"] == k for r in rows)
    bad = [r for r in rows if r["result"] in ("did not open", "home page")]; unsure = [r for r in rows if r["result"] == "could not tell"]; moved = [r for r in rows if r["result"] == "moved"]
    line = f"help links: {len(rows)} checked: {n('opens')} open, {len(moved)} moved, {len(bad)} did not open, {len(unsure)} could not be told"
    print(line)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"checked": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "page": "docs/find.html, People who can help",
                               "note": "Opens = the page answered an automated request. It does not show that the page still says what the help list says (tests/help_groups.md).",
                               "summary": {"checked": len(rows), "opens": n("opens"), "moved": len(moved), "did_not_open": len(bad), "could_not_tell": len(unsure)}, "links": rows}, indent=1) + "\n", encoding="utf-8")
    short = lambda rs: "; ".join(f"{r['for']}: {r['url']}" + (f" ({r['detail']})" if r.get("detail") else "") for r in rs)[:3000]
    if bad: print(f"::warning title=Patient page: {len(bad)} help link(s) did not open::{short(bad)}. Open each one, then fix the row in docs/find.html (HELP_BY_TYPE) and tests/help_groups.md.")
    if moved: print(f"::notice title=Patient page: {len(moved)} help link(s) were sent to another address::" + "; ".join(f"{r['for']}: {r['url']} -> {r['now_at']}" for r in moved)[:3000])
    if unsure: print(f"::notice title=Patient page: {len(unsure)} help link(s) could not be checked automatically::{short(unsure)}")
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ and (bad or moved or unsure):
        with open(summ, "a", encoding="utf-8") as fh:
            fh.write(f"### Help links on the patient page\n\n{line[12:]}.\n\n| Result | For | Link | Detail |\n|---|---|---|---|\n")
            for r in bad + moved + unsure: fh.write(f"| {r['result']} | {r['for']} | {r['url']} | {r.get('detail', '')}{' → ' + r['now_at'] if r.get('now_at') else ''} |\n")
    if bad and "--strict" in sys.argv: sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except SystemExit: raise
    except Exception as e:   # this check never stops a refresh
        print(f"help links: the check itself failed ({type(e).__name__}: {e})"); print(f"::notice title=Patient page: the help-link check did not run::{type(e).__name__}: {str(e)[:300]}")
