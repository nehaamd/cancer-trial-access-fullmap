/* Writes the figures of Key findings and of the homepage into docs/findings.html and docs/index.html, and the methods text into docs/methods.html, so the pages show them with JavaScript off and to anything that reads
   the page without running it (search engines, link previews). With JavaScript on, the page fills the same places from findings.js
   with the same function (docs/findings-vals.js), so the two cannot disagree.

     node prerender_findings.js           rewrite docs/findings.html from docs/findings.js
     node prerender_findings.js --check   change nothing; exit 1 if the page's written figures are not the ones findings.js gives

   Runs after build_findings.py in the registry refresh and in the cosponsor refresh; release_gate.py runs the check. Only the text
   inside <span data-f="..."> and the number in style="--v:..." of an element with data-fv="..." (a bar's length) are touched. Charts and tables are still drawn by the page's script. */
const fs = require('fs'), path = require('path'), vm = require('vm');
const DOCS = path.join(__dirname, 'docs');
const box = { window: {} }; vm.runInNewContext(fs.readFileSync(path.join(DOCS, 'findings.js'), 'utf8'), box);
const F = box.window.FINDINGS; if (!F || !F.nat) { console.error('prerender_findings: docs/findings.js did not define window.FINDINGS'); process.exit(1); }
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
// each page and the function that gives its figures (the page's own script calls the same function in the browser)
const PAGES = [['findings.html', 'findings-vals.js'], ['index.html', 'index-vals.js']];
let failed = false;
for (const [page, fn] of PAGES) {
  const PAGE = path.join(DOCS, page), vals = require(path.join(DOCS, fn))(F, 'en-US');
  const html = fs.readFileSync(PAGE, 'utf8'); let n = 0; const missing = new Set();
  const out = html.replace(/(<span data-f="([a-z0-9_]+)"[^>]*>)([^<]*)(<\/span>)/g, (m, open, key, old, close) => {
    if (vals[key] === undefined || vals[key] === null) { missing.add(key); return m; }
    n++; return open + esc(vals[key]) + close; });
  // a bar's length, written as style="--v:NUMBER" on an element that names its figure with data-fv (the homepage's rural and metro bars)
  const out2 = out.replace(/(<[a-z]+ [^>]*\bdata-fv="([a-z0-9_]+)" style="--v:)([^";]*)(")/g, (m, open, key, old, close) => {
    if (vals[key] === undefined || vals[key] === null || !/^\d+(\.\d+)?$/.test(String(vals[key]))) { missing.add(key); return m; }
    n++; return open + vals[key] + close; });
  // every place that names a figure must have been one of the two shapes above: a <span data-f> holding text only, or style="--v:…" straight
  // after data-fv. A tag written another way (<b data-f>, a span holding another tag, the attributes in another order) is skipped by the
  // patterns, so before December 2026 it kept whatever was typed in it and --check still passed.
  const named = (html.match(/\bdata-f="/g) || []).length + (html.match(/\bdata-fv="/g) || []).length;
  if (named !== n + missing.size && !missing.size) { console.error(`prerender_findings: docs/${page} names ${named} figures (data-f, data-fv) but ${n} are in a form this script writes: <span data-f="key">text</span>, or <tag … data-fv="key" style="--v:number">`); process.exit(1); }
  if (missing.size) { console.error(`prerender_findings: no value for ${[...missing].join(', ')} in docs/${page}`); process.exit(1); }
  if (!n) { console.error(`prerender_findings: no <span data-f> found in docs/${page}`); process.exit(1); }
  if (process.argv.includes('--check')) {
    if (out2 !== html) { console.error(`prerender_findings: docs/${page} does not carry the figures of docs/findings.js (run: node prerender_findings.js)`); failed = true; }
    else console.log(`prerender_findings: ${n} figures in docs/${page} match docs/findings.js`);
  } else {
    if (out2 !== html) fs.writeFileSync(PAGE, out2);
    console.log(`prerender_findings: ${n} figures written into docs/${page}` + (out2 === html ? ' (no change)' : ''));
  }
}
// Methods & data: the methods text, the "Cite as" date, the source dates and the NCI count, from the function the page itself calls
// (docs/methods-text.js). Until December 2026 these places were filled only by the page's script, so a reader without JavaScript saw
// "Loading the methods text…" and "data as of )".
{
  const page = 'methods.html', PAGE = path.join(DOCS, page), html = fs.readFileSync(PAGE, 'utf8');
  if (!F.methods) { console.error('prerender_findings: docs/findings.js has no "methods" block for docs/methods.html'); process.exit(1); }
  const T = require(path.join(DOCS, 'methods-text.js'))(F, null);
  const places = [[/(<div id="methods-text"><!--methods-text-->)[\s\S]*?(<!--\/methods-text--><\/div>)/, T.html], [/(<span id="cite-date">)[^<]*(<\/span>)/, esc(T.cite_date)],
                  [/(<p id="foot-stamp">)[^<]*(<\/p>)/, esc(T.foot_stamp)], [/(<span id="nci-count">)[^<]*(<\/span>)/, esc(T.nci_count)]];
  let out = html;
  for (const [rx, val] of places) {
    if (!rx.test(out)) { console.error(`prerender_findings: docs/${page} has no place matching ${rx}`); process.exit(1); }
    out = out.replace(rx, (m, open, close) => open + val + close);
  }
  if (process.argv.includes('--check')) {
    if (out !== html) { console.error(`prerender_findings: docs/${page} does not carry the methods text of docs/findings.js (run: node prerender_findings.js)`); failed = true; }
    else console.log(`prerender_findings: the methods text and ${places.length - 1} dates in docs/${page} match docs/findings.js`);
  } else {
    if (out !== html) fs.writeFileSync(PAGE, out);
    console.log(`prerender_findings: the methods text and ${places.length - 1} dates written into docs/${page}` + (out === html ? ' (no change)' : ''));
  }
}
if (failed) process.exit(1);
