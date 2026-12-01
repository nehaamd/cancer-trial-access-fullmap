#!/usr/bin/env python3
"""Browser check of the pages a visitor uses: do the main buttons, links, lists and downloads work, on the data in docs/?

It opens the site in a real browser (Chromium, through Playwright) and does what a visitor does: opens the map, presses its main
buttons, opens a county, its trials and its sites, downloads a file and an image, looks trials up by ZIP code, and loads every other
page at phone and laptop width. It exists because the automatic checks guarded the numbers and nothing guarded the controls: two of
the map's main buttons did nothing for twelve days in November 2026 before a reviewer pressed them.

Every expectation follows the data in docs/ (a count is read from the page's own data and compared with what the page shows), so a
registry refresh cannot make it fail by moving a number. The question box's server is never called: requests to it are blocked.

    python3 tests/browser_check.py                 # serves docs/ itself on a free port
    python3 tests/browser_check.py http://host/    # or checks a site that is already being served
Exit code 1 if any check fails. Needs: pip install playwright; playwright install chromium (or set CHROME to a browser's path).
"""
import asyncio, http.server, json, os, re, socket, sys, threading
from pathlib import Path
from playwright.async_api import async_playwright

DOCS = Path(__file__).resolve().parent.parent / "docs"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail)); print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""), flush=True)


def serve():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    class handler(http.server.SimpleHTTPRequestHandler):   # serves docs/ and keeps its request log out of the output
        def __init__(self, *a, **k): super().__init__(*a, directory=str(DOCS), **k)
        def log_message(self, *a, **k): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}/"


BAD_TEXT = re.compile(r"\bundefined\b|\bNaN\b|\[object Object\]")
PAGES = ["index.html", "findings.html", "find.html", "learn.html", "methods.html", "about.html", "api.html", "act.html", "community.html", "brief.html", "404.html"]


async def main(base):
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--no-sandbox"])
        errors = []

        async def new_page(width=1440, height=900, js=True, downloads=False):
            ctx = await browser.new_context(viewport={"width": width, "height": height}, java_script_enabled=js, accept_downloads=downloads)
            await ctx.route(re.compile(r"workers\.dev"), lambda r: r.abort())          # the question box's server is never called
            pg = await ctx.new_page(); pg.on("pageerror", lambda e: errors.append(f"{pg.url.split('/')[-1][:60]}: {str(e)[:160]}")); return pg

        async def text(pg): return await pg.inner_text("body")

        # ------------------------------------------------------------------ the map
        m = await new_page(downloads=True)
        await m.goto(base + "map.html"); await m.wait_for_function("window.DATA && document.querySelectorAll('#map path').length > 3000", timeout=60000); await m.wait_for_timeout(1500)
        check("map: opens and draws the counties", True, f"{await m.evaluate('document.querySelectorAll(\"#map path\").length')} shapes")
        t = await text(m); check("map: the opening panel shows a headline share", re.search(r"\d\.\d%", t) is not None)
        LABELS = "(() => { const s = [...document.querySelectorAll('#pane .stat')]; return [s.length, s.filter(e => { const l = e.querySelector('.lab'); return l && l.textContent.replace(/[\\s·]/g, '').length > 3; }).length]; })()"   # every figure in the panel carries a short label
        n, lab = await m.evaluate(LABELS); check("map: every figure in the opening panel has a short label", n >= 4 and lab == n, f"{lab} of {n}")
        check("map: no 'undefined' or 'NaN' in the opening view", not BAD_TEXT.search(t), (BAD_TEXT.search(t) or [""])[0])
        for sel, label in (("#st-d", "Browse states and districts"), ("#st-c", "Find a county")):
            if await m.locator(sel).count():
                await m.locator(sel).first.click(); await m.wait_for_timeout(400)
                opened = await m.evaluate("(() => { const e = document.getElementById('explore-pop'); return !!e && !e.hidden && getComputedStyle(e).display !== 'none'; })()")
                focus = await m.evaluate("document.activeElement.id")
                check(f"map: the '{label}' button opens the picker", opened and focus.startswith("pick-"), f"menu open {opened}, focus on {focus or 'nothing'}")
                await m.keyboard.press("Escape"); await m.wait_for_timeout(200)
            else: check(f"map: the '{label}' button exists", False, f"{sel} not found")

        # a county that has trials and sites, chosen from the data: the one with the most trials
        cf = await m.evaluate("Object.entries(DATA.counties).sort((a, b) => b[1].t - a[1].t)[0][0]")
        want = await m.evaluate(f"(() => {{ const c = DATA.counties['{cf}']; return {{ t: c.t, f: c.f, name: c.n }}; }})()")
        await m.goto(base + f"map.html?c={cf}&lt=1"); await m.wait_for_function("document.querySelector('#pane-body') && document.querySelector('#pane-body').innerText.length > 200", timeout=60000); await m.wait_for_timeout(1200)
        t = await m.inner_text("#pane-body")
        check("map: a county link opens that county's panel", want["name"].split(" ")[0] in t, want["name"])
        check("map: the county panel shows the county's trial count from the data", f"{want['t']:,}" in t, f"{want['t']:,} trials")
        check("map: no 'undefined' or 'NaN' in the county panel", not BAD_TEXT.search(t))
        n, lab = await m.evaluate(LABELS); check("map: every figure in the county panel has a short label", n >= 4 and lab == n, f"{lab} of {n}")
        await m.goto(base + f"map.html?c={cf}&lt=1&tab=trials"); await m.wait_for_selector("#tr-table tr", timeout=60000); await m.wait_for_timeout(800)
        n_rows = await m.locator("#tr-table tbody tr").count(); cnt = await m.inner_text("#tr-count")
        check("map: the Trials tab lists the county's trials", n_rows > 0 and f"{want['t']:,}" in cnt, f"{n_rows} rows shown; header says '{cnt.strip()[:40]}'")
        async with m.expect_download(timeout=30000) as d: await m.click("#tr-csv")
        lines = Path(await (await d.value).path()).read_text(encoding="utf-8-sig").strip().split("\n")
        check("map: the Trials CSV download has one line per trial", len(lines) - 2 == want["t"], f"{len(lines) - 2} data lines for {want['t']:,} trials")
        await m.goto(base + f"map.html?c={cf}&lt=1&tab=sites"); await m.wait_for_selector("#si-table tr", timeout=60000); await m.wait_for_timeout(800)
        cnt = await m.inner_text("#si-count")
        check("map: the Sites tab lists the county's sites", await m.locator("#si-table tbody tr").count() > 0 and f"{want['f']:,}" in cnt, cnt.strip()[:50])
        async with m.expect_download(timeout=30000) as d: await m.click("#si-csv")
        lines = Path(await (await d.value).path()).read_text(encoding="utf-8-sig").strip().split("\n")
        check("map: the Sites CSV download has one line per site", len(lines) - 2 == want["f"], f"{len(lines) - 2} data lines for {want['f']:,} sites")

        # every cut-off and every unit loads, and the selection's veil stays under the circles
        for q in ("?lt=1", "?lt=20", "?lt=5", "?lt=100", "?u=district&lt=1", "?u=state&lt=20", "?tab=changes&lt=1", "?tab=burden&lt=1", "?tab=compare&lt=1", "?lt=1&type=breast", "?m=inc&lt=1", "?m=onc&lt=1"):
            before = len(errors); await m.goto(base + "map.html" + q); await m.wait_for_function("window.DATA && document.querySelectorAll('#map path').length > 50", timeout=60000); await m.wait_for_timeout(2500)
            t = await text(m); check(f"map: view {q} loads cleanly", len(errors) == before and not BAD_TEXT.search(t), (errors[-1] if len(errors) > before else (BAD_TEXT.search(t) or [""])[0]))
        st = await m.evaluate("Object.keys(DATA.state_data || {}).includes('TX') ? 'TX' : Object.keys(DATA.state_data || {})[0]")
        for lt in ("1", "5"):
            await m.goto(base + f"map.html?s={st}&lt={lt}"); await m.wait_for_selector("path.veil", state="attached", timeout=60000); await m.wait_for_timeout(5000)
            above = await m.evaluate("(() => { const v = document.querySelector('path.veil'); const sib = [...v.parentNode.children]; return sib.slice(sib.indexOf(v) + 1).filter(e => e.querySelectorAll('circle').length).length; })()")
            check(f"map: a selected state stands out at cut-off {lt} (no circles drawn over the veil)", above == 0, f"{above} circle layers above it")
        await m.goto(base + f"map.html?s={st}&lt=1"); await m.wait_for_timeout(3500); await m.click("#btn-more"); await m.wait_for_timeout(300)
        async with m.expect_download(timeout=60000) as d: await m.click("#btn-png")
        size = Path(await (await d.value).path()).stat().st_size
        check("map: 'Download this view as an image' gives an image", size > 20000, f"{size // 1024} KB")

        # the search box: a county name typed in finds the county
        await m.goto(base + "map.html"); await m.wait_for_function("window.DATA && document.querySelectorAll('#map path').length > 3000", timeout=60000); await m.wait_for_timeout(1500)
        await m.fill("#q", want["name"]); await m.wait_for_timeout(1200)
        hits = await m.locator("#q-list > *").count()
        check("map: typing a county name in the search box offers it", hits > 0, f"{hits} suggestions for '{want['name']}'")

        # phone width: the page fits and the panel is reachable
        ph = await new_page(390, 800); await ph.goto(base + f"map.html?c={cf}&lt=1"); await ph.wait_for_timeout(5000)
        over = await ph.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("map: no sideways scroll on a phone", over <= 2, f"{over}px")

        # ------------------------------------------------------------------ the ZIP finder
        f = await new_page()
        await f.goto(base + "find.html"); await f.wait_for_function("window.DATA && window.FIND", timeout=60000)
        # a ZIP code with trials nearby, from the data: the ZIP of the busiest site point
        z = await f.evaluate("(() => { let best = '', n = 0; DATA.SPX.forEach(ents => ents.forEach(e => { if (/^\\d{5}$/.test(e[0]) && e[1].length > n) { n = e[1].length; best = e[0]; } })); return best; })()")
        await f.goto(base + f"find.html?zip={z}&mi=25"); await f.wait_for_selector(".card", timeout=60000); await f.wait_for_timeout(800)
        n_cards = await f.locator(".card").count(); head = (await f.locator(".summary").first.inner_text()).split("\n")[0]
        total = int(re.sub(r"[^\d]", "", (re.search(r"([\d,]+) recruiting", head) or ["", "0"])[1]) or 0)
        check("ZIP finder: a ZIP code with sites nearby lists trials", n_cards > 0 and total > 0, f"ZIP {z}: {head[:60]}")
        href = await f.locator(".card a[href*='clinicaltrials.gov']").first.get_attribute("href")
        check("ZIP finder: each trial links to its registry record", bool(href) and re.search(r"NCT\d{8}", href) is not None, href or "no link")
        nct = re.search(r"NCT\d{8}", href or "").group(0) if href else ""
        await f.goto(base + f"find.html?zip={z}&mi=25&q={nct}"); await f.wait_for_timeout(2500)
        check("ZIP finder: an NCT number typed in the search finds that trial", await f.locator(".card").count() == 1, f"{nct}: {await f.locator('.card').count()} result(s)")
        await f.goto(base + f"find.html?zip={z}&mi=25&q=MET"); await f.wait_for_timeout(2500)
        head2 = (await f.locator(".summary").first.inner_text()).split("\n")[0]; n_met = int(re.sub(r"[^\d]", "", (re.search(r"([\d,]+) recruiting", head2) or ["", "0"])[1]) or 0)
        check("ZIP finder: a gene name matches whole words (MET is not 'metastatic')", n_met < total / 5, f"MET: {n_met} of {total}")
        if total > 50:
            await f.goto(base + f"find.html?zip={z}&mi=25"); await f.wait_for_selector(".card", timeout=60000); await f.emulate_media(media="print")
            check("ZIP finder: the printed handout says when it lists only the nearest trials", await f.locator(".print-note").first.is_visible())
            await f.emulate_media(media="screen")
        await f.goto(base + "find.html?zip=00000"); await f.wait_for_timeout(2000); t = await text(f)
        check("ZIP finder: an unknown ZIP code gets a plain message", await f.locator(".card").count() == 0 and not BAD_TEXT.search(t) and len(await f.locator(".empty, .summary").all_inner_texts()) > 0)
        # a site whose registry city and ZIP disagree carries its note (only when the data hold such a site)
        dz = await f.evaluate("(() => { for (const ents of DATA.SPX) for (const e of ents) if (e[3] && /^\\d{5}$/.test(e[0])) return e[0]; return ''; })()")
        if dz:
            await f.goto(base + f"find.html?zip={dz}&mi=10"); await f.wait_for_timeout(3000)
            check("ZIP finder: a site whose city and ZIP disagree shows the 'check this address' note", await f.locator(".doubt, .doubt-in").count() > 0, f"ZIP {dz}")

        # the place pages (docs/places/, one per state, district and county): the index, and the state, a district and the county of `cf`
        place_pages = []
        man_file = DOCS / "places" / "manifest.json"
        if man_file.exists():
            man = json.loads(man_file.read_text(encoding="utf-8"))["pages"]; mine = next((x["path"] for x in man if x["id"] == cf), None)
            if mine:
                folder = mine.rsplit("/", 1)[0] + "/"
                place_pages = ["places/", folder, mine] + [x["path"] for x in man if x["level"] == "district" and x["path"].startswith(folder)][:1]
        check("place pages: the index, a state, a district and a county page are there to test", len(place_pages) == 4, f"{len(place_pages)} found")
        # ------------------------------------------------------------------ every other page, at phone and laptop width
        for width in (390, 1280):
            pg = await new_page(width, 900)
            for name in PAGES + [f"trials.html?county={cf}", f"community.html?c={cf}", f"brief.html?c={cf}", f"act.html?c={cf}"] + place_pages:
                before = len(errors); await pg.goto(base + name); await pg.wait_for_timeout(1800 if "brief" not in name else 2600)
                t = await text(pg); over = await pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                h1 = await pg.locator("h1").count()
                ok = len(errors) == before and not BAD_TEXT.search(t) and over <= 2 and h1 >= 1 and len(t) > 300
                check(f"{name} at {width}px: loads, has a heading, fits the screen", ok, "" if ok else f"errors {len(errors) - before}, bad text {(BAD_TEXT.search(t) or [''])[0]!r}, sideways {over}px, h1 {h1}, {len(t)} characters")

        # links in the header, the footer and the homepage's body point at pages that exist
        pg = await new_page(); await pg.goto(base + "index.html"); await pg.wait_for_timeout(1500)
        hrefs = sorted(set(await pg.evaluate("[...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href')).filter(h => h && !/^(https?:|mailto:|tel:|#)/.test(h)).map(h => h.split('#')[0].split('?')[0]).filter(Boolean)")))
        missing = [h for h in hrefs if not (DOCS / h).exists()]
        check("homepage: every internal link points at a page that exists", not missing, f"{len(hrefs)} links" + (f"; missing {missing}" if missing else ""))

        # the homepage and Key findings show the same figures with JavaScript off
        for name in ("index.html", "findings.html"):
            on = await new_page(); await on.goto(base + name); await on.wait_for_timeout(2000)
            off = await new_page(js=False); await off.goto(base + name); await off.wait_for_timeout(800)
            grab = "[...document.querySelectorAll('[data-f]')].map(e => e.getAttribute('data-f') + '=' + e.textContent.trim())"
            a, b = await on.evaluate(grab) if True else [], None
            b = [f"{await e.get_attribute('data-f')}={(await e.text_content()).strip()}" for e in await off.locator("[data-f]").all()]
            check(f"{name}: the figures are the same with JavaScript off", a == b and len(a) > 5, f"{len(a)} figures" + ("" if a == b else f"; first difference: {next((x, y) for x, y in zip(a, b) if x != y) if len(a) == len(b) else (len(a), len(b))}"))

        # ------------------------------------------------------------------ the homepage: headline figures, the rural and metro bars, the ZIP search
        # Expectations are worked out here from findings.js and zip_county.json, not read back from the page's own script.
        h = await new_page(); await h.goto(base + "index.html"); await h.wait_for_timeout(1500)
        F = await h.evaluate("({ nat: FINDINGS.nat, rural: FINDINGS.rural })"); nm, me = F["rural"]["nonmetro"], F["rural"]["metro"]
        shown = dict(await h.evaluate("[...document.querySelectorAll('.hero-stats [data-f]')].map(e => [e.getAttribute('data-f'), e.textContent.trim()])"))
        want = {"people_z60_m": f"{int(F['nat']['people_z60'] / 1e4 + 0.5) / 100:.2f}", "z60": f"{F['nat']['z60']:.1f}", "nm_ratio": str(int((nm["n_z60"] / nm["p"]) / (me["n_z60"] / me["p"]) + 0.5)), "nm_z60_1": f"{nm['z60']:.1f}", "m_z60_1": f"{me['z60']:.1f}"}
        check("homepage: the headline figures are the ones in findings.js", all(shown.get(k) == v for k, v in want.items()), f"{len(want)} figures" + ("" if all(shown.get(k) == v for k, v in want.items()) else f"; shown {shown}, expected {want}"))
        px = await h.evaluate("[...document.querySelectorAll('.bars .bar-row')].map(r => [r.getAttribute('data-fv'), r.querySelector('.bar').getBoundingClientRect().width])")
        wpx = dict(px); track = await h.evaluate("document.querySelector('.bars .track').getBoundingClientRect().width")
        share = {k: 100 * wpx[k] / track for k in wpx} if track else {}
        check("homepage: the rural and metro bars are each filled to the group's share", len(px) == 2 and abs(share["v_nm"] - nm["z60"]) < 0.4 and abs(share["v_m"] - me["z60"]) < 0.4, f"rural {share.get('v_nm', 0):.1f}% of its track (data {nm['z60']}), metro {share.get('v_m', 0):.1f}% (data {me['z60']})")
        hoff = await new_page(js=False); await hoff.goto(base + "index.html"); await hoff.wait_for_timeout(600)
        bars = "[...document.querySelectorAll('[data-fv]')].map(e => e.getAttribute('data-fv') + '=' + e.style.getPropertyValue('--v').trim())"
        b_on = await h.evaluate(bars); b_off = [f"{await e.get_attribute('data-fv')}={(await e.get_attribute('style')).split('--v:')[1].strip()}" for e in await hoff.locator("[data-fv]").all()]
        check("homepage: the bars are the same length with JavaScript off", b_on == b_off and len(b_on) == 2, f"{b_on} / {b_off}" if b_on != b_off else f"{len(b_on)} lengths")
        # the figures are English on an English page, whatever language the browser asks for (with scripts off the page shows the English form)
        de = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="de-DE"); hde = await de.new_page(); await hde.goto(base + "index.html"); await hde.wait_for_timeout(1500)
        shown_de = dict(await hde.evaluate("[...document.querySelectorAll('[data-f]')].map(e => [e.getAttribute('data-f'), e.textContent.trim()])")); shown_en = dict(await h.evaluate("[...document.querySelectorAll('[data-f]')].map(e => [e.getAttribute('data-f'), e.textContent.trim()])"))
        check("homepage: a German browser is shown the same figures as an English one", shown_de == shown_en and shown_de.get("people_z60_m") == want["people_z60_m"], f"{shown_de.get('people_z60_m')} million, {shown_de.get('trials')} trials")
        await de.close()
        # the map in the hero is a link: its keyboard focus must be drawn where the card does not clip it
        await h.focus(".hero-map a"); await h.keyboard.press("Shift+Tab"); await h.keyboard.press("Tab")
        ring = await h.evaluate("(() => { const a = document.querySelector('.hero-map a'), c = getComputedStyle(a); return [document.activeElement === a, a.matches(':focus-visible'), c.outlineStyle, parseFloat(c.outlineWidth), parseFloat(c.outlineOffset)]; })()")
        check("homepage: the hero map link shows keyboard focus inside its card", ring[0] and ring[1] and ring[2] == "solid" and ring[3] >= 2 and ring[4] < 0, str(ring))
        # with scripts off the ZIP form carries nothing: the field has no name, so no ZIP code can reach an address
        fld = await hoff.evaluate("(() => { const f = document.getElementById('zipf'); return [f.getAttribute('action'), [...f.elements].filter(e => e.name).length]; })()") if False else [await hoff.get_attribute("#zipf", "action"), await hoff.locator("#zipf [name]").count()]
        check("homepage: with scripts off the ZIP form sends no ZIP code", fld[0] == "community.html" and fld[1] == 0, str(fld))
        # the ZIP search: a ZIP code with a leading zero opens its county on Your community; the ZIP code is never in an address or in a count
        zc = json.loads((DOCS / "zip_county.json").read_text()); zc_all = {zz for zs in zc.values() for zz in zs}; zhome, chome = next((zz, cf) for cf, zs in sorted(zc.items()) for zz in zs if zz.startswith("0"))
        hsent, hurls = [], []
        hctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        await hctx.add_init_script("try { localStorage.setItem('countUrl', 'https://count.test/event'); } catch (e) {}")

        async def hgrab(route):
            hsent.append(route.request.post_data or ""); await route.fulfill(status=204, headers={"access-control-allow-origin": "*"})
        await hctx.route(re.compile(r"count\.test"), hgrab); await hctx.route(re.compile(r"workers\.dev"), lambda r: r.abort())
        z1 = await hctx.new_page(); z1.on("pageerror", lambda e: errors.append(f"homepage ZIP search: {str(e)[:160]}")); z1.on("request", lambda r: hurls.append(r.url))
        await z1.goto(base + "index.html"); await z1.wait_for_timeout(800)
        for bad in ("1234", "abcde", ""):
            await z1.fill("#zip", bad); await z1.press("#zip", "Enter"); await z1.wait_for_timeout(300)
            check(f"homepage ZIP search: {bad!r} is refused with a message", z1.url.endswith("index.html") and "five-digit" in await z1.inner_text("#zip-msg") and await z1.get_attribute("#zip", "aria-invalid") == "true")
        await z1.fill("#zip", "00000"); await z1.click("#zipb"); await z1.wait_for_timeout(1500)
        check("homepage ZIP search: a ZIP code that matches no county stays on the page with a message", z1.url.endswith("index.html") and "No county found" in await z1.inner_text("#zip-msg"))
        for zz, word in (("96799", "territory"), ("00901", "territory"), ("96950", "territory"), ("09012", "military"), ("96201", "military"), ("34002", "military")):
            await z1.fill("#zip", zz); await z1.press("#zip", "Enter"); await z1.wait_for_timeout(500)
            check(f"homepage ZIP search: {zz} is named as a {word} ZIP code", zz not in zc_all and z1.url.endswith("index.html") and word in await z1.inner_text("#zip-msg"), (await z1.inner_text("#zip-msg"))[:70])
        await z1.fill("#zip", "  " + zhome + "-1234 "); check("homepage ZIP search: a ZIP+4 with spaces around it fits the field", (await z1.input_value("#zip")).strip() == zhome + "-1234")
        # the ZIP file does not arrive: the visitor is told so, and the ZIP code is not marked as wrong
        zf = await hctx.new_page(); await zf.route(re.compile(r"zip_county\.json"), lambda r: r.abort()); await zf.goto(base + "index.html"); await zf.wait_for_timeout(600)
        await zf.fill("#zip", zhome); await zf.press("#zip", "Enter"); await zf.wait_for_timeout(900)
        check("homepage ZIP search: a failed load says so and does not mark the ZIP code as wrong", "could not be loaded" in await zf.inner_text("#zip-msg") and await zf.get_attribute("#zip", "aria-invalid") is None and zf.url.endswith("index.html"))
        await zf.close()
        await z1.fill("#zip", zhome); await z1.press("#zip", "Enter"); await z1.wait_for_url(re.compile(r"community\.html"), timeout=30000); await z1.wait_for_timeout(1800)
        cname = await z1.evaluate(f"(EXPLORE.county('{chome}') || {{}}).n || ''")
        check("homepage ZIP search: a ZIP code with a leading zero opens its county on Your community", z1.url.endswith(f"community.html?c={chome}") and bool(cname) and cname in await z1.inner_text("#out"), f"{zhome} to {chome} ({cname})")
        check("homepage ZIP search: the ZIP code is never in an address or in a count", zhome != chome and all(zhome not in u for u in hurls) and all(zhome not in x and '"zip"' not in x for x in hsent) and any('"place":"' + chome + '"' in x for x in hsent), f"{len(hurls)} requests, {len(hsent)} counts read")
        # Your community leads with the same measure as the homepage and the map: residents with no trial within reach. Expected figures come
        # from the data API's county file, not from the page's script. The fewer-than-20 share follows as a second figure.
        crow = next(c for c in json.loads((DOCS / "api" / "all_counties.json").read_text()) if c["id"] == chome)
        lead = await z1.evaluate("(() => { const li = document.querySelector('#out .facts li'); return [li.querySelector('.num').textContent.trim(), li.querySelector('.text').textContent]; })()")
        l20_said = (f"{crow['pct_lt20_trials_within_60rdmi']:.1f}% (" in lead[1] and "have fewer than 20" in lead[1]) if crow["people_lt20_trials_within_60rdmi"] else "No one here has fewer than 20" in lead[1]
        check("Your community: a county leads with the share of residents with no trial within reach", lead[0] == f"{crow['pct_zero_trials_within_60rdmi']:.1f}%" and "no recruiting cancer treatment trial within 60 road-miles" in lead[1] and l20_said, f"{lead[0]} for {cname}; {lead[1][:90]}")
        some = next(c for c in json.loads((DOCS / "api" / "all_counties.json").read_text()) if 1 < c["pct_zero_trials_within_60rdmi"] < 99 and c["people_zero_trials_within_60rdmi"] > 1000)   # a county where some residents, not all, have no trial
        zs = await hctx.new_page(); await zs.goto(base + f"community.html?c={some['id']}"); await zs.wait_for_selector("#out .facts li", timeout=30000)
        lead2 = await zs.evaluate("(() => { const li = document.querySelector('#out .facts li'); return [li.querySelector('.num').textContent.trim(), li.querySelector('.text').textContent]; })()")
        check("Your community: the lead gives the share and the number of residents with no trial within reach", lead2[0] == f"{some['pct_zero_trials_within_60rdmi']:.1f}%" and f"{some['people_zero_trials_within_60rdmi']:,} people" in lead2[1] and f"{some['pct_lt20_trials_within_60rdmi']:.1f}% (" in lead2[1], f"{some['name']}: {lead2[0]}; {lead2[1][:110]}")
        await zs.close()
        check("Your community: the map link opens the map on the same measure", "lt=1" in (await z1.get_attribute("#out .btns a.primary", "href") or ""))
        await z1.goto(base + f"act.html?c={chome}"); await z1.wait_for_selector("#findings-body .facts li", timeout=30000)
        check("What could help: a county leads with the same figure", (await z1.inner_text("#findings-body .facts li .num")).strip() == lead[0])
        # an older link with a ZIP code in its address: the county opens, and the ZIP code is taken out of the address
        await z1.goto(base + f"community.html?zip={zhome}"); await z1.wait_for_timeout(2500)
        check("Your community: a ZIP code in the address is replaced by its county", z1.url.endswith(f"community.html?c={chome}") and cname in await z1.inner_text("#out"), z1.url.rsplit("/", 1)[-1])
        await hctx.close()

        # ------------------------------------------------------------------ the question box: a follow-up typed into the answer card
        # The question box's server is played here (two steps: one lookup the page runs itself, then an answer about its result), so the
        # check reads exactly what the page sends with a follow-up and what the card shows. No model is called. Words in a question
        # steer the played server: "father" the fixed scope text, "fail" a server error, "limit" a rate-limit reply, "slow" a late answer.
        asked = []

        async def play(route):
            if route.request.method != "POST": return await route.fulfill(status=204, headers={"access-control-allow-origin": "*", "access-control-allow-headers": "content-type"})
            b = json.loads(route.request.post_data or "{}"); turns = b.get("turns") or []; q = b.get("q", ""); cors = {"access-control-allow-origin": "*"}
            if not turns: asked.append(b)
            if "slow" in q and not turns: await asyncio.sleep(2.5)
            if "fail" in q: return await route.fulfill(status=502, content_type="application/json", headers=cors, body=json.dumps({"error": "The model did not answer.", "detail": "played failure"}))
            if "limit" in q: return await route.fulfill(status=429, content_type="application/json", headers=cors, body=json.dumps({"error": "Too many questions from this address in a minute.", "retry_after_s": 4}))
            if re.search(r"father", q): body = {"v": 3, "kind": "answer", "step": 1, "assistant": [], "sig": "x", "answer": {"answer": SCOPE, "answerable": "no", "not_in_data": ["Eligibility is not in the data."]}, "verification": {"ok": True, "issues": []}, "model": "played"}
            elif not turns:
                where = [{"field": "state", "op": "=", "value": "TX"}, {"field": "oncologists.count", "op": ">", "value": 0}, {"field": "trials_listed_here", "op": "=", "value": 0}] + ([{"field": "metro", "op": "=", "value": False}] if "rural" in q else [])
                call = {"id": f"toolu_{len(asked)}", "name": "query", "input": {"table": "counties", "where": where, "order_by": [{"field": "pop55", "dir": "desc"}], "limit": 50}}   # a new id for every question, as the real server gives
                body = {"v": 3, "kind": "tools", "step": 1, "assistant": [{"type": "tool_use", **call}], "sig": "x", "calls": [call]}
            else:
                res = turns[-1]["results"][0]; n = json.loads(res["content"]).get("count"); cid = res["tool_use_id"]
                body = {"v": 3, "kind": "answer", "step": 2, "assistant": [], "sig": "x", "model": "played", "verification": {"ok": True, "issues": []},
                        "answer": {"answer": f"{n} Texas counties match.", "answerable": "yes", "interpretation": "Counties in Texas with oncologists and no recruiting trial" + (" that are rural." if "rural" in q else "."),
                                   "map": {"unit": "county", "layer": "onc", "state": "TX", "highlight": {"from_call": cid}, "highlight_label": "Matching counties"}, "table": {"from_call": cid}, "sources": ["counties"], "follow_ups": ["Which of them are rural?"]}}
            await route.fulfill(status=200, content_type="application/json", headers=cors, body=json.dumps(body))

        async def ask_context(width, height):
            c_ = await browser.new_context(viewport={"width": width, "height": height})
            await c_.add_init_script("try { localStorage.setItem('askUrl', 'https://ask.test/ask'); } catch (e) {}")
            await c_.route(re.compile(r"ask\.test"), play); await c_.route(re.compile(r"workers\.dev"), lambda r: r.abort()); return c_
        fctx = await ask_context(1440, 900)
        fq = await fctx.new_page(); fq.on("pageerror", lambda e: errors.append(f"follow-up: {str(e)[:160]}"))
        Q1, Q2, Q3 = "Which Texas counties have oncologists but no trials?", "Which of those are rural?", "How many is that?"
        ON_CARD = "(q => { const c = document.querySelector('#ask-card:not(.busy):not(.err)'); return !!c && c.querySelector('.ask-q').textContent === q; })"
        MAPREADY_ASK = "window.DATA && window.ASK && document.querySelectorAll('#map path').length > 3000"

        async def answered(q, pg=None): pg = pg or fq; await pg.wait_for_function(ON_CARD + f"({json.dumps(q)})", timeout=90000); await pg.wait_for_timeout(400)

        async def follow(q, key="Enter"):
            await fq.fill("#ask-fui", q)
            if key: await fq.press("#ask-fui", key)
        sent = lambda: (len(asked[-1].get("prior") or []), (asked[-1].get("client") or {}).get("follow"))
        on_card = lambda: fq.evaluate("(() => { const c = document.getElementById('ask-card'); return c ? { cls: c.className, q: (c.querySelector('.ask-q') || {}).textContent || '', prev: !!c.querySelector('.ask-prev'), field: !!c.querySelector('#ask-fui'), thread: c.querySelectorAll('.ask-thread li').length } : null; })()")
        await fq.goto(base + "map.html"); await fq.wait_for_function(MAPREADY_ASK, timeout=60000)
        SCOPE = await fq.evaluate("import('./ask/catalog.js').then(m => m.SCOPE_TEXT)")
        await fq.evaluate(f"ASK.run({json.dumps(Q1)})"); await answered(Q1)
        n1 = await fq.evaluate("window.__askState.table.count")
        box = await fq.evaluate("(() => { const f = document.getElementById('ask-fuf'), r = f.getBoundingClientRect(); return { label: (document.querySelector('label[for=ask-fui]') || {}).textContent || '', button: !!f.querySelector('button[type=submit]'), top: r.top, bottom: r.bottom, vh: innerHeight, thread: !!document.querySelector('#ask-card .ask-thread'), top_box: document.getElementById('q').value }; })()")
        check("follow-up: the answer card ends with a labelled follow-up field, in view without scrolling", box["label"].startswith("Ask a follow-up") and box["button"] and 0 < box["top"] and box["bottom"] <= box["vh"] + 1 and not box["thread"], f"field at {box['top']:.0f} to {box['bottom']:.0f} px of {box['vh']}")
        await follow("ab"); await fq.wait_for_timeout(300)
        check("follow-up: a one-word scrap is not sent and the field says why", len(asked) == 1 and "few words" in await fq.inner_text("#ask-fuf-msg") and await fq.get_attribute("#ask-fui", "aria-invalid") == "true")
        await follow("Which of those", "Escape"); await fq.wait_for_timeout(300); st = await on_card()
        check("follow-up: Escape while typing keeps the answer and what was typed", bool(st) and st["q"] == Q1 and await fq.input_value("#ask-fui") == "Which of those")
        await follow(Q2); await answered(Q2)
        b2 = asked[-1]; pr = b2.get("prior") or []
        check("follow-up: a typed follow-up is sent with the answer before it, how that was read and the lookup behind it", b2.get("q") == Q2 and len(pr) == 1 and pr[0].get("q") == Q1 and pr[0].get("answer") == f"{n1} Texas counties match." and "Read as: Counties in Texas with oncologists" in pr[0].get("how", "") and '"oncologists.count"' in pr[0].get("how", "") and f"Result: {n1} counties" in pr[0].get("how", "") and (b2.get("client") or {}).get("follow") == 1, json.dumps(pr)[:200])
        th = await fq.evaluate("(() => { const t = document.querySelector('#ask-card .ask-thread'); return t ? { summary: t.querySelector('summary').textContent, items: t.querySelectorAll('li').length, kick: document.querySelector('#ask-card .ask-kick').textContent } : null; })()")
        n2 = await fq.evaluate("window.__askState.table.count")
        check("follow-up: its card says which question it follows, and the map and table are the follow-up's own", bool(th) and Q1 in th["summary"] and th["items"] == 1 and "follow-up" in th["kick"] and 0 < n2 < n1, f"{n1} counties, then {n2} rural")
        check("follow-up: the map's own box keeps the question that was asked through it", await fq.input_value("#q") == box["top_box"] == Q1)
        # every control in the card can take keyboard focus without ending up under the field
        COVERED = """(async () => { const card = document.getElementById('ask-card'), inClosed = e => { const d = e.closest('details:not([open])'); return !!d && !e.closest('summary'); };
          const stops = [...card.querySelectorAll('a[href], button, input, summary, [tabindex="0"]')].filter(e => e.offsetParent !== null && !e.closest('#ask-fuf') && !inClosed(e)); const bad = [];
          for (const e of stops) { e.focus(); await new Promise(r => setTimeout(r, 120)); const r = e.getBoundingClientRect(), f = document.getElementById('ask-fuf').getBoundingClientRect(); if (r.bottom > f.top + 1 && r.top < f.bottom) bad.push((e.textContent || e.id || e.tagName).trim().slice(0, 24)); }
          return [stops.length, bad]; })()"""
        covered = await fq.evaluate(COVERED)
        check("follow-up: no control that takes keyboard focus is left under the field", covered[0] > 10 and not covered[1], f"{covered[0]} controls" + (f"; covered: {covered[1][:6]}" if covered[1] else ""))
        await fq.reload(); await fq.wait_for_function(MAPREADY_ASK + " && document.querySelector('#ask-card .ask-q')", timeout=60000); await fq.wait_for_timeout(1200)
        await fq.fill("#ask-fui", Q3); await fq.click("#ask-fuf button[type=submit]"); await answered(Q3)
        check("follow-up: after a reload the conversation continues from the answer on screen", [p_.get("q") for p_ in asked[-1].get("prior") or []] == [Q1, Q2] and await fq.locator("#ask-card .ask-thread li").count() == 2)
        await fq.go_back(); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000); await fq.wait_for_timeout(600)
        await follow("Which trial should my father join?"); await fq.wait_for_selector("#ask-card.plain", timeout=30000)
        plain = await fq.evaluate("({ field: !!document.getElementById('ask-fui'), back: !!document.querySelector('#ask-card .ask-prev'), text: document.querySelector('#ask-card .ask-a').textContent })")
        check("follow-up: Back returns to the earlier answer, and a follow-up from there leaves out what came after it", [p_.get("q") for p_ in asked[-1].get("prior") or []] == [Q1, Q2])
        check("follow-up: a question about a person's care gets the fixed scope text, no follow-up field, and a way back to the answer", plain["text"].strip() == SCOPE.strip() and not plain["field"] and plain["back"])
        # the way back still works after the map has been used: a layer change rewrites the history entry
        await fq.evaluate("document.querySelector('button[data-m=\"short\"]').click()"); await fq.wait_for_timeout(900)
        await fq.click("#ask-card .ask-prev"); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000); st = await on_card()
        check("follow-up: 'Back to the previous answer' works after the map's layer was changed, and focus goes to the answer", st["q"] == Q2 and st["field"] and await fq.evaluate("document.activeElement && document.activeElement.id") == "ask-card" and await fq.evaluate("!!(history.state && history.state.ask && history.state.ask.q)"))
        await fq.click("#ask-card .ask-reset"); await fq.wait_for_timeout(600)
        await follow("fail this one please"); await fq.wait_for_selector("#ask-card.err", timeout=30000); st = await on_card()
        ok_err = st["prev"] and st["thread"] == 2; await fq.click("#ask-card .ask-prev"); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000)
        check("follow-up: a failed follow-up after 'Reset map' still offers the way back, and it works", ok_err and (await on_card())["q"] == Q2)
        await follow("limit reached now"); await fq.wait_for_selector("#ask-card.err", timeout=30000); await fq.click("#ask-card .ask-prev"); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000)
        n_before = len(asked); await follow("And in the rural ones?"); await fq.wait_for_selector("#ask-card.err", timeout=10000); st = await on_card()
        check("follow-up: asked again during a rate-limit wait, the card says to wait and keeps the way back", len(asked) == n_before and st["prev"] and st["thread"] == 2 and "wait" in (await fq.inner_text("#ask-card .ask-a")).lower())
        await fq.click("#ask-card .ask-prev"); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000); await fq.wait_for_timeout(4300)   # the wait the played server asked for
        # a running follow-up: closing it, or going Back, returns to an answer and the late reply changes nothing
        await follow("slow rural question"); await fq.wait_for_selector("#ask-card.busy", timeout=5000); await fq.click("#ask-card .ask-x"); await fq.wait_for_timeout(300); st = await on_card()
        ok_close = bool(st) and st["q"] == Q2 and st["field"]; await fq.wait_for_timeout(3500); st = await on_card()
        check("follow-up: closing a follow-up while it runs returns to the answer it followed, and the late reply is dropped", ok_close and st["q"] == Q2 and "busy" not in st["cls"])
        await follow("slow rural question two"); await fq.wait_for_selector("#ask-card.busy", timeout=5000); await fq.go_back(); await fq.wait_for_timeout(3800); st = await on_card()
        check("follow-up: Back while a follow-up runs drops it", bool(st) and "busy" not in st["cls"] and st["q"] in (Q1, Q2), st and st["q"])
        if st["q"] != Q2: await fq.go_forward(); await fq.wait_for_function(ON_CARD + f"({json.dumps(Q2)})", timeout=20000)
        await fq.click("#ask-card .ask-fuq"); await answered("Which of them are rural?")
        check("follow-up: a suggested follow-up is asked in the same conversation", sent() == (2, 1))
        # the map's own box, an "Or ask" link and an example start a new conversation
        await fq.evaluate("document.getElementById('q').focus()"); await fq.fill("#q", "How many Texas counties have oncologists but no trials at all?"); await fq.press("#q", "Enter"); await answered("How many Texas counties have oncologists but no trials at all?")
        check("follow-up: a question typed into the map's own box starts a new conversation", sent() == (0, None) and (await on_card())["thread"] == 0 and "follow-up" not in await fq.inner_text("#ask-card .ask-kick"))
        await follow(Q2); await answered(Q2)
        await fq.click("#ask-card .ask-new"); await fq.wait_for_timeout(400)
        gone = await fq.evaluate("({ card: !!document.getElementById('ask-card'), box: document.getElementById('q').value, focus: document.activeElement && document.activeElement.id, state: !!(history.state && history.state.ask) })")
        check("follow-up: 'Start a new question' closes the answer, empties the box and puts the cursor in it", not gone["card"] and gone["box"] == "" and gone["focus"] == "q" and not gone["state"], json.dumps(gone))
        await fq.evaluate(f"ASK.run({json.dumps(Q1)})"); await answered(Q1)
        check("follow-up: the question after 'Start a new question' is asked alone", sent() == (0, None) and (await on_card())["thread"] == 0)
        await fq.click("#ask-card .ask-x"); await fq.wait_for_timeout(300); await fq.evaluate(f"ASK.run({json.dumps(Q3)})"); await answered(Q3)
        check("follow-up: closing the answer ends the conversation", sent() == (0, None))
        await fctx.close()
        pctx = await ask_context(390, 844)
        fp = await pctx.new_page(); fp.on("pageerror", lambda e: errors.append(f"follow-up (phone): {str(e)[:160]}"))
        await fp.goto(base + "map.html"); await fp.wait_for_function(MAPREADY_ASK, timeout=60000)
        await fp.evaluate(f"ASK.run({json.dumps(Q1)})"); await answered(Q1, fp); await fp.wait_for_timeout(1100)
        ph = await fp.evaluate("(() => { const i = document.getElementById('ask-fui').getBoundingClientRect(), b = document.querySelector('#ask-fuf button').getBoundingClientRect(); return { over: document.documentElement.scrollWidth - document.documentElement.clientWidth, ih: i.height, bh: b.height, right: b.right, vw: innerWidth, fs: parseFloat(getComputedStyle(document.getElementById('ask-fui')).fontSize) }; })()")
        check("follow-up: on a phone the field fits the screen, is large enough to tap and does not zoom the page when focused", ph["over"] <= 2 and ph["ih"] >= 40 and ph["bh"] >= 40 and ph["right"] <= ph["vw"] and ph["fs"] >= 16, json.dumps(ph))
        covered = await fp.evaluate(COVERED)
        check("follow-up: on a phone no control that takes keyboard focus is left under the field", covered[0] > 10 and not covered[1], f"{covered[0]} controls" + (f"; covered: {covered[1][:6]}" if covered[1] else ""))
        await pctx.close()
        sctx = await ask_context(390, 540)   # a short phone: the field waits at the end of the card, so a new answer is not hidden behind it
        fs_ = await sctx.new_page(); await fs_.goto(base + "map.html"); await fs_.wait_for_function(MAPREADY_ASK, timeout=60000)
        await fs_.evaluate(f"ASK.run({json.dumps(Q1)})"); await answered(Q1, fs_)
        check("follow-up: on a short screen the field is not pinned over the answer", await fs_.evaluate("getComputedStyle(document.getElementById('ask-fuf')).position") == "static")
        await sctx.close()

        # ------------------------------------------------------------------ use counts: what the pages send to the site's helper
        # A local copy sends nothing unless localStorage countUrl is set. Here it points at an address this check intercepts, so the
        # test reads exactly what a page would send: the ZIP finder must send the county and never the ZIP code or the age.
        sent = []
        cctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        await cctx.add_init_script("try { localStorage.setItem('countUrl', 'https://count.test/event'); } catch (e) {}")

        async def grab(route):
            sent.append(route.request.post_data or ""); await route.fulfill(status=204, headers={"access-control-allow-origin": "*"})
        await cctx.route(re.compile(r"count\.test"), grab); await cctx.route(re.compile(r"workers\.dev"), lambda r: r.abort())
        c = await cctx.new_page(); c.on("pageerror", lambda e: errors.append(f"use counts: {str(e)[:160]}"))
        events = lambda: [json.loads(x) for x in sent if x]
        await c.goto(base + "find.html"); await c.wait_for_function("window.__findReady", timeout=60000)
        county = await c.evaluate(f"String(FIND.zcta['{z}'][2])")
        await c.locator("details.more summary").click()   # age and the search words are under "More options" on the patient page
        await c.fill("#zip", z); await c.fill("#age", "63"); await c.click("#go"); await c.wait_for_selector(".card", timeout=60000); await c.wait_for_timeout(800)
        fs = [e for e in events() if e.get("name") == "finder_search"]
        check("use counts: opening a page is counted once, by page name", [e["props"].get("page") for e in events() if e.get("name") == "page"] == ["find"])
        check("use counts: a ZIP search is counted by county, distance and cancer type", len(fs) == 1 and fs[0]["props"].get("county") == county and fs[0]["props"].get("radius") == 60 and set(fs[0]["props"]) <= {"page", "county", "state", "radius", "type"}, json.dumps(fs[:1])[:160])
        await c.fill("#q", f"{nct} xqzvjkw {z}"); await c.click("#go"); await c.wait_for_timeout(1500)
        fs = [e for e in events() if e.get("name") == "finder_search"]
        check("use counts: a search word is sent only when it matches the trial list", len(fs) == 2 and fs[1]["props"].get("words") == nct.lower(), json.dumps(fs[1:2])[:200])
        check("use counts: the ZIP code and the age are never sent", z != county and all(z not in x and '"age"' not in x and '"zip"' not in x and '"q"' not in x for x in sent), f"{len(sent)} posts read")
        await c.fill("#q", nct); await c.click("#go"); await c.wait_for_selector(".card", timeout=60000); await c.wait_for_timeout(500)   # one result again, so there is a study link to follow
        await c.evaluate("(() => { const a = document.querySelector(\".card a[href*='clinicaltrials.gov']\"); a.addEventListener('click', e => e.preventDefault()); a.click(); })()"); await c.wait_for_timeout(500)
        ob = [e for e in events() if e.get("name") == "outbound"]
        check("use counts: a link to a study record is counted by its host and study number, with the search's county", len(ob) == 1 and ob[0]["props"].get("to") == "clinicaltrials.gov" and re.fullmatch(r"NCT\d{8}", ob[0]["props"].get("nct", "")) is not None and ob[0]["props"].get("county") == county, json.dumps(ob[:1])[:200])
        sent.clear(); await c.goto(base + "map.html?lt=1"); await c.wait_for_function("window.DATA && document.querySelectorAll('#map path').length > 3000", timeout=60000); await c.wait_for_timeout(2000)
        await c.evaluate("(() => { const s = document.getElementById('f-type'); s.value = 'breast'; s.dispatchEvent(new Event('change', { bubbles: true })); })()"); await c.wait_for_timeout(2500)
        mv = [e["props"] for e in events() if e.get("name") == "map_view"]
        check("use counts: a change of map view is counted with its layer, unit and filter", any(v.get("type") == "breast" and v.get("unit") == "county" and v.get("place_kind") == "us" and v.get("layer") for v in mv), json.dumps(mv[-1:])[:160])
        check("use counts: every post is small and carries only a name and short fields", all(len(x) < 600 and set(json.loads(x)) == {"v", "name", "props"} for x in sent if x), f"{len(sent)} posts")
        await cctx.close()

        # ------------------------------------------------------------------ who lives here (race, ethnicity and income of residents 55+)
        # Every expectation is read from the page's own demographics.js, so a new Census release cannot make these fail by moving a number.
        w = await new_page(1440, 1000); MAPREADY = "window.DATA && document.querySelectorAll('#map path').length > 3000"
        await w.goto(base + "map.html"); await w.wait_for_function(MAPREADY, timeout=60000); await w.wait_for_timeout(1200)
        DEMO = await w.evaluate("window.DEMO || null"); check("who lives here: the map loads demographics.js", bool(DEMO and DEMO.get("c") and DEMO.get("nat")))
        if DEMO:
            GK = [g[0] for g in DEMO["meta"]["groups"]]; money = lambda v: f"${v:,}"
            def figs(rec): return [x for i in range(len(GK)) if rec["g"][2 * i] is not None for x in (f"{rec['g'][2 * i]:,}", f"{rec['g'][2 * i + 1]:.1f}%")]
            async def who_text(pg):
                await pg.evaluate("document.querySelectorAll('details.more-figs').forEach(d => d.open = true)"); await pg.wait_for_timeout(300)
                h = pg.locator("details.more-figs h3", has_text="Who lives here").first
                if not await h.count(): return ""
                await h.click(); await pg.wait_for_timeout(300); return await h.locator("xpath=..").inner_text()
            ck = "48201" if "48201" in DEMO["c"] else sorted(DEMO["c"])[0]; rec = DEMO["c"][ck]
            await w.goto(base + f"map.html?c={ck}"); await w.wait_for_function(MAPREADY, timeout=60000); await w.wait_for_timeout(1500); t = await who_text(w)
            check("who lives here: a county's panel shows each group's people and share from the data file", bool(t) and all(x in t for x in figs(rec)), f"{len(figs(rec)) // 2} groups")
            check("who lives here: a county's panel shows its median household income beside the state's and the nation's", rec["inc"] is None or (money(rec["inc"]) in t and money(DEMO["nat"]["inc"]) in t))
            check("who lives here: a county's panel has no access-by-group table", "Access by group" not in t)
            few = [g[1] for i, g in enumerate(DEMO["meta"]["groups"]) if rec["g"][2 * i] is None]
            check("who lives here: a group too small to estimate is named, not shown as zero", not few or ("Too few residents to estimate reliably" in t and all(n in t for n in few)), ", ".join(few)[:80])
            dk = "4815" if "4815" in DEMO["d"] else sorted(DEMO["d"])[0]; rec = DEMO["d"][dk]
            await w.goto(base + f"map.html?d={dk}"); await w.wait_for_function(MAPREADY, timeout=60000); await w.wait_for_timeout(1500); t = await who_text(w)
            rows = [r for r in rec["a"] if r]; n_rows = await w.locator("details.more-figs [data-who-access] tbody tr").count()
            check("who lives here: a district's panel shows access by group, one row per group with a reliable figure", "Access by group" in t and n_rows == len(rows) and all(f"{r[0]:.1f}%" in t and f"{r[1]:,}" in t for r in rows), f"{n_rows} rows")
            check("who lives here: the panel says the figures are about who lives near trials, not who enrolls", "not who enrolls" in t and not BAD_TEXT.search(t))
            # the map layers
            await w.goto(base + "map.html?m=acs&acs=hispanic"); await w.wait_for_function(MAPREADY, timeout=60000); await w.wait_for_timeout(1500)
            lg = await w.inner_text("#legend"); st = await w.locator("#pane .stat.on-map").first.inner_text(); shown = sum(1 for k in DEMO["c"] if DEMO["c"][k]["g"][1] is not None)
            check("who lives here: the map can be shaded by a group's share, with the unreliable counties marked", "Hispanic or Latino" in lg and "too few to estimate" in lg and f"{DEMO['nat']['g'][1]:.1f}" in st, f"{shown:,} counties with a figure")
            await w.goto(base + "map.html?u=state&m=gacs&acs=hhinc"); await w.wait_for_function(MAPREADY, timeout=60000); await w.wait_for_timeout(1500)
            lg = await w.inner_text("#legend"); st = await w.locator("#pane .stat.on-map").first.inner_text()
            check("who lives here: the map can be shaded by median household income, in dollars", "Median household income" in lg and "$" in lg and "%" not in lg.split("NCI")[0].replace("($)", "") and money(DEMO["nat"]["inc"]) in st, lg[:90].replace("\n", " "))
            check("who lives here: the layer menu offers income and the six groups", await w.locator("#acs-var option").count() == 6 + len(GK))
            # Your community
            await w.goto(base + f"community.html?d={dk}"); await w.wait_for_selector("#who", timeout=30000); t = await w.inner_text("#who")
            check("who lives here: Your community shows the same block for a district", all(x in t for x in figs(rec)) and money(rec["inc"]) in t and "Access by group" in t and not BAD_TEXT.search(t))
            ph = await new_page(390, 800); await ph.goto(base + f"community.html?d={dk}"); await ph.wait_for_selector("#who", timeout=30000)
            check("who lives here: the block fits a phone without sideways scrolling", await ph.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
            # Key findings
            await w.goto(base + "findings.html"); await w.wait_for_timeout(1200); FR = await w.evaluate("(window.FINDINGS.demo || {}).rows || []")
            bars = await w.locator("#svg-groups path[fill]").count(); t = await w.inner_text("#groups")
            top = max((r for r in FR if r["k"] != "all" and not r["k"].startswith("income_")), key=lambda r: r["z60"], default=None)
            check("who lives here: Key findings draws one bar per group and names the group with the least access", bool(top) and bars == sum(1 for r in FR if r["z60"] > 0) and top["label"] in t and f"{top['z60']:.1f}" in t, f"{bars} bars")
            await w.locator("#chart-groups details.tbl summary").click(); tt = await w.inner_text("#tbl-groups")
            check("who lives here: the chart's table view carries every row and all three measures", all(r["label"] in tt and f"{r['med']:,}" in tt and f"{r['g60n']:.1f}%" in tt for r in FR), f"{len(FR)} rows")
            await w.goto(base + "methods.html#m-demographics"); await w.wait_for_timeout(800)
            check("who lives here: Methods explains the source, the categories and the reliability rule", await w.locator("#m-demographics").count() == 1 and "coefficient of variation" in await w.inner_text("#m-demographics"))

        # ------------------------------------------------------------------ the patient page: three questions, trials for every adult age, help links
        # The expected lists are recounted here from data.js and find_data.js (straight-line miles x the page's factor, the trial's age range).
        pp = await new_page(1280, 900); await pp.goto(base + "find.html"); await pp.wait_for_function("window.__findReady", timeout=60000)
        qs = [" ".join(x.split()) for x in await pp.locator("form.f label.q > span:first-child").all_text_contents()]
        check("patient page: three questions (cancer type, ZIP code, distance) and one button", [re.sub(r"^\d\s*", "", q) for q in qs] == ["What kind of cancer?", "Your ZIP code", "How far can you travel?"] and (await pp.inner_text("#go")).strip() == "Show trials", " | ".join(qs))
        check("patient page: age, drug or gene, phase and sponsor are under More options, closed until asked for", not await pp.evaluate("document.querySelector('details.more').open") and not await pp.locator("#age").is_visible() and not await pp.locator("#q").is_visible())
        FX = await pp.evaluate("(() => { const X = FIND.extra; if (!X) return null; return { n: X.T.id.length, ids: X.T.id, amin: X.T.amin, amax: X.T.amax, pts: X.pts, at: X.at.map(e => [e[0], e[4], e[6]]), nb: DATA.T.id.length - X.T.id.length, bmin: DATA.T.amin.slice(0, DATA.T.id.length - X.T.id.length), bmax: DATA.T.amax.slice(0, DATA.T.id.length - X.T.id.length), SP: DATA.SP.slice(0, FIND.sp.length - X.pts.length).map((a, s) => a.filter(j => j < DATA.T.id.length - X.T.id.length)), sp: FIND.sp, rf: FIND.meta.road_factor, zcta: null }; })()")
        check("patient page: the trials for adults under 55 are loaded", bool(FX and FX["n"] > 0), f"{FX['n'] if FX else 0} added to {FX['nb'] if FX else '?'}")
        if FX and FX["n"]:
            import math as _m
            def _mi(a, b): r = _m.radians; h = _m.sin(r(b[0] - a[0]) / 2) ** 2 + _m.cos(r(a[0])) * _m.cos(r(b[0])) * _m.sin(r(b[1] - a[1]) / 2) ** 2; return 2 * 3958.8 * _m.asin(_m.sqrt(h))
            nb = FX["nb"]; amin = FX["bmin"] + FX["amin"]; amax = FX["bmax"] + FX["amax"]; at = [set(a) for a in FX["SP"]] + [set() for _ in FX["pts"]]
            for s_, z_, ks in FX["at"]: at[s_] |= {nb + k for k in ks}
            def expect(center, radius, age): return {j for s_, pt in enumerate(FX["sp"]) if _m.floor(_mi(center, pt) * FX["rf"] + 0.5) <= radius for j in at[s_] if (amin[j] is None or amin[j] <= age) and (amax[j] is None or amax[j] >= age)}
            # a ZIP code where an added trial recruits, searched at an age that only an added trial's range can decide
            ez = next((z_ for s_, z_, ks in FX["at"] if z_), None); zc = await pp.evaluate(f"FIND.zcta['{ez}'] || null") if ez else None
            if zc:
                for age in (20, 34, 60):
                    await pp.goto(base + f"find.html?zip={ez}&mi=30&age={age}"); await pp.wait_for_function("window.__findReady", timeout=60000); await pp.wait_for_timeout(1500)
                    t = await pp.inner_text("#out"); mm = re.search(r"([\d,]+) recruiting", t); shown = int(mm.group(1).replace(",", "")) if mm else 0; e = expect(zc, 30, age); added = len([j for j in e if j >= nb])
                    check(f"patient page: at age {age} the list is every trial open at that age within reach, recounted from the data", shown == len(e) and (added == 0) == (age >= 55) and "only covers trials open to at least one patient aged 55" not in t, f"ZIP {ez}: {shown} shown, {len(e)} expected, {added} of them for adults under 55")
                    if age == 20:
                        ids_on = set(re.findall(r"NCT\d{8}", t)); check("patient page: a trial for younger adults is on the list with its age range and its site", bool(ids_on & set(FX["ids"])) and bool(re.search(r"ages (any|[\d.]+)–\d", t)), f"{len(ids_on & set(FX['ids']))} of the first {len(ids_on)} cards")
                check("patient page: an age came with the link, so More options is open and shows it", await pp.evaluate("document.querySelector('details.more').open") and await pp.input_value("#age") == "60")
        await pp.goto(base + "find.html"); await pp.wait_for_function("window.__findReady", timeout=60000)
        await pp.select_option("#type", "breast"); await pp.fill("#zip", z); await pp.click("#go"); await pp.wait_for_selector("#help:not([hidden])", timeout=30000); ht = await pp.inner_text("#help")
        check("patient page: People who can help follows the results, with the national helplines and the stated rule", "1-800-422-6237" in ht and "ACS ACTS" in ht and "not endorsements" in ht and "Blood Cancer United" not in ht)
        first = pp.locator("#help-list li").first
        check("patient page: the group for the chosen cancer type is listed first, with its phone number as a link", await first.get_attribute("data-help") == "type" and "Susan G. Komen" in await first.inner_text() and await first.locator('a[href="tel:1-877-465-6636"]').count() == 1 and await pp.locator('#help-list li[data-help="type"]').count() == 1, (await first.inner_text())[:80])
        await pp.select_option("#type", "lymphoma"); await pp.click("#go"); await pp.wait_for_timeout(800); hl = [x.strip().split("\n")[0] for x in await pp.locator("#help-list li").all_inner_texts()]
        check("patient page: lymphoma lists its own group first and the blood-cancer navigator second", len(hl) > 1 and "Lymphoma Research Foundation" in hl[0] and "Blood Cancer United" in hl[1], " | ".join(hl[:2]))
        await pp.select_option("#type", "gynecologic"); await pp.click("#go"); await pp.wait_for_timeout(800)
        check("patient page: a group that serves part of a cancer type says which part", "Ovarian cancer only" in await pp.locator('#help-list li[data-help="type"]').inner_text())
        await pp.select_option("#type", "other_named"); await pp.click("#go"); await pp.wait_for_timeout(800)
        check("patient page: a cancer type with no group shows the national helplines only", await pp.locator('#help-list li[data-help="type"]').count() == 0 and await pp.locator('#help-list li[data-help="nci"]').count() == 1)
        await pp.select_option("#type", "leukemia"); await pp.click("#go"); await pp.wait_for_timeout(800)
        check("patient page: for a blood cancer the blood-cancer navigator is listed first", "Blood Cancer United" in await pp.locator("#help-list li").first.inner_text())
        bad_links = await pp.evaluate("[...document.querySelectorAll('#help a[target=_blank]')].filter(a => a.protocol !== 'https:' || a.rel.indexOf('noopener') < 0).length")
        check("patient page: every outside help link is https and opens safely", bad_links == 0)
        ap = await pp.inner_text("#ask-ptr")
        check("patient page: the pointer to the question box asks for no personal or medical details and says questions are saved", "Ask the map a question" in ap and "personal or medical details" in ap and "questions are saved" in ap and await pp.locator('#ask-ptr a[href="map.html"]').count() == 1)
        ph2 = await new_page(390, 800); await ph2.goto(base + f"find.html?zip={z}&type=breast"); await ph2.wait_for_selector("#help:not([hidden])", timeout=60000)
        check("patient page: fits a phone without sideways scrolling", await ph2.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
        await pp.goto(base + "index.html"); menu = [x.strip() for x in await pp.locator("header.site details.hdr-group").first.locator("a").all_text_contents()]
        check("patient page: it is first in the Patients and families menu, by its new name", menu[:1] == ["Find a trial near you"], " | ".join(menu))

        # the question box: with its server unreachable the visitor gets a sentence, never a raw error
        qb = await new_page(1280, 900); await qb.goto(base + "map.html"); await qb.wait_for_function("window.DATA", timeout=60000); await qb.wait_for_timeout(2500)
        await qb.fill("#q", "Which counties in Texas have no trial within 60 miles?"); await qb.keyboard.press("Enter"); await qb.wait_for_timeout(4000)
        t = await text(qb)
        check("question box: an unreachable server gives a plain sentence, not a raw error", not re.search(r"TypeError|Failed to fetch|\bundefined\b|at \w+ \(|Error:", t))

        check("no script error on any page during the whole check", not errors, "; ".join(errors[:4]))
        await browser.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\nbrowser check: {len(RESULTS) - len(bad)} of {len(RESULTS)} pass" + ("" if not bad else "; FAILED: " + "; ".join(r[0] for r in bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    # A check that waits for something that never comes ends in an exception, not a FAIL line. It is reported as one, with the
    # checks that had passed, so the workflow's summary (which reads "FAIL" and "browser check:" lines) never comes out empty.
    try: code = asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else serve()))
    except Exception as e:
        last = RESULTS[-1][0] if RESULTS else "nothing had run"
        print(f"FAIL the check stopped after \"{last}\": {type(e).__name__}: {str(e).splitlines()[0][:300]}", flush=True)
        print(f"\nbrowser check: stopped early; {sum(1 for r in RESULTS if r[1])} of {len(RESULTS)} run so far pass; FAILED: the check after \"{last}\"")
        code = 1
    sys.exit(code)
