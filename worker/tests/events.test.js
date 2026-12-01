#!/usr/bin/env node
// Offline tests of the use counts (worker/src/events.js and the /event, /ask and /feedback hooks in index.js). No network.
//   node worker/tests/events.test.js            (exits 1 on any failure)
import { handle, resetLimits, isLive } from '../src/index.js';
import { record, cleanProps, checkEventLimit, resetEvents, maskZip, CLIENT_EVENTS, EVENT_MAX_BYTES } from '../src/events.js';
import * as catalog from '../../docs/ask/catalog.js';

let passed = 0, failed = 0;
async function test(name, fn) { try { resetEvents(); resetLimits(); await fn(); passed++; console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n     ${String(e && e.stack || e).split('\n').slice(0, 4).join('\n     ')}`); } }
const assert = (c, msg) => { if (!c) throw new Error(msg || 'assertion failed'); };
const eq = (a, b, msg) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(`${msg || 'not equal'}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };

// a stand-in for the D1 binding: remembers the statements it was given
function fakeDB({ fail = false } = {}) {
  const db = { schema: [], rows: [],
    prepare(sql) { return { sql, args: [], bind(...a) { this.args = a; return this; }, async run() { if (fail) throw new Error('D1 is down'); db.rows.push({ sql: this.sql, args: this.args }); return { success: true }; } }; },
    async batch(stmts) { if (fail) throw new Error('D1 is down'); stmts.forEach(s => db.schema.push(s.sql)); return []; } };
  return db;
}
const ORIGIN = 'https://cancertrialaccess.org';
const baseEnv = () => ({ ANTHROPIC_API_KEY: 'sk-ant-test-key', MODEL: 'claude-sonnet-5-5', ALLOWED_ORIGINS: `${ORIGIN},http://localhost:8080`, USAGE: fakeDB() });
const ctx = () => { const c = { p: [], waitUntil(x) { c.p.push(x); }, done: () => Promise.all(c.p) }; return c; };
const post = (path, body, { origin = ORIGIN, ip = '203.0.113.9', type = 'text/plain' } = {}) => new Request('https://worker.test' + path, { method: 'POST', headers: { ...(origin ? { Origin: origin } : {}), 'content-type': type, 'CF-Connecting-IP': ip, 'User-Agent': 'TestBrowser/1.0' }, body: typeof body === 'string' ? body : JSON.stringify(body) });
const stored = env => env.USAGE.rows.map(r => ({ hour: r.args[0], day: r.args[1], name: r.args[2], page: r.args[3], props: JSON.parse(r.args[4]) }));

await test('cleanProps keeps listed fields only, as short plain values', () => {
  eq(cleanProps({ page: 'map', layer: 'mva', place_kind: 'county', place: '48201', type: 'brain_cns', rural: 1, zip: '77030', age: 63, q: 'my mother has cancer', email: 'a@b.c' }),
    { page: 'map', layer: 'mva', place_kind: 'county', place: '48201', type: 'brain_cns', rural: 1 });
  eq(cleanProps({ county: '48201', state: 'TX', radius: 60.4, n: 12 }), { county: '48201', state: 'TX', radius: 60, n: 12 });
  eq(cleanProps({ county: '7703', state: 'tx', radius: 9999, nct: 'NCT1', to: '<script>' }), {}, 'malformed values are dropped');
  eq(cleanProps({ nct: 'NCT06326411', to: 'clinicaltrials.gov' }), { to: 'clinicaltrials.gov', nct: 'NCT06326411' });
  eq(cleanProps({ page: 'x'.repeat(200) }).page.length, 16, 'long values are cut');
  eq(cleanProps({ words: 'Pembrolizumab nct06326411 77030 KRAS' }).words, 'pembrolizumab nct06326411 kras', 'search words: lower case, no bare numbers');
  eq(cleanProps({ words: 'a b c d e f g h' }).words, 'a b c d e', 'at most five words'); eq(cleanProps({ words: '77030 2026' }), {}, 'numbers only: dropped');
  eq(cleanProps(null), {}); eq(cleanProps('map'), {}); eq(cleanProps([1, 2]), {});
});

await test('record writes one row with the hour, never a finer time, and creates the table once', async () => {
  const env = baseEnv(); const now = Date.UTC(2026, 11, 1, 3, 47, 12);
  assert(await record(env, 'page', { page: 'find' }, now)); assert(await record(env, 'page', { page: 'map' }, now));
  eq(env.USAGE.schema.length, 2, 'schema statements run once');
  eq(stored(env)[0], { hour: '2026-12-01T03:00Z', day: '2026-12-01', name: 'page', page: 'find', props: { page: 'find' } });
});

await test('record is a no-op without the database and never throws when the database fails', async () => {
  eq(await record({}, 'page', { page: 'map' }), false);
  const env = { USAGE: fakeDB({ fail: true }) }; const log = console.log; let said = ''; console.log = s => { said += s; };
  try { eq(await record(env, 'page', { page: 'map' }), false); } finally { console.log = log; }
  assert(said.includes('usage_error'), 'the failure is logged');
});

await test('POST /event stores a cleaned row and nothing about the visitor', async () => {
  const env = baseEnv(), c = ctx();
  const r = await handle(post('/event', { v: 1, name: 'finder_search', props: { page: 'find', county: '48201', state: 'TX', radius: 60, type: 'breast', zip: '77030', age: 61 } }), env, null, c); await c.done();
  eq(r.status, 204); const rows = stored(env); eq(rows.length, 1); eq(rows[0].name, 'finder_search');
  eq(rows[0].props, { page: 'find', type: 'breast', county: '48201', state: 'TX', radius: 60 }, 'ZIP and age are not stored');
  const all = JSON.stringify(env.USAGE.rows); assert(!all.includes('203.0.113.9') && !all.includes('TestBrowser') && !all.includes('77030'), 'no address, browser or ZIP in any stored value');
});

await test('POST /event ignores unknown names, bad bodies, oversize bodies and other origins', async () => {
  const env = baseEnv(), c = ctx();
  for (const body of [{ name: 'ask', props: { q: 'x' } }, { name: 'drop table', props: {} }, '{not json', { name: 'page', props: { from: 'x'.repeat(EVENT_MAX_BYTES) } }])
    eq((await handle(post('/event', body), env, null, c)).status, 204);
  eq((await handle(post('/event', { name: 'page', props: { page: 'map' } }, { origin: 'https://evil.test' }), env, null, c)).status, 403);
  eq((await handle(post('/event', { name: 'page', props: { page: 'map' } }, { origin: '' }), env, null, c)).status, 403, 'a call with no Origin is refused');
  eq((await handle(new Request('https://worker.test/event', { method: 'GET', headers: { Origin: ORIGIN } }), env, null, c)).status, 404);
  await c.done(); eq(env.USAGE.rows.length, 0);
  assert(!CLIENT_EVENTS.includes('ask') && !CLIENT_EVENTS.includes('answer') && !CLIENT_EVENTS.includes('feedback'), 'pages cannot write question rows');
});

await test('POST /event is limited per visitor and per day', async () => {
  const env = { ...baseEnv(), EVENTS_PER_MINUTE: '3', EVENTS_DAILY_CAP: '5' }, c = ctx();
  for (let i = 0; i < 6; i++) await handle(post('/event', { name: 'page', props: { page: 'map' } }), env, null, c);
  await c.done(); eq(env.USAGE.rows.length, 3, 'three a minute from one visitor');
  for (let i = 0; i < 6; i++) await handle(post('/event', { name: 'page', props: { page: 'map' } }, { ip: '198.51.100.' + i }), env, null, c);
  await c.done(); eq(env.USAGE.rows.length, 5, 'five a day in all');
  resetEvents(); assert(checkEventLimit('a', {}, 0)); assert(checkEventLimit('a', {}, 1));
});

await test('a question writes an ask row and an answer row; feedback writes a feedback row', async () => {
  const env = baseEnv(), c = ctx(); const Q = 'How many trials recruit in Harris County, Texas?';
  const model = async () => ({ content: [{ type: 'tool_use', id: 'toolu_1', name: 'final_answer', input: { answer: catalog.OTHER_TEXT, answerable: 'no', interpretation: 'x', not_in_data: ['y'] } }], stop_reason: 'tool_use', usage: {}, model: 'claude-sonnet-5-5' });
  const r = await handle(post('/ask', { v: 3, q: Q, turns: [], client: { page: 'map', unit: 'county' } }, { type: 'application/json' }), env, model, c); await c.done();
  eq(r.status, 200); const rows = stored(env); eq(rows.map(x => x.name), ['ask', 'answer']);
  eq(rows[0].props, { page: 'map', unit: 'county', q: Q }); eq(rows[1].props.q, Q); eq(typeof rows[1].props.ok, 'boolean'); eq(rows[1].props.steps, 1);
  const f = await handle(post('/feedback', { v: 3, kind: 'feedback', q: Q, verdict: 'yes', verified: true, method: null }, { type: 'application/json' }), env, model, c); await c.done();
  eq(f.status, 200); eq(stored(env)[2].name, 'feedback'); eq(stored(env)[2].props, { q: Q, verdict: 'yes', verified: true, method: null });
  const all = JSON.stringify(env.USAGE.rows); assert(!all.includes('203.0.113.9') && !all.includes('TestBrowser'), 'no address or browser in the question rows');
});

await test('a follow-up is counted as one; the earlier questions and answers it was asked with are not saved with it', async () => {
  const env = baseEnv(), c = ctx(); const Q = 'Which of those are rural?';
  const prior = [{ q: 'Which Texas counties have oncologists but no trials?', answer: 'Forty-eight counties in Texas, Hidalgo County first.', how: 'Calls: query {"table":"counties"}' }];
  let seen = ''; const model = async req => { seen = JSON.stringify(req.messages); return { content: [{ type: 'tool_use', id: 'toolu_1', name: 'final_answer', input: { answer: catalog.OTHER_TEXT, answerable: 'no', interpretation: 'x', not_in_data: ['y'] } }], stop_reason: 'tool_use', usage: {}, model: 'claude-sonnet-5-5' }; };
  const r = await handle(post('/ask', { v: 3, q: Q, turns: [], prior, client: { page: 'map', unit: 'county', follow: 1 } }, { type: 'application/json' }), env, model, c); await c.done();
  eq(r.status, 200); const rows = stored(env); eq(rows.map(x => x.name), ['ask', 'answer']); eq(rows[0].props, { page: 'map', unit: 'county', follow: 1, q: Q }); eq(rows[1].props.follow, 1);
  assert(seen.includes('Hidalgo County first') && seen.includes('Calls: query'), 'the model is given the conversation');
  const all = JSON.stringify(env.USAGE.rows); assert(!all.includes('Hidalgo') && !all.includes('oncologists but no trials') && !all.includes('Calls:'), 'the conversation is not in the saved rows');
  // the flag alone, or earlier pairs alone (a question typed into the map's own box), is not counted as a follow-up
  const env2 = baseEnv(), c2 = ctx(); await handle(post('/ask', { v: 3, q: Q, turns: [], prior: [], client: { page: 'map', unit: 'county', follow: 1 } }, { type: 'application/json' }), env2, model, c2); await handle(post('/ask', { v: 3, q: Q, turns: [], prior, client: { page: 'map', unit: 'county' } }, { type: 'application/json' }), env2, model, c2); await c2.done();
  assert(stored(env2).every(x => !('follow' in x.props)), JSON.stringify(stored(env2).map(x => x.props)));
  // nor is a conversation with nothing usable in it (an empty entry) counted
  const env3 = baseEnv(), c3 = ctx(); await handle(post('/ask', { v: 3, q: Q, turns: [], prior: [{}], client: { page: 'map', unit: 'county', follow: 1 } }, { type: 'application/json' }), env3, model, c3); await c3.done();
  assert(stored(env3).every(x => !('follow' in x.props)), JSON.stringify(stored(env3).map(x => x.props)));
});
await test('the log keeps no part of the conversation, and a ZIP code in a failed check\'s message is masked', async () => {
  const env = baseEnv(), c = ctx(); const lines = []; const real = console.log; console.log = (...a) => { lines.push(a.join(' ')); };
  try {
    const prior = [{ q: 'Breast cancer trials near 77030', answer: 'Harris County, Texas has many trials near that ZIP code.', how: 'Calls: find_places {"query":"77030"}' }];
    // the model writes the earlier question's ZIP code without looking it up again: the check refuses it, and its message names the number
    const model = async () => ({ content: [{ type: 'tool_use', id: 'toolu_1', name: 'final_answer', input: { answer: 'ZIP 77030 is in Harris County, where 77030 trials are listed.', answerable: 'partly', interpretation: 'x', map: { unit: 'county', layer: 'short', place: '77030' } } }], stop_reason: 'tool_use', usage: {}, model: 'claude-sonnet-5-5' });
    const r = await handle(post('/ask', { v: 3, q: 'How many of those are phase 3?', turns: [], prior, client: { page: 'map', unit: 'county', follow: 1 } }, { type: 'application/json' }), env, model, c); await c.done();
    eq(r.status, 200); const body = await r.json(); assert(!body.verification.ok && body.verification.issues.some(x => x.includes('77030')), 'the visitor\'s own reply still names the number');
  } finally { console.log = real; }
  const log = lines.join('\n'); assert(lines.length > 0 && log.includes('"issues"'), 'a line was logged');
  assert(!log.includes('77030'), 'no ZIP code in the log: ' + log.slice(0, 400)); assert(log.includes('[ZIP]'), 'the masked form is there');
  assert(!log.includes('Harris County, Texas has many') && !log.includes('Calls:') && !log.includes('Breast cancer trials near'), 'no earlier question, answer or note in the log');
  assert(!JSON.stringify(env.USAGE.rows).includes('77030'));
});
await test('a ZIP code typed into a question is not saved or logged; the model still gets the question as typed', async () => {
  const env = baseEnv(), c = ctx(); const Q = 'I am in 77030 (77030-1234). Trials near 79901? NCT01234567 has 12,345 patients';
  const SAVED = 'I am in [ZIP] ([ZIP]). Trials near [ZIP]? NCT01234567 has 12,345 patients';
  eq(maskZip(Q), SAVED); eq(maskZip('77030'), '[ZIP]'); eq(maskZip('about 250 trials in 2026, and 1234567 people'), 'about 250 trials in 2026, and 1234567 people'); eq(maskZip(undefined), undefined);
  let seen = ''; const model = async req => { seen = JSON.stringify(req); return { content: [{ type: 'tool_use', id: 'toolu_1', name: 'final_answer', input: { answer: catalog.OTHER_TEXT, answerable: 'no', interpretation: 'x', not_in_data: ['y'] } }], stop_reason: 'tool_use', usage: {}, model: 'claude-sonnet-5-5' }; };
  const logged = []; const log = console.log; console.log = (...a) => logged.push(a.join(' '));
  let r, f; try {
    r = await handle(post('/ask', { v: 3, q: Q, turns: [], client: { page: 'find' } }, { type: 'application/json' }), env, model, c); await c.done();
    f = await handle(post('/feedback', { v: 3, kind: 'feedback', q: Q, verdict: 'no', answer_text: 'ZIP 77030 is in Harris County', interpretation: 'near 77030', steps: [{ tool: 'query', input: '{"zip":"77030"}' }] }, { type: 'application/json' }), env, model, c); await c.done();
  } finally { console.log = log; }
  eq(r.status, 200); eq(f.status, 200); const rows = stored(env); eq(rows.map(x => x.name), ['ask', 'answer', 'feedback']);
  for (const row of rows) eq(row.props.q, SAVED);
  assert(seen.includes('77030') && seen.includes('79901'), 'the model is sent the question as typed');
  const everything = JSON.stringify(env.USAGE.rows) + logged.join('\n');
  assert(!/77030|79901/.test(everything), 'no ZIP code in the database or the log'); assert(everything.includes('NCT01234567'), 'study numbers are kept');
});

await test('a model failure writes an ask_error row and the worker still answers without a database', async () => {
  const env = baseEnv(), c = ctx(); const boom = async () => { throw new Error('model claude-sonnet-5-5: HTTP 500 boom'); };
  const log = console.log; console.log = () => {};
  let r; try { r = await handle(post('/ask', { v: 3, q: 'Which states have the least access?', turns: [] }, { type: 'application/json' }), env, boom, c); await c.done(); } finally { console.log = log; }
  assert(r.status >= 500); eq(stored(env).map(x => x.name), ['ask', 'ask_error']);
  const bare = { ANTHROPIC_API_KEY: 'k', ALLOWED_ORIGINS: ORIGIN };
  eq((await handle(post('/event', { name: 'page', props: { page: 'map' } }), bare, null, undefined)).status, 204, 'no database, no ctx: still 204');
});

await test('test questions, local copies and calls with no Origin are not counted', async () => {
  const env = baseEnv(), c = ctx(); const Q = 'How many trials recruit in Harris County, Texas?';
  const model = async () => ({ content: [{ type: 'tool_use', id: 'toolu_1', name: 'final_answer', input: { answer: catalog.OTHER_TEXT, answerable: 'no', interpretation: 'x', not_in_data: ['y'] } }], stop_reason: 'tool_use', usage: {}, model: 'claude-sonnet-5-5' });
  const log = console.log; console.log = () => {};
  try {
    eq((await handle(post('/ask', { v: 3, q: Q, turns: [], client: { page: 'map', nc: 1 } }, { type: 'application/json' }), env, model, c)).status, 200, 'a "do not count" question is still answered');
    eq((await handle(post('/ask', { v: 3, q: Q, turns: [] }, { type: 'application/json', origin: '' }), env, model, c)).status, 200, 'no Origin');
    eq((await handle(post('/ask', { v: 3, q: Q, turns: [] }, { type: 'application/json', origin: 'http://localhost:8080' }), env, model, c)).status, 200, 'a local copy');
    eq((await handle(post('/feedback', { v: 3, kind: 'feedback', q: Q, verdict: 'no', nc: 1 }, { type: 'application/json' }), env, model, c)).status, 200);
    eq((await handle(post('/feedback', { v: 3, kind: 'feedback', q: Q, verdict: 'no' }, { type: 'application/json', origin: 'http://localhost:8080' }), env, model, c)).status, 200);
    eq((await handle(post('/event', { name: 'page', props: { page: 'map' } }, { origin: 'http://localhost:8080' }), env, null, c)).status, 403);
  } finally { console.log = log; }
  await c.done(); eq(env.USAGE.rows.length, 0, 'nothing was written');
  assert(isLive(ORIGIN, env) && !isLive('', env) && !isLive('http://localhost:8080', env) && !isLive('https://evil.test', env));
});

console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
