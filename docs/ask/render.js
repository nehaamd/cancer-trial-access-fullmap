/* Ask the map v3 — the pure half of the client (no DOM, no I/O), imported by docs/ask/ask.js and tested in Node by
   worker/tests/client.test.js. It validates the model's `map` request against the catalog and the page's own layer list,
   builds the view's query string, truncates tool results for the step protocol (rows, never bytes), sorts and formats table
   cells, and writes the answer card's HTML. Everything the model wrote passes through esc(); links come only from the engine's
   source list, and only when they are web addresses or site-relative paths. See ASK_CONTRACT.md §6–§7. */
import { MAP_LAYERS, MAP_PARAMS, STATES, SCOPE_TEXT, OTHER_TEXT, TABLES, UNIT_OF_TABLE, LABELS, fieldFor, labelFor } from './catalog.js';

export const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const STATE_FIPS = { AL: '01', AK: '02', AZ: '04', AR: '05', CA: '06', CO: '08', CT: '09', DE: '10', DC: '11', FL: '12', GA: '13', HI: '15', ID: '16', IL: '17', IN: '18', IA: '19', KS: '20', KY: '21', LA: '22', ME: '23', MD: '24', MA: '25', MI: '26', MN: '27', MS: '28', MO: '29', MT: '30', NE: '31', NV: '32', NH: '33', NJ: '34', NM: '35', NY: '36', NC: '37', ND: '38', OH: '39', OK: '40', OR: '41', PA: '42', RI: '44', SC: '45', SD: '46', TN: '47', TX: '48', UT: '49', VT: '50', VA: '51', WA: '53', WV: '54', WI: '55', WY: '56' };
export const UNITS = ['county', 'district', 'state'];
export const NOUNS = { county: 'counties', district: 'districts', state: 'states' };
export const MAX_RESULT_BYTES = 24 * 1024;
export const TABLE_LIMIT = 100;
export const CARD_ROWS = 10;      // rows the answer card shows before "Show all N"
export const FOCUS_MAX = 400;
export const UNVERIFIED_NOTICE = 'The written summary could not be checked against the data, so only the data is shown.';
export const STANDING_NOTE = 'Figures are read from the map’s data files; the written summary was checked against them number by number. The box lists and ranks; it does not match patients to trials or give medical advice.';
export const STANDING_NOTE_UNCHECKED = 'Figures are read from the map’s data files. The box lists and ranks; it does not match patients to trials or give medical advice.';   // the summary failed its check and is not shown
export const STANDING_NOTE_PLAIN = 'The box lists and ranks what the map’s data files hold; it does not match patients to trials or give medical advice.';   // the fixed scope / other-topic text: no figures were read

// ---------- ids: the engine's (FIPS, "TX-34", USPS) and the map's (FIPS, 4-digit geoid, USPS) ----------
export const idKind = id => /^\d{5}$/.test(String(id)) ? 'county' : /^\d{4}$/.test(String(id)) ? 'district' : /^[A-Z]{2}$/i.test(String(id)) && STATES[String(id).toUpperCase()] ? 'state' : null;   // map ids
export function inferKind(id) { const s = String(id == null ? '' : id).trim(); if (/^\d{5}$/.test(s)) return 'county'; if (/^\d{4}$/.test(s) || /^[A-Z]{2}-\d{1,2}$/i.test(s)) return 'district'; if (/^[A-Z]{2}$/i.test(s) && STATES[s.toUpperCase()]) return 'state'; return null; }
// "TX-34" -> "4834"; at-large "WY-00" -> "5600"; the DC delegate "DC-00" -> "1198" (the map's id for it); a 4-digit geoid passes through
export function districtGeoid(id) { const s = String(id == null ? '' : id).trim().toUpperCase(); if (/^\d{4}$/.test(s)) return s; const m = s.match(/^([A-Z]{2})-(\d{1,2})$/); if (!m || !STATE_FIPS[m[1]]) return null; return STATE_FIPS[m[1]] + (m[1] === 'DC' ? '98' : m[2].padStart(2, '0')); }
export function toMapId(id, kind) { const s = String(id == null ? '' : id).trim(); if (!s) return null; const k = kind || inferKind(s);
  if (k === 'county') return /^\d{5}$/.test(s) ? s : null; if (k === 'district') return districtGeoid(s); if (k === 'state') { const u = s.toUpperCase(); return STATES[u] ? u : null; } return null; }
// engine ids -> distinct map ids; unitOf (the engine's) names the kind when it knows the id, inferKind otherwise
export function resolveIds(ids, unitOf) { const out = [], seen = new Set(); for (const id of Array.isArray(ids) ? ids : []) { let k = null; try { k = unitOf ? unitOf(String(id)) : null; } catch (e) { k = null; } const m = toMapId(id, k || inferKind(id)); if (m && !seen.has(m)) { seen.add(m); out.push(m); } } return out; }

// ---------- the model's map request, checked against the catalog and the page ----------
// pageLayers: the map page's UNIT_METRICS ({county: [...], district: [...], state: [...]}); a layer must be in both lists.
// Returns null when there is no usable unit; otherwise {unit, layer|null, params, state|null, place|null (a map id), placeKind,
// highlight ({from_call} | {ids} | null), highlight_label, dropped: [what was ignored and why]}.
export function validateMap(map, pageLayers, unitOf) {
  if (!map || typeof map !== 'object' || Array.isArray(map)) return null;
  const dropped = [];
  const unit = UNITS.includes(map.unit) ? map.unit : null; if (!unit) return null;
  const cat = MAP_LAYERS[unit] || {}, page = (pageLayers && Array.isArray(pageLayers[unit])) ? pageLayers[unit] : [];
  const layer = typeof map.layer === 'string' && cat[map.layer] && page.includes(map.layer) ? map.layer : null;
  if (map.layer != null && !layer) dropped.push(`layer "${String(map.layer).slice(0, 40)}" is not a ${unit} layer on this page`);
  const allowed = layer ? (cat[layer].params || []) : Object.keys(MAP_PARAMS);
  const params = {};
  if (map.params && typeof map.params === 'object' && !Array.isArray(map.params)) for (const [k, v] of Object.entries(map.params)) {
    if (v === null || v === undefined || v === '') continue; const sv = String(v);
    if (!MAP_PARAMS[k] || !MAP_PARAMS[k].includes(sv)) { dropped.push(`${String(k).slice(0, 20)}=${sv.slice(0, 40)} is not a map parameter`); continue; }
    if (!allowed.includes(k)) { dropped.push(`${k}=${sv} does not apply to the ${layer} layer`); continue; }
    params[k] = sv; }
  const state = typeof map.state === 'string' && STATES[map.state.trim().toUpperCase()] ? map.state.trim().toUpperCase() : null;
  if (map.state != null && map.state !== '' && !state) dropped.push(`state "${String(map.state).slice(0, 20)}" is not a state`);
  let place = null, placeKind = null;
  if (map.place != null && map.place !== '') { let k = null; try { k = unitOf ? unitOf(String(map.place)) : null; } catch (e) { k = null; } placeKind = k || inferKind(map.place); place = placeKind ? toMapId(map.place, placeKind) : null; if (!place) { placeKind = null; dropped.push(`place "${String(map.place).slice(0, 20)}" is not a place id`); } }
  let highlight = null; const h = map.highlight;
  if (h && typeof h === 'object') { if (typeof h.from_call === 'string' && h.from_call) highlight = { from_call: h.from_call }; else if (Array.isArray(h.ids)) highlight = { ids: h.ids.map(String).slice(0, 5000) }; }
  const highlight_label = typeof map.highlight_label === 'string' ? map.highlight_label.trim().slice(0, 160) : '';
  return { unit, layer, params, state, place, placeKind, highlight, highlight_label, dropped };
}

// the place the view opens on: the model's `place`; else the one outlined place of the view's unit; else the state focus; else the
// one state every outlined place is in (stateOf: map id -> USPS). Returns ['c'|'d'|'s', id] or null (the national view).
export function placeParamFor(ids, mv, stateOf) {
  if (!mv) return null; const key = k => k === 'county' ? 'c' : k === 'district' ? 'd' : 's';
  if (mv.place) return [key(mv.placeKind), mv.place];
  const own = (ids || []).filter(id => idKind(id) === mv.unit);
  if (own.length === 1) return [key(mv.unit), own[0]];
  if (mv.state) return ['s', mv.state];
  if (own.length > 1 && mv.unit !== 'state' && typeof stateOf === 'function') { const st = new Set(own.map(id => { try { return stateOf(id); } catch (e) { return null; } }).filter(Boolean)); if (st.size === 1) return ['s', [...st][0]]; }
  return null;
}

// the view's address: u (unless county), m, the layer's parameters in the catalog's order, then the place (c / d / s)
const LINE_LAYERS = new Set(['short', 'shortt', 'l20']);   // layers that follow the map's trial-count line
export function buildQS(mv, placeParam) {
  const p = new URLSearchParams(); if (!mv) { if (placeParam) p.set(placeParam[0], placeParam[1]); return p.toString(); }
  if (mv.unit !== 'county') p.set('u', mv.unit); if (mv.layer) p.set('m', mv.layer);
  // The map opens on "no trial within 60 road-miles" (since November 2026). The answers' "short of trials" figures are drawn at the
  // 20-trial line, so a view on a line-following layer names its line: lt=20 unless the view carries another.
  // A "no trial" view carries lt=1 from its method or field tag. A view with no layer at all opens the unit's default layer, which also
  // follows the line, so it gets lt=20 too (it opened at 20 before the map's opening line changed).
  const line = (LINE_LAYERS.has(mv.layer) || !mv.layer) && !(mv.params && mv.params.lt != null) ? '20' : null;
  for (const k of Object.keys(MAP_PARAMS)) { const v = mv.params && mv.params[k] != null ? mv.params[k] : (k === 'lt' ? line : null); if (v != null) p.set(k, v); }
  if (placeParam) p.set(placeParam[0], placeParam[1]); else if (mv.state) p.set('s', mv.state);
  return p.toString();
}

// ---------- tool results for the protocol: at most 24 KB each, cut by rows ----------
const byteLen = s => typeof TextEncoder !== 'undefined' ? new TextEncoder().encode(s).length : s.length;
const CUT_KEYS = ['rows', 'sample', 'matches', 'groups', 'reference', 'ids', 'county_names', 'counties'];
export function truncateResult(result, max = MAX_RESULT_BYTES) {
  let s = JSON.stringify(result === undefined ? null : result); if (byteLen(s) <= max) return s;
  if (result && typeof result === 'object' && !Array.isArray(result)) {
    const key = CUT_KEYS.find(k => Array.isArray(result[k]) && result[k].length) || Object.keys(result).find(k => Array.isArray(result[k]) && result[k].length);
    if (key) { const all = result[key]; let n = all.length;
      while (n > 0) { n = Math.floor(n / 2); s = JSON.stringify({ ...result, [key]: all.slice(0, n), truncated: `…(truncated): ${key} cut to ${n} of ${all.length}` }); if (byteLen(s) <= max) return s; } }
  }
  // nothing to cut row by row: the head of the text, as a JSON string
  let keep = Math.max(0, max - 80); for (;;) { const out = JSON.stringify({ truncated: true, text: s.slice(0, keep) + '…(truncated)' }); if (byteLen(out) <= max || keep === 0) return out; keep = Math.floor(keep * 0.8); }
}

// ---------- table cells, sorting ----------
export function getPath(row, path) { if (!row || typeof row !== 'object') return undefined; if (path in row) return row[path]; let v = row; for (const k of String(path).split('.')) { if (v === null || v === undefined || typeof v !== 'object') return undefined; v = v[k]; } return v; }
export const isNullish = v => v === null || v === undefined || v === '' || (typeof v === 'number' && Number.isNaN(v));
export function fmtCell(v) {
  if (v === null || v === undefined) return '—'; if (typeof v === 'boolean') return v ? 'yes' : 'no';
  if (typeof v === 'number') return Number.isFinite(v) ? v.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—';
  if (Array.isArray(v)) return v.length ? v.map(x => x !== null && typeof x === 'object' ? JSON.stringify(x) : String(x)).join(', ') : '—';
  if (typeof v === 'object') return JSON.stringify(v); return String(v); }
// stable sort on one column; nulls last in both directions; numbers numerically, booleans yes before no, strings by locale with numeric runs
export function sortRows(rows, key, dir = 'asc') {
  const cmp = (a, b) => { const va = getPath(a, key), vb = getPath(b, key); const na = isNullish(va), nb = isNullish(vb); if (na && nb) return 0; if (na) return 1; if (nb) return -1;
    let c; if (typeof va === 'number' && typeof vb === 'number') c = va - vb; else if (typeof va === 'boolean' && typeof vb === 'boolean') c = (vb ? 1 : 0) - (va ? 1 : 0); else c = String(va).localeCompare(String(vb), 'en', { numeric: true, sensitivity: 'base' });
    return dir === 'desc' ? -c : c; };
  return (rows || []).map((r, i) => [r, i]).sort((x, y) => cmp(x[0], y[0]) || x[1] - y[1]).map(x => x[0]);
}

// ---------- the results table ----------
// t: {columns, rows (objects keyed by column path), table (catalog table name | null), unit}; o: {sortKey, sortDir, showAll, limit,
// placeIdOf(row) -> map id | null}. The place column (name, else the first) is a button that selects the place on the map.
export function tableHTML(t, o = {}) {
  if (!t || !Array.isArray(t.rows) || !t.rows.length) return '';
  const cols = (Array.isArray(t.columns) && t.columns.length ? t.columns : Object.keys(t.rows[0])).map(String).filter(c => c !== 'id' && c !== 'geoid' && c !== 'level');
  if (!cols.length) return '';
  let rows = t.rows; if (o.sortKey) rows = sortRows(rows, o.sortKey, o.sortDir);
  const limit = o.limit || TABLE_LIMIT, shown = o.showAll ? rows : rows.slice(0, limit), placeCol = cols.includes('name') ? 'name' : cols[0];
  const head = cols.map(c => { const f = t.table && TABLES[t.table] ? fieldFor(t.table, c) : null; const on = o.sortKey === c, desc = on && o.sortDir === 'desc';
    return `<th scope="col" aria-sort="${on ? (desc ? 'descending' : 'ascending') : 'none'}"><button type="button" class="ask-sort" data-col="${esc(c)}"${` title="${esc(c + (f && f.desc ? ' — ' + f.desc : ''))}"`}>${esc(labelFor(c))}<span class="ask-arr" aria-hidden="true">${on ? (desc ? '▼' : '▲') : '↕'}</span></button></th>`; }).join('');
  const body = shown.map(r => { let pid = null; try { pid = o.placeIdOf ? o.placeIdOf(r) : null; } catch (e) { pid = null; }
    return '<tr>' + cols.map(c => { const v = getPath(r, c), txt = esc(fmtCell(v));
      if (c === placeCol && pid) return `<td><button type="button" class="ask-place" data-pl="${esc(pid)}">${txt}</button></td>`;
      return `<td${typeof v === 'number' ? ' class="n"' : ''}>${txt}</td>`; }).join('') + '</tr>'; }).join('');
  // a restored view (Back/Forward, reload) keeps at most HISTORY_ROWS rows of a very long result: say so instead of passing them off as all
  const total = t.rows_capped && Number.isFinite(t.count) && t.count > rows.length ? t.count : rows.length;
  const more = rows.length > shown.length ? `<p class="ask-more-rows"><button type="button" class="ask-showall">Show all ${rows.length.toLocaleString('en-US')}</button><span>${shown.length} of ${total.toLocaleString('en-US')} rows shown</span></p>`
    : total > rows.length ? `<p class="ask-more-rows"><span>${rows.length.toLocaleString('en-US')} of ${total.toLocaleString('en-US')} rows were kept for this restored view; ask the question again for all of them.</span></p>` : '';
  return `<div class="ask-tbl"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${more}`;
}

export function summaryHTML(t) {
  if (!t) return ''; const parts = []; const noun = t.unit && NOUNS[t.unit] ? NOUNS[t.unit] : t.table && TABLES[t.table] ? TABLES[t.table].label : 'rows';
  if (Number.isFinite(t.count)) parts.push(`<b>${fmtCell(t.count)}</b> ${esc(noun)} match`);
  if (Number.isFinite(t.in_scope)) parts.push(`of <b>${fmtCell(t.in_scope)}</b> in scope`);
  if (Number.isFinite(t.sum_pop55) && t.sum_pop55 > 0) parts.push(`<b>${fmtCell(t.sum_pop55)}</b> residents 55+ in the matching places`);
  return parts.length ? `<p class="ask-sum">${parts.join(' · ')}</p>` : '';
}

// ---------- the card ----------
export const isPlainAnswer = answer => { const a = String(answer && answer.answer || '').trim(); return a === SCOPE_TEXT.trim() || a === OTHER_TEXT.trim(); };
export const answerable = answer => ['yes', 'partly', 'no'].includes(answer && answer.answerable) ? answer.answerable : 'yes';
// the text a follow-up refers back to: the verified answer, else the interpretation
export function priorText(answer, verification) { const ok = !!(verification && verification.ok); const a = String(answer && answer.answer || '').trim(), i = String(answer && answer.interpretation || '').trim(); return ok && a ? a : i; }
// How an answer was computed, in a few hundred characters, for the model to build a follow-up on: how the question was read, the
// tool calls that produced the answer (so "which of those are rural?" can repeat the same conditions and add one) and the size of
// the result. It is context only: the worker never accepts a figure from it (every number in a follow-up's answer must come from
// that question's own tool results).
export const HOW_MAX = 1500;
// cut to at most n UTF-16 units without leaving half of a character pair (an emoji) at the end: a lone half is not valid text
// to send, and encodeURIComponent throws on it
export const sliceSafe = (s, n) => { const t = String(s == null ? '' : s).slice(0, n); return /[\uD800-\uDBFF]$/.test(t) ? t.slice(0, -1) : t; };
export function howText(snap) {
  const a = snap && snap.answer && typeof snap.answer === 'object' ? snap.answer : {}; if (isPlainAnswer(a)) return '';
  const ok = !!(snap.verification && snap.verification.ok), parts = [];
  const read = String(a.interpretation || '').replace(/\s+/g, ' ').trim(); if (ok && read) parts.push('Read as: ' + sliceSafe(read, 400).replace(/[.\s]+$/, ''));
  const calls = (Array.isArray(snap.calls) ? snap.calls : []).filter(c => c && typeof c.name === 'string' && c.name !== 'final_answer').slice(-4).map(c => { let j = ''; try { j = JSON.stringify(c.input || {}); } catch (e) { j = '{}'; } return `${c.name} ${j.length > 420 ? sliceSafe(j, 419) + '…' : j}`; });
  if (calls.length) parts.push('Calls: ' + calls.join(' | '));
  const t = snap.table; if (t && Number.isFinite(t.count)) parts.push(`Result: ${t.count} ${t.unit === 'county' ? 'counties' : t.unit === 'district' ? 'districts' : t.unit === 'state' ? 'states' : 'rows'}`);
  const out = parts.join('. '); return out.length > HOW_MAX ? sliceSafe(out, HOW_MAX - 1) + '…' : out;
}
// one earlier (question, answer) pair as a follow-up sends it, or null when the answer left nothing to refer back to
export function priorEntry(snap) {
  if (!snap || typeof snap !== 'object' || typeof snap.q !== 'string') return null;
  const answer = sliceSafe(priorText(snap.answer, snap.verification), 1200); if (!answer) return null;
  const how = howText(snap); return { q: snap.q, answer, ...(how ? { how } : {}) };
}
// the conversation an answer belongs to: the pairs it was asked with (its thread), then its own pair; the last PRIOR_MAX are sent
export const PRIOR_MAX = 3;
export function priorFor(snap) {
  const thread = (snap && Array.isArray(snap.thread) ? snap.thread : []).filter(p => p && typeof p.q === 'string' && typeof p.answer === 'string' && p.q.trim() && p.answer.trim()).map(p => ({ q: p.q, answer: p.answer, ...(typeof p.how === 'string' && p.how ? { how: p.how } : {}) }));
  const own = priorEntry(snap); return (own ? [...thread, own] : thread).slice(-PRIOR_MAX);
}
export function niceDate(iso) { if (!iso) return ''; const s = String(iso).slice(0, 10); const d = new Date(s + 'T12:00:00'); return isNaN(d) ? String(iso) : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }); }
const safeUrl = u => { const s = String(u || '').trim(); if (!s || /[\s"'<>]/.test(s)) return null; if (/^https?:\/\//i.test(s)) return s; if (/^[a-z][a-z0-9+.-]*:/i.test(s)) return null; if (s.startsWith('//')) return null; return s; };   // a web address or a site-relative path; never javascript:, data: or a scheme-relative link
const strList = (a, n) => (Array.isArray(a) ? a : []).filter(x => typeof x === 'string' && x.trim()).slice(0, n);
const paras = text => String(text || '').split(/\n+/).map(x => x.trim()).filter(Boolean).map(x => `<p>${esc(x)}</p>`).join('');
export const chipsHTML = (qs, cls) => qs.map(q => `<button type="button" class="ask-pl ${cls}" data-q="${esc(q)}">${esc(q)}</button>`).join('');

// The record of the steps, under the finished card's Details: each call in words (a field path is replaced by its column label; the
// exact call is the tooltip) and what came back. A call that could not run says so plainly instead of printing "error:".
const relabel = text => String(text == null ? '' : text).replace(PATH, m => { if (!isField(m)) return m; const l = labelFor(m); return l && l !== m ? l : m; });
export function stepsHTML(log) {
  return (log || []).map(e => { const res = e.result == null ? '' : e.error ? 'this lookup did not run: ' + String(e.result).replace(/^error:\s*/i, '') : String(e.result);
    return `<li${e.error ? ' class="err"' : ''}><span class="ask-log-c" title="${esc(e.call)}">${esc(relabel(e.call))}</span>${res ? `<span class="ask-log-r">→ ${esc(res)}</span>` : ''}</li>`; }).join('');
}
// While a question runs: the same steps in plain words (engine.describeCallPlain), with no field names, query text or error messages.
// A step that could not run is shown as tried again, which is what happens next; a repeated line is shown once.
export function busyStepsHTML(log) {
  const out = []; for (const e of (log || [])) { const t = String(e.plain || 'Working on it'); const last = out[out.length - 1];
    if (last && last.t === t) { last.done = e.result != null && !e.error; last.again = last.again || !!e.error; continue; }
    out.push({ t, done: e.result != null && !e.error, again: !!e.error }); }
  return out.map(x => `<li class="${x.done ? 'done' : 'run'}">${esc(x.t)}${x.again && !x.done ? ' (trying another way)' : ''}${x.done ? '' : '…'}</li>`).join('');
}
// the top row of every card: the way back to the place overview (the card replaces it in the figures column) and the close button
const TOP = '<div class="ask-top"><button type="button" class="ask-back">← Back to overview</button><button type="button" class="ask-x" aria-label="Close answer">×</button></div>';
const KICKER = '<p class="ask-kick">Ask the map</p>';
// A follow-up says what it follows: the question before it, and (opened) every earlier question of the conversation with its answer,
// so "those" and "there" can be read against what they refer to. thread: [{q, answer}], oldest first.
const threadList = thread => (Array.isArray(thread) ? thread : []).filter(p => p && typeof p.q === 'string' && p.q.trim());
const clip = (s, n) => { const t = String(s || '').replace(/\s+/g, ' ').trim(); return t.length > n ? sliceSafe(t, n - 1).replace(/\s+\S*$/, '') + '…' : t; };
export function threadHTML(thread) {
  const th = threadList(thread); if (!th.length) return '';
  const last = th[th.length - 1];
  return `<details class="ask-thread"><summary><span class="ask-th-lead">Follow-up to</span> <span class="ask-th-prev">${esc(clip(last.q, 110))}</span></summary><ol class="ask-th-list" aria-label="Earlier in this conversation">${th.map(p => `<li><span class="ask-th-q">${esc(clip(p.q, 400))}</span>${p.answer ? `<span class="ask-th-a">${esc(clip(p.answer, 320))}</span>` : ''}</li>`).join('')}</ol></details>`;
}
const kicker = thread => threadList(thread).length ? '<p class="ask-kick">Ask the map · follow-up</p>' : KICKER;
export function busyHTML(q, log, lead, thread) {
  return `<div class="ask-card busy" id="ask-card" role="region" aria-label="Answer" aria-busy="true" tabindex="-1">${TOP}${kicker(thread)}${threadHTML(thread)}<p class="ask-q">${esc(q)}</p><div class="ask-a"><p>${esc(lead || 'Looking this up in the map’s data…')}</p></div><ul class="ask-steps">${busyStepsHTML(log)}</ul></div>`;
}
// o.thread: the conversation the failed question was a follow-up in; o.canReturn: the answer before it can be shown again
export function errorHTML(q, message, detail, o = {}) {
  const back = o.canReturn ? '<p class="ask-ret"><button type="button" class="ask-link ask-prev">← Back to the previous answer</button></p>' : '';
  return `<div class="ask-card err" id="ask-card" role="region" aria-label="Answer" tabindex="-1">${TOP}${kicker(o.thread)}${threadHTML(o.thread)}<p class="ask-q">${esc(q)}</p><div class="ask-a"><p>${esc(message)}</p>${detail ? `<details class="ask-detail"><summary>Technical detail</summary><p>${esc(String(detail).slice(0, 400))}</p></details>` : ''}</div>${back}</div>`;
}

// the sources line: file links (only web addresses or site-relative paths, from the engine) with their dates, then the vintages
export function sourcesHTML(sources, vintages) {
  const items = (Array.isArray(sources) ? sources : []).filter(s => s && (s.file || s.title)).map(s => { const u = safeUrl(s.url); const lab = esc(s.file || s.title); return (u ? `<a href="${esc(u)}" target="_blank" rel="noopener">${lab}</a>` : lab) + (s.as_of ? ` <span class="ask-asof">(as of ${esc(niceDate(s.as_of))})</span>` : ''); });
  const v = vintages && typeof vintages === 'object' ? vintages : {}; const tail = [];
  if (v.data_as_of) tail.push(`registry data as of ${esc(niceDate(v.data_as_of))}`); if (v.incidence_period) tail.push(`incidence ${esc(String(v.incidence_period).replace('-', '–'))}`); if (v.mortality_period) tail.push(`death rates ${esc(String(v.mortality_period).replace('-', '–'))}`); if (v.acs) tail.push(`ACS ${esc(String(v.acs).replace('-', '–'))}`);
  if (!items.length && !tail.length) return '';
  return `<p class="ask-src">${items.length ? '<span class="ask-lead">Read from:</span> ' + items.join(', ') : ''}${items.length && tail.length ? ' · ' : ''}${tail.join(' · ')}</p>`;
}

// ---------- "How this was read", in plain words ----------
// The model's interpretation often quotes the query it ran: "(oncologists.count > 0)", "trials_listed_here = 0". The card says it in words:
// a parenthesis that holds only such rules is taken out (the rule itself goes under Details), and a field path left in the text is replaced
// by the catalog's short label ("oncologists.count" -> "oncologists"). Returns { text, rules } — rules: the raw rules taken out, or the
// whole raw interpretation when the text was changed in any other way.
const OP = '(?:>=|<=|!=|==|=|>|<|≥|≤|≠)';
const FIELD = '[a-z_][a-z0-9_]*(?:\\.[a-z0-9_]+)*';
const RULE = `${FIELD}\\s*${OP}\\s*[^,;()]+?`;
const PAREN_RULES = new RegExp(`\\s*\\(\\s*(${RULE}(?:\\s*(?:,|;|and|or)\\s*${RULE})*)\\s*\\)`, 'gi');
const PATH = /\b[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*\b/g;
const isField = m => Object.prototype.hasOwnProperty.call(LABELS, m) && /[._]/.test(m) || (/_/.test(m) && /^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*$/.test(m));   // a catalog path, or snake_case: never an English word ("e.g." stays)
export function plainInterpretation(interp) {
  const raw = String(interp || '').trim(); if (!raw) return { text: '', rules: [] };
  const rules = []; let text = raw.replace(PAREN_RULES, (m, inner) => { rules.push(inner.trim()); return ''; });
  let relabelled = false; text = text.replace(PATH, m => { if (!isField(m)) return m; const l = labelFor(m); if (l && l !== m) { relabelled = true; return l; } return m; });
  text = text.replace(/\s+([,.;:])/g, '$1').replace(/\s{2,}/g, ' ').trim();
  return { text, rules: relabelled && !rules.length ? [raw] : rules };
}

// ---------- the answer card, one function per section, in the order the card shows them ----------
// Each section takes the render context (below) and the derived parts (d: {a, ok, plain}) and returns its HTML ('' to leave it out).
// To add a section (a method label, feedback buttons, a "Report a problem" link), add a function and put it in CARD_SECTIONS where it belongs.
// ctx: { q, answer (the final_answer object), verification {ok, issues}, table (see tableHTML) | null, sort {key, dir}, showAll,
//        placeIdOf, sources, vintages, mapShows (the map's own line) | null, hl {label, count} | null, focus {on, show} | null,
//        log [{call, result, error}], model, steps, dropped [strings] }
export const cardSections = {
  top: ctx => TOP + kicker(ctx.thread) + threadHTML(ctx.thread),
  question: ctx => `<p class="ask-q">${esc(ctx.q)}</p>`,
  answer: (ctx, d) => { const kind = answerable(d.a); const tag = kind === 'partly' ? '<span class="ask-tag">Answered in part</span>' : kind === 'no' ? '<span class="ask-tag ask-tag-no">Not in the data</span>' : '';
    return d.ok && String(d.a.answer || '').trim() ? `<div class="ask-a">${tag}${paras(d.a.answer)}</div>` : `<p class="ask-unverified">${esc(UNVERIFIED_NOTICE)}</p>`; },
  afterAnswer: ctx => methodHTML(ctx.method),   // the standard method the answer follows, when it used one
  caveats: (ctx, d) => { const cav = strList(d.a.caveats, 5); return cav.length ? `<ul class="ask-cav">${cav.map(s => `<li>${esc(s)}</li>`).join('')}</ul>` : ''; },
  read: (ctx, d) => { const pi = plainInterpretation(d.a.interpretation), alts = strList(d.a.alternatives, 3);
    return pi.text || alts.length ? `<section class="ask-sec ask-read"><h4>How this was read</h4>${pi.text ? `<p>${esc(pi.text)}</p>` : ''}${alts.length ? `<div class="ask-alts"><span class="ask-lead">Or ask:</span>${linksHTML(alts, 'ask-alt')}</div>` : ''}</section>` : ''; },
  notInData: (ctx, d) => { const nid = strList(d.a.not_in_data, 4); return nid.length ? `<section class="ask-sec ask-nid"><h4>Not in the data</h4>${nid.map(s => `<p>${esc(s)}</p>`).join('')}</section>` : ''; },
  table: ctx => ctx.table ? tableHTML(ctx.table, { sortKey: ctx.sort && ctx.sort.key, sortDir: ctx.sort && ctx.sort.dir, showAll: ctx.showAll, placeIdOf: ctx.placeIdOf, limit: CARD_ROWS }) + (!ctx.table.inline ? summaryHTML(ctx.table) : '') : '',
  mapLine: ctx => { if (ctx.mapShows == null) return '';
    const hl = ctx.hl && ctx.hl.count ? ` · <span class="ask-hl-lab">${esc(ctx.hl.label || 'Outlined')} <span class="ask-hl-n">(${Number(ctx.hl.count).toLocaleString('en-US')} outlined)</span></span>` : '';
    const focus = ctx.focus && ctx.focus.show ? ` <label class="ask-focus"><input type="checkbox" id="ask-focus"${ctx.focus.on ? ' checked' : ''}> Focus</label>` : '';
    return `<p class="ask-map"><span class="ask-map-lead">Map now shows:</span> <b id="ask-map-shows">${esc(ctx.mapShows)}</b>${hl}${focus} · <a href="map.html" class="ask-reset">Reset map</a></p>`; },
  // The suggested follow-ups and the way out of the conversation, then the follow-up field: a question typed there is asked with this
  // answer (and up to two before it) as its context, so "which of those are rural?" works. The field stays at the foot of the card while
  // the card scrolls. Its value survives a re-render (sorting the table, Focus) through ctx.draft. The form never submits by itself
  // (onsubmit): ask.js asks the question, and a page that has an older ask.js in its cache does nothing rather than reload.
  followUps: (ctx, d) => followUpHTML(strList(d.a.follow_ups, 3), ctx.draft, !!priorText(d.a, ctx.verification)),
  details: (ctx, d) => { const ok = d.ok; const pi = plainInterpretation(d.a.interpretation);
    const rules = pi.rules.length ? `<p class="ask-rule"><span class="ask-lead">Rule as read:</span> ${pi.rules.map(r => `<code>${esc(r)}</code>`).join('; ')}</p>` : '';
    const dropped = Array.isArray(ctx.dropped) && ctx.dropped.length ? `<p class="ask-dropped">Not applied to the map: ${ctx.dropped.map(esc).join('; ')}.</p>` : '';
    const steps = Array.isArray(ctx.log) && ctx.log.length ? `<p class="ask-lead ask-log-h">How this was answered</p><ol class="ask-log">${stepsHTML(ctx.log)}</ol>` : '';
    const foot = [ctx.steps ? `${ctx.steps} model step${ctx.steps === 1 ? '' : 's'}` : '', ctx.model ? `model ${ctx.model}` : '', ctx.method ? '' : 'computed for this question', ctx.verification ? (ok ? 'every number and place name in the summary was found in the tool results' : 'verification failed: ' + strList(ctx.verification.issues, 6).join('; ')) : ''].filter(Boolean).join(' · ');
    return `<details class="ask-details"><summary>Details</summary>${sourcesHTML(ctx.sources, ctx.vintages)}${rules}${dropped}${steps}${foot ? `<p class="ask-log-foot">${esc(foot)}</p>` : ''}<p class="ask-note">${esc(ok ? STANDING_NOTE : STANDING_NOTE_UNCHECKED)}</p></details>`; },
  end: ctx => feedbackHTML(ctx),   // "Was this right?" and "Report a problem"
};
export const CARD_SECTIONS = ['top', 'question', 'answer', 'afterAnswer', 'caveats', 'read', 'notInData', 'table', 'mapLine', 'details', 'end', 'followUps'];
export const FOLLOW_PLACEHOLDER = 'e.g. Which of these are rural?';
export const FOLLOW_NOTE = 'about this answer. No personal or medical details, please.';
export function followUpHTML(suggested, draft, canFollow = true) {
  const fu = canFollow ? (Array.isArray(suggested) ? suggested : []).filter(x => typeof x === 'string' && x.trim()).slice(0, 3) : [];
  const start = `<div class="ask-fu">${fu.length ? `<span class="ask-lead">Suggested follow-ups</span>${linksHTML(fu, 'ask-fuq')}` : ''}<button type="button" class="ask-new">Start a new question</button></div>`;
  if (!canFollow) return start;   // an answer that left nothing to refer back to (it failed its check and gave no reading): a follow-up would be asked without context
  return `${start}
  <form class="ask-fuf" id="ask-fuf" autocomplete="off" novalidate onsubmit="return false">
    <label class="ask-fuf-lab" for="ask-fui">Ask a follow-up <span class="ask-fuf-note">${esc(FOLLOW_NOTE)}</span></label>
    <div class="ask-fuf-row"><input type="text" id="ask-fui" name="q" maxlength="400" enterkeyhint="send" placeholder="${esc(FOLLOW_PLACEHOLDER)}" value="${esc(draft || '')}" aria-describedby="ask-fuf-msg"><button type="submit" class="ask-fuf-go">Ask</button></div>
    <p class="ask-fuf-msg" id="ask-fuf-msg" role="status"></p>
  </form>`;
}
const linksHTML = (qs, cls) => qs.map(q => `<button type="button" class="ask-link ${cls}" data-q="${esc(q)}">${esc(q)}</button>`).join('');
export function cardHTML(ctx) {
  const a = ctx.answer && typeof ctx.answer === 'object' ? ctx.answer : {}; const d = { a, ok: !!(ctx.verification && ctx.verification.ok), plain: isPlainAnswer(a) };
  if (d.plain) return `<div class="ask-card plain" id="ask-card" role="region" aria-label="Answer" tabindex="-1">${cardSections.top(ctx, d)}${cardSections.question(ctx, d)}<div class="ask-a">${paras(a.answer)}</div>${feedbackHTML(ctx)}<p class="ask-note">${esc(STANDING_NOTE_PLAIN)}</p>${ctx.canReturn ? '<p class="ask-ret"><button type="button" class="ask-link ask-prev">← Back to the previous answer</button></p>' : ''}</div>`;
  return `<div class="ask-card" id="ask-card" role="region" aria-label="Answer" tabindex="-1">${CARD_SECTIONS.map(k => cardSections[k] ? cardSections[k](ctx, d) : '').join('')}</div>`;
}

// the table the card shows, from the engine's full result for table.from_call (full: engine.full(id); res: the result the model
// saw, for count / in_scope / sum_pop55_matching), or from the model's inline columns/rows. Rows are objects keyed by column path.
export function prepareTable(table, full, res) {
  if (!table || typeof table !== 'object') return null;
  if (typeof table.from_call === 'string') {
    const rows = full && Array.isArray(full.rows) && full.rows.length ? full.rows : res && Array.isArray(res.rows) && res.rows.length ? res.rows : null; if (!rows) return null;
    const columns = full && Array.isArray(full.columns) && full.columns.length ? full.columns : res && Array.isArray(res.columns) && res.columns.length ? res.columns : Object.keys(rows[0]);
    const tname = res && typeof res.table === 'string' && TABLES[res.table] ? res.table : null;
    const unit = full && UNITS.includes(full.unit) ? full.unit : tname ? UNIT_OF_TABLE[tname] || null : null;
    const sumPop = rows.reduce((s, r) => s + (Number.isFinite(r && r.pop55) ? r.pop55 : 0), 0);
    return { columns, rows, table: tname, unit, count: res && Number.isFinite(res.count) ? res.count : rows.length, in_scope: res && Number.isFinite(res.in_scope) ? res.in_scope : null, sum_pop55: res && Number.isFinite(res.sum_pop55_matching) ? res.sum_pop55_matching : sumPop > 0 ? sumPop : null, ids: full && Array.isArray(full.ids) ? full.ids : null };
  }
  if (Array.isArray(table.columns) && Array.isArray(table.rows) && table.columns.length) {
    const cols = table.columns.map(String).slice(0, 12); const rows = table.rows.filter(Array.isArray).slice(0, TABLE_LIMIT).map(r => Object.fromEntries(cols.map((c, i) => [c, r[i] === undefined ? null : r[i]])));
    return rows.length ? { columns: cols, rows, table: null, unit: null, inline: true } : null; }
  return null;
}
// the map id a table row stands for (district rows carry geoid; county and state rows their id)
export function rowMapId(row, unit) { if (!row || typeof row !== 'object') return null; if (row.geoid && /^\d{4}$/.test(String(row.geoid))) return String(row.geoid); return toMapId(row.id, unit || inferKind(row.id)); }

// ---------- the standard method behind an answer (docs/ask/methods.js) ----------
// The method whose call the answer's table or highlight came from ({id, title, rule, reviewed_by, reviewed_on}), or null. calls:
// {callId: {name, input}} of the question; lookup(id) -> the method definition (methodById). A sub-call "<id>.<n>" counts as its method.
export function methodFor(answer, calls, lookup) {
  const ids = [answer && answer.table && answer.table.from_call, answer && answer.map && answer.map.highlight && answer.map.highlight.from_call].filter(x => typeof x === 'string' && x);
  for (const id of ids) {
    const base = id.replace(/\.\d+$/, ''); const c = calls && (calls[base] || calls[id]);
    if (!c || c.name !== 'method') continue;
    const m = typeof lookup === 'function' ? lookup(String(c.input && c.input.id || '')) : null; if (!m) continue;
    return { id: m.id, title: String(m.title || ''), rule: String(m.rule || ''), reviewed_by: String(m.reviewed_by || '').trim(), reviewed_on: String(m.reviewed_on || '').trim() };
  }
  return null;
}
// "Standard method: <title>" with the rule on a line that opens; "Reviewed method · <name>, <date>" only when the method carries both
export function methodHTML(m) {
  if (!m || !m.title) return '';
  const reviewed = m.reviewed_by && m.reviewed_on;
  const label = reviewed ? `Reviewed method · ${esc(m.reviewed_by)}, ${esc(niceDate(m.reviewed_on))}` : 'Standard method';
  return `<details class="ask-src ask-method"><summary title="${esc(m.rule)}"><span class="ask-lead">${label}:</span> ${esc(m.title)}</summary><p class="ask-method-rule">${esc(m.rule)}</p></details>`;
}

// ---------- feedback: "Was this right?" and "Report a problem" ----------
export const FEEDBACK_THANKS = 'Thanks — noted.';
export const ISSUE_NEW = 'https://github.com/nehaamd/cancer-trial-access-fullmap/issues/new';   // as act.html's "open an issue" link: title (and body) only, no labels
export const ISSUE_TITLE = 'Ask the map: problem with an answer';
export const ISSUE_URL_MAX = 6000;
export const FEEDBACK_MAX_BYTES = 20 * 1024;
const cut = (s, n) => { s = String(s == null ? '' : s); return s.length > n ? sliceSafe(s, n - 1) + '…' : s; };
// the tool calls of a question, compact: [{tool, input}] with each input's JSON capped (no results: they are the site's own data)
export function compactSteps(calls, maxSteps = 12, maxInput = 300) {
  const list = Array.isArray(calls) ? calls : calls && typeof calls === 'object' ? Object.values(calls) : [];
  return list.filter(c => c && c.name && c.name !== 'final_answer').slice(0, maxSteps).map(c => { let j; try { j = JSON.stringify(c.input || {}); } catch (e) { j = '{}'; } return { tool: String(c.name), input: cut(j, maxInput) }; });
}
// what the worker's /feedback route receives (ASK_CONTRACT §7): no visitor identifier, nothing beyond the question and the answer
export function feedbackPayload(ctx, verdict) {
  const a = ctx && ctx.answer && typeof ctx.answer === 'object' ? ctx.answer : {};
  const out = { v: 3, kind: 'feedback', q: cut(ctx && ctx.q, 400), verdict: verdict === 'yes' ? 'yes' : 'no', answer_text: cut(a.answer, 1500), interpretation: cut(a.interpretation, 600), steps: compactSteps(ctx && ctx.calls), model: cut(ctx && ctx.model || '', 60), data_as_of: cut(ctx && ctx.vintages && ctx.vintages.data_as_of || '', 30), verified: !!(ctx && ctx.verification && ctx.verification.ok), method: ctx && ctx.method ? ctx.method.id : null };
  while (byteLen(JSON.stringify(out)) > FEEDBACK_MAX_BYTES && out.steps.length) out.steps.pop();
  return out;
}
// a prefilled GitHub issue: the question, the answer, how it was read, the steps and the data date; the URL stays under ISSUE_URL_MAX
export function issueURL(ctx) {
  const a = ctx && ctx.answer && typeof ctx.answer === 'object' ? ctx.answer : {}; const ok = !!(ctx && ctx.verification && ctx.verification.ok);
  const steps = compactSteps(ctx && ctx.calls);
  const build = (ans, nSteps, interp) => {
    const lines = ['**Question:** ' + cut(ctx && ctx.q, 400), '', '**Answer:** ' + (ok || isPlainAnswer(a) ? ans : '(not shown on the site: the written summary did not pass its check) ' + ans), '', '**How it was read:** ' + interp,
      ...(ctx && ctx.method ? ['', `**Method:** ${ctx.method.title} (${ctx.method.id})`] : []),
      '', '**Steps:**', ...steps.slice(0, nSteps).map(s => `- ${s.tool} ${s.input}`), ...(steps.length > nSteps ? [`- … ${steps.length - nSteps} more`] : []),
      '', `**Data as of:** ${(ctx && ctx.vintages && ctx.vintages.data_as_of) || 'unknown'}${ctx && ctx.model ? ` · model ${ctx.model}` : ''} · ${ok ? 'summary verified' : 'summary not verified'}`, '', '**What looks wrong:** ', ''];
    const body = lines.join('\n'); let enc; try { enc = encodeURIComponent(body); } catch (e) { enc = encodeURIComponent(body.replace(/[\uD800-\uDFFF]/g, '')); }   // half of a character pair cannot be encoded: leave it out rather than fail to draw the card
    return `${ISSUE_NEW}?title=${encodeURIComponent(ISSUE_TITLE)}&body=${enc}`;
  };
  let ans = cut(a.answer, 1500), interp = cut(a.interpretation, 600), n = steps.length, url = build(ans, n, interp);
  while (url.length > ISSUE_URL_MAX && n > 0) url = build(ans, --n, interp);
  while (url.length > ISSUE_URL_MAX && ans.length > 200) { ans = cut(ans, Math.floor(ans.length * 0.75)); url = build(ans, n, interp); }
  while (url.length > ISSUE_URL_MAX && interp.length > 100) { interp = cut(interp, Math.floor(interp.length * 0.6)); url = build(ans, n, interp); }
  return url.length > ISSUE_URL_MAX ? `${ISSUE_NEW}?title=${encodeURIComponent(ISSUE_TITLE)}` : url;
}
// the card's feedback line: Yes / No (replaced by the thanks once sent) and the issue link
export function feedbackHTML(ctx) {
  const report = `<a class="ask-report" href="${esc(issueURL(ctx || {}))}" target="_blank" rel="noopener">Report a problem</a>`;
  if (ctx && ctx.feedback) return `<p class="ask-src ask-fb"><span role="status">${esc(FEEDBACK_THANKS)}</span> · ${report}</p>`;
  return `<p class="ask-src ask-fb"><span class="ask-lead">Was this right?</span> <button type="button" class="ask-pl ask-fb-b" data-v="yes">Yes</button> <button type="button" class="ask-pl ask-fb-b" data-v="no">No</button> · ${report}</p>`;
}
