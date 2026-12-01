/* "Ask the map" v3 — the Cloudflare Worker behind the question box (ASK_CONTRACT.md §3).
   HTTP only: CORS, /health, POST /ask. The worker is a stateless, signed, rate-limited model proxy with a verifier: it holds the
   API key, builds the system prompt and tool schemas from the catalog (prompt.js), calls the model (one step per request),
   verifies the final answer against the tool results the client sent (verify.js), signs what the model said (sign.js) and
   returns it. Tools run in the browser against the site's own data (docs/ask/engine.js); the worker never reads data files.
   Nothing about the visitor is stored; the per-request log line carries no visitor identifier.
   Use counts (events.js): each question, its outcome and each feedback verdict are also written to the usage database, and
   POST /event takes anonymous counts from the pages. Those rows carry no visitor identifier either. */
import { step, StepError, PROTOCOL_VERSION, MAX_STEPS, usablePrior } from './loop.js';
import { record, handleEvent, cleanProps, maskZip } from './events.js';

export default {
  async fetch(request, env, ctx) { return handle(request, env, makeCallModel(env), ctx); }
};

// the largest legitimate request: 8 turns × 8 results × 24 KB plus the assistant blocks; anything bigger is refused before parsing
export const MAX_BODY_BYTES = 2 * 1024 * 1024;

export async function handle(request, env, callModel, ctx) {
  const origin = request.headers.get('Origin') || '';
  const cors = corsHeaders(origin, env);
  // a use-count row is written after the reply has gone (ctx.waitUntil), so it never slows an answer; record() cannot throw
  const later = p => { if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(p); };
  // Only calls from the published pages are counted: not a local copy, not a call with no Origin, and not a request that says
  // "do not count" (client.nc: the automated test questions).
  const live = isLive(origin, env);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
  const url = new URL(request.url);
  if (url.pathname === '/health') return json({ ok: true, v: PROTOCOL_VERSION, model: env.MODEL || null, site: env.SITE_BASE || null }, cors);
  if (url.pathname === '/feedback') return feedback(request, env, cors, origin, live ? later : null);
  if (url.pathname === '/event') return handleEvent(request, env, cors, live, later);
  if (url.pathname !== '/ask' || request.method !== 'POST') return json({ error: 'POST /ask with {"v":3,"q":"…","turns":[]}' }, cors, 404);
  if (!allowed(origin, env)) return json({ error: 'This page is not allowed to use the question box.' }, cors, 403);
  if (parseInt(request.headers.get('content-length')) > MAX_BODY_BYTES) return json({ error: 'The request is too large.' }, cors, 413);
  let body;
  try { const text = await request.text(); if (text.length > MAX_BODY_BYTES) return json({ error: 'The request is too large.' }, cors, 413); body = JSON.parse(text); } catch (e) { return json({ error: 'The request was not understood.' }, cors, 400); }
  const turns = body && Array.isArray(body.turns) ? body.turns.length : 0;
  // the first step of a question counts toward the limits; later steps of the same question are free up to the steps a question
  // can have (MAX_STEPS × the question limits), so a replayed signed turn cannot buy unlimited model calls
  const r = checkLimits(request.headers.get('CF-Connecting-IP') || 'x', env, Date.now(), turns > 0);
  if (!r.ok) return json({ error: r.error, retry_after_s: r.retry_after_s }, { ...cors, 'retry-after': String(r.retry_after_s) }, 429);
  const t0 = Date.now(); const q = body && typeof body.q === 'string' ? body.q.slice(0, 400) : '', ql = maskZip(q);   // ql: the question as it is saved and logged, with any ZIP code replaced (events.js)
  // which page the box was on, and whether the question was typed into an answer's follow-up field (a count of 1; the earlier
  // questions and answers it was asked with are sent to the model as context and are not saved with it)
  const from = { ...cleanProps({ page: body && body.client && body.client.page, unit: body && body.client && body.client.unit }), ...(body && body.client && body.client.follow && usablePrior(body.prior).length ? { follow: 1 } : {}) };
  const save = live && !(body && body.client && body.client.nc);
  const rec = (name, props) => { if (save) later(record(env, name, props)); };
  if (turns === 0 && q) rec('ask', { ...from, q });
  try {
    const out = await step(body, env, callModel);
    if (out.kind === 'answer') rec('answer', { ...from, q, ok: !!(out.verification && out.verification.ok), steps: out.step, ms: Date.now() - t0 });
    console.log(JSON.stringify({ q: ql, step: out.step, kind: out.kind, model: out.model, ok: out.kind === 'answer' ? out.verification.ok : null, issues: out.kind === 'answer' ? out.verification.issues.slice(0, 5).map(maskZip) : undefined, retries: out.retries ?? (out.verification && out.verification.retries), calls: out.calls ? out.calls.map(c => c.name) : undefined, ms: Date.now() - t0, usage: out.usage }));
    const { usage, retries, ...pub } = out;   // usage stays in the log
    return json(pub, cors);
  } catch (e) {
    if (!(e instanceof StepError) || e.status >= 500) rec('ask_error', { ...from, q, step: turns + 1, error: String((e && (e.code || e.name || e.message)) || 'error').slice(0, 60) });
    if (e instanceof StepError) { if (e.status >= 500) console.log(JSON.stringify({ q: ql, step: turns + 1, error: e.message, detail: maskZip(e.detail) })); return json(e.status === 400 && e.message === 'bad transcript' ? { error: 'bad transcript' } : { error: e.message, ...(e.detail && e.status >= 500 ? { detail: String(e.detail).slice(0, 300) } : {}) }, cors, e.status); }
    const msg = String(e && e.message || e);
    if (e && (e.name === 'TimeoutError' || e.name === 'AbortError' || e.code === 'timeout')) { console.log(JSON.stringify({ q: ql, step: turns + 1, timeout: true, ms: Date.now() - t0 })); return json({ error: 'The model took too long to answer; try again in a moment.' }, cors, 504); }
    console.log(JSON.stringify({ q: ql, step: turns + 1, error: maskZip(msg.slice(0, 600)) }));
    return json({ error: 'The question box is unavailable right now; the map and its filters still work.', detail: msg.slice(0, 300) }, cors, 502);
  }
}

// ---------- POST /feedback: "Was this right?" from the answer card (ASK_CONTRACT §7) ----------
// Validates the shape and the size (≤ 20 KB), applies its own per-visitor minute limit, writes ONE log line {feedback: {...}} and
// returns {ok:true}. Nothing about the visitor is logged or stored (the address is used only for the in-memory limit).
export const FEEDBACK_MAX_BYTES = 20 * 1024;
const fbSeen = new Map();
export function checkFeedbackLimit(ip, env, now = Date.now()) {
  const per = parseInt(env.FEEDBACK_PER_MINUTE) || 6;
  const arr = (fbSeen.get(ip) || []).filter(t => now - t < 60000);
  if (arr.length >= per) return { ok: false, retry_after_s: Math.max(1, Math.ceil((60000 - (now - arr[0])) / 1000)) };
  arr.push(now); fbSeen.set(ip, arr); if (fbSeen.size > 5000) fbSeen.clear(); return { ok: true };
}
const str = (v, n) => typeof v === 'string' ? v.replace(/\s+/g, ' ').trim().slice(0, n) : '';
async function feedback(request, env, cors, origin, later = null) {
  if (request.method !== 'POST') return json({ error: 'POST /feedback with {"v":3,"kind":"feedback",…}' }, cors, 404);
  if (!allowed(origin, env)) return json({ error: 'This page is not allowed to send feedback.' }, cors, 403);
  if (parseInt(request.headers.get('content-length')) > FEEDBACK_MAX_BYTES) return json({ error: 'The feedback is too large.' }, cors, 413);
  let body; try { const text = await request.text(); if (new TextEncoder().encode(text).length > FEEDBACK_MAX_BYTES) return json({ error: 'The feedback is too large.' }, cors, 413); body = JSON.parse(text); } catch (e) { return json({ error: 'The feedback was not understood.' }, cors, 400); }
  if (!body || typeof body !== 'object' || Array.isArray(body) || body.kind !== 'feedback' || (body.v !== undefined && body.v !== PROTOCOL_VERSION) || !['yes', 'no'].includes(body.verdict) || typeof body.q !== 'string' || !body.q.trim()) return json({ error: 'The feedback was not understood.' }, cors, 400);
  const r = checkFeedbackLimit(request.headers.get('CF-Connecting-IP') || 'x', env);
  if (!r.ok) return json({ error: 'Too much feedback in a minute; please wait a moment.', retry_after_s: r.retry_after_s }, { ...cors, 'retry-after': String(r.retry_after_s) }, 429);
  const steps = (Array.isArray(body.steps) ? body.steps : []).slice(0, 12).filter(x => x && typeof x === 'object').map(x => ({ tool: str(x.tool, 20), input: maskZip(str(typeof x.input === 'string' ? x.input : JSON.stringify(x.input ?? null), 300)) }));
  const rec = { q: maskZip(str(body.q, 400)), verdict: body.verdict, answer_text: maskZip(str(body.answer_text, 1500)), interpretation: maskZip(str(body.interpretation, 600)), steps, model: maskZip(str(body.model, 60)), data_as_of: maskZip(str(body.data_as_of, 30)), verified: body.verified === true, method: maskZip(str(body.method, 60)) || null };
  console.log(JSON.stringify({ feedback: rec }));
  if (later && !body.nc) later(record(env, 'feedback', { q: rec.q, verdict: rec.verdict, verified: rec.verified, method: rec.method }));
  return json({ ok: true }, cors);
}

// ---------- the model ----------
export const MODEL_TIMEOUT_MS = 40000;   // a 2,500-token final answer can take 30 s; the client waits 120 s per step (3 calls worst case)
export function makeCallModel(env, fetchFn = (typeof fetch === 'function' ? fetch : null)) {
  return async function callModel(payload) {
    if (!env.ANTHROPIC_API_KEY) throw new Error('ANTHROPIC_API_KEY is not set on the worker');
    const body = JSON.stringify(payload);
    for (let attempt = 0; ; attempt++) {
      const signal = typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(MODEL_TIMEOUT_MS) : undefined;
      let r;
      try { r = await fetchFn('https://api.anthropic.com/v1/messages', { method: 'POST', signal, headers: { 'content-type': 'application/json', 'x-api-key': env.ANTHROPIC_API_KEY, 'anthropic-version': '2023-06-01' }, body }); }
      catch (e) { if (e && (e.name === 'TimeoutError' || e.name === 'AbortError')) { const t = new Error('model timed out'); t.code = 'timeout'; throw t; } throw e; }
      if (r.ok) { const j = await r.json(); return { content: j.content || [], stop_reason: j.stop_reason, usage: j.usage, model: j.model }; }
      const text = (await r.text().catch(() => '')).slice(0, 300);
      if (attempt === 0 && (r.status === 429 || r.status === 529 || r.status >= 500)) { await new Promise(res => setTimeout(res, 1500)); continue; }   // one retry after 1.5 s
      throw new Error(`model ${payload.model}: HTTP ${r.status} ${text}`);
    }
  };
}

// ---------- limits (best effort, per worker isolate; the spending limit on the key is the hard stop) ----------
// Two budgets: questions (step 0; PER_MINUTE per visitor, DAILY_CAP in all) and continuation steps (turns non-empty; MAX_STEPS times
// those, which a question never reaches). Continuation requests are cheap for an honest client and were previously uncounted,
// so a captured signed turn could be replayed for unlimited model calls.
const seen = new Map(); const seenCont = new Map(); let dayCount = 0, dayCountCont = 0, dayStamp = '';
export function checkLimits(ip, env, now = Date.now(), continuation = false) {
  const mult = continuation ? MAX_STEPS : 1;
  const per = (parseInt(env.PER_MINUTE) || 12) * mult, cap = (parseInt(env.DAILY_CAP) || 3000) * mult;
  const bucket = continuation ? seenCont : seen;
  const arr = (bucket.get(ip) || []).filter(t => now - t < 60000);
  if (arr.length >= per) return { ok: false, error: 'Too many questions in a minute; please wait a moment.', retry_after_s: Math.max(1, Math.ceil((60000 - (now - arr[0])) / 1000)) };
  const today = new Date(now).toISOString().slice(0, 10); if (today !== dayStamp) { dayStamp = today; dayCount = 0; dayCountCont = 0; }
  if ((continuation ? dayCountCont : dayCount) >= cap) { const midnight = Date.UTC(new Date(now).getUTCFullYear(), new Date(now).getUTCMonth(), new Date(now).getUTCDate() + 1); return { ok: false, error: "The question box has reached today's limit; the map and its filters still work. Try again tomorrow.", retry_after_s: Math.max(60, Math.ceil((midnight - now) / 1000)) }; }
  arr.push(now); bucket.set(ip, arr); if (bucket.size > 5000) bucket.clear();
  if (continuation) dayCountCont++; else dayCount++;
  return { ok: true };
}
export function resetLimits() { seen.clear(); seenCont.clear(); fbSeen.clear(); dayCount = 0; dayCountCont = 0; dayStamp = ''; }

// ---------- plumbing ----------
export function isLive(origin, env) { return !!origin && allowed(origin, env) && !/^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin); }
function allowed(origin, env) { if (!origin) return true; return (env.ALLOWED_ORIGINS || '').split(',').map(s => s.trim()).filter(Boolean).includes(origin); }
function corsHeaders(origin, env) { return { 'Access-Control-Allow-Origin': allowed(origin, env) && origin ? origin : 'null', 'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Access-Control-Allow-Headers': 'content-type', 'Access-Control-Max-Age': '86400', 'Vary': 'Origin' }; }
function json(obj, headers, status = 200) { return new Response(JSON.stringify(obj), { status, headers: { ...headers, 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' } }); }
