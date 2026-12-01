/* The figures the homepage prints in its text, worked out from findings.js. One function, used twice: by index.html in the browser,
   and by prerender_findings.js at each data refresh, which writes the same figures into index.html so the page shows current
   numbers with JavaScript off (and to search engines and link previews). Keys are the page's data-f names. Until November 2026 the
   text in index.html was typed once and went stale at the next refresh. */
(function (root) {
  function indexVals(F, locale) {
    const N = F.nat, R = F.rural;
    // people, in millions to two decimals: 4,250,565 is "4.25 million" beside its share, 4.2% (to one decimal it read 4.3 beside 4.2)
    const M = v => (Math.round(v / 1e4) / 100).toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const pct = v => (Math.round(v * 10) / 10).toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const pct0 = v => Math.round(v).toLocaleString(locale);
    const fmt = v => Number(v).toLocaleString(locale);
    // "about 1 in N": the exact count behind the share, to the nearest 5 once N is 20 or more, so a small share is not printed more precisely than it is known
    const oneIn = (p, n) => { if (!(p > 0 && n > 0)) return undefined; const x = p / n; return (x >= 20 ? Math.round(x / 5) * 5 : Math.round(x)).toLocaleString(locale); };
    const bar = v => (Number.isFinite(v) && v >= 0 && v <= 100 ? String(Math.round(v * 10) / 10) : undefined);   // a bar's length: a plain number for CSS, never a localized one
    const day = iso => { const d = new Date(String(iso).slice(0, 10) + 'T12:00:00'); return isNaN(d) ? undefined : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }); };   // as SITE.nice writes it
    // the headline figures: the typical resident (the median over census tracts, rounded to the nearest ten), the residents with no trial within reach,
    // and how much more often that is the case in rural (nonmetro) counties: the ratio of the two shares, each taken from its exact count of
    // residents (as "1 in N" below is), not from the shares already rounded to one decimal; the same figure Key findings prints (findings-vals.js nm_ratio)
    const share = g => (g && g.p > 0 && Number.isFinite(g.n_z60) ? g.n_z60 / g.p : g && Number.isFinite(g.z60) ? g.z60 / 100 : NaN);
    const med = N.t60_med, nm = R.nonmetro, m = R.metro, ratio = share(m) > 0 ? Math.round(share(nm) / share(m)) : NaN;
    return { people_z60_m: M(N.people_z60), z60: pct(N.z60), t60: fmt(N.t60), t60_med: med ? fmt(med) : undefined, t60_typ: med ? fmt(Math.round(med / 10) * 10) : undefined,
             nm_ratio: Number.isFinite(ratio) ? fmt(ratio) : undefined, nm_z60_1: pct(nm.z60), m_z60_1: pct(m.z60), nm_1in: oneIn(nm.p, nm.n_z60), m_1in: oneIn(m.p, m.n_z60),
             nm_pop_pct: nm.p && m.p ? pct0(100 * nm.p / (nm.p + m.p)) : undefined, nm_share_z60: nm.n_z60 && N.people_z60 ? pct0(100 * nm.n_z60 / N.people_z60) : undefined,
             // lengths of the rural and metro bars, as a share of each group (the track is 100%)
             v_nm: bar(nm.z60), v_m: bar(m.z60),
             trials: fmt(F.meta.trials), facilities: fmt(F.meta.facilities_named || F.meta.facilities), fac_word: F.meta.facilities_named ? 'named facilities' : 'facilities',
             tracts: F.meta.n_tracts ? fmt(F.meta.n_tracts) : undefined, data_date: day(F.meta.registry_data_timestamp || F.meta.pull) };
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = indexVals; else root.indexVals = indexVals;
})(typeof window !== 'undefined' ? window : this);
