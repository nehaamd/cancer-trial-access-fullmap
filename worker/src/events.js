/* Anonymous use counts for the site (worker README, "Use counts").
   One table, `events`, in the D1 database bound as env.USAGE: what was asked in the question box and which parts of the site were
   used. A row holds the hour, the event's name, the page and a few short fields from a fixed list. Nothing about the visitor is
   stored: no address, no browser details, no cookie or other identifier, and the time is kept to the hour so rows cannot be strung
   into one person's visit. A ZIP code is never accepted (the ZIP finder sends the county). When the database is not bound (the
   tests, a local run) record() does nothing. */

export const EVENT_MAX_BYTES = 2048;
// what a page may send to POST /event
export const CLIENT_EVENTS = ['page', 'map_view', 'finder_search', 'outbound', 'print'];
// written by the worker itself from /ask and /feedback
export const SERVER_EVENTS = ['ask', 'answer', 'ask_error', 'feedback'];

// field → the longest value kept. A field that is not listed is dropped.
const TEXT_FIELDS = { page: 16, from: 60, unit: 10, layer: 12, place_kind: 10, place: 8, tab: 12, type: 32, ph: 40, sp: 60, acs: 12, site: 24, guide: 16, county: 5, state: 2, to: 60, nct: 11, words: 160 };
const NUMBER_FIELDS = { radius: [0, 500], rural: [0, 1], n: [0, 100000] };
const SAFE = /^[A-Za-z0-9 _.,:&()+\/-]*$/;

// Keeps only the listed fields, as short plain strings or small whole numbers. Returns {} for anything else.
export function cleanProps(input) {
  const out = {};
  if (!input || typeof input !== 'object' || Array.isArray(input)) return out;
  for (const [k, max] of Object.entries(TEXT_FIELDS)) {
    const v = input[k]; if (typeof v !== 'string' && typeof v !== 'number') continue;
    const s = String(v).trim().slice(0, max); if (s && SAFE.test(s)) out[k] = s;
  }
  for (const [k, [lo, hi]] of Object.entries(NUMBER_FIELDS)) {
    const v = input[k]; if (typeof v !== 'number' || !Number.isFinite(v)) continue;
    const n = Math.round(v); if (n >= lo && n <= hi) out[k] = n;
  }
  if (out.county && !/^\d{5}$/.test(out.county)) delete out.county;
  if (out.state && !/^[A-Z]{2}$/.test(out.state)) delete out.state;
  if (out.nct && !/^NCT\d{8}$/.test(out.nct)) delete out.nct;
  if (out.words) { const w = out.words.toLowerCase().split(/[^a-z0-9]+/).filter(t => t && !/^\d+$/.test(t) && t.length <= 30).slice(0, 5).join(' '); if (w) out.words = w; else delete out.words; }   // finder search words: a few plain words, never a bare number
  return out;
}

const SCHEMA = [
  'CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, hour TEXT NOT NULL, day TEXT NOT NULL, name TEXT NOT NULL, page TEXT, props TEXT NOT NULL)',
  'CREATE INDEX IF NOT EXISTS events_day_name ON events (day, name)'
];
let ready = null;
function ensure(db) { return ready || (ready = db.batch(SCHEMA.map(s => db.prepare(s))).catch(e => { ready = null; throw e; })); }
export function resetEvents() { ready = null; evSeen.clear(); evDay = ''; evCount = 0; }

// A question is kept as text so wrong answers can be found. A ZIP code typed into it is not: any stand-alone five-digit number
// (with or without the +4) is replaced by "[ZIP]" before the question is saved or logged. The model still gets the question as
// typed, so the answer is unchanged. A five-digit county code or count typed as bare digits is replaced too; "12,345" and the
// digits inside an NCT number are not. Applied in record() to every row that carries a question, whoever calls it.
export function maskZip(text) { return typeof text === 'string' ? text.replace(/(^|[^A-Za-z0-9])\d{5}(?:-\d{4})?(?![A-Za-z0-9])/g, '$1[ZIP]') : text; }

// Writes one row. Never throws: a failed write is logged and the caller carries on.
export async function record(env, name, props = {}, now = Date.now()) {
  const db = env && env.USAGE; if (!db) return false;
  if (typeof props.q === 'string') props = { ...props, q: maskZip(props.q) };
  try {
    await ensure(db);
    const iso = new Date(now).toISOString(), hour = iso.slice(0, 13) + ':00Z', day = iso.slice(0, 10);
    await db.prepare('INSERT INTO events (hour, day, name, page, props) VALUES (?1, ?2, ?3, ?4, ?5)').bind(hour, day, name, props.page || null, JSON.stringify(props)).run();
    return true;
  } catch (e) { console.log(JSON.stringify({ usage_error: String((e && e.message) || e).slice(0, 200) })); return false; }
}

// ---------- limits for POST /event (best effort, per worker isolate) ----------
const evSeen = new Map(); let evDay = '', evCount = 0;
export function checkEventLimit(ip, env, now = Date.now()) {
  const per = parseInt(env.EVENTS_PER_MINUTE) || 60, cap = parseInt(env.EVENTS_DAILY_CAP) || 20000;
  const today = new Date(now).toISOString().slice(0, 10); if (today !== evDay) { evDay = today; evCount = 0; }
  if (evCount >= cap) return false;
  const arr = (evSeen.get(ip) || []).filter(t => now - t < 60000); if (arr.length >= per) return false;
  arr.push(now); evSeen.set(ip, arr); if (evSeen.size > 5000) evSeen.clear(); evCount++; return true;
}

// POST /event with {"v":1,"name":"map_view","props":{…}} (sent as text/plain so the browser needs no preflight).
// Always answers 204 to an allowed page, whether or not the row was written: the page never waits on it and learns nothing from it.
export async function handleEvent(request, env, cors, originAllowed, later) {
  if (request.method !== 'POST') return new Response(null, { status: 404, headers: cors });
  if (!originAllowed) return new Response(null, { status: 403, headers: cors });
  const done = new Response(null, { status: 204, headers: { ...cors, 'cache-control': 'no-store' } });
  if (parseInt(request.headers.get('content-length')) > EVENT_MAX_BYTES) return done;
  let body; try { const text = await request.text(); if (text.length > EVENT_MAX_BYTES) return done; body = JSON.parse(text); } catch (e) { return done; }
  if (!body || typeof body !== 'object' || !CLIENT_EVENTS.includes(body.name)) return done;
  if (!checkEventLimit(request.headers.get('CF-Connecting-IP') || 'x', env)) return done;   // the address is used for this limit only and is not kept
  later(record(env, body.name, cleanProps(body.props)));
  return done;
}
