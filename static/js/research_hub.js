/* N1 Hotspot Lab — research hub */
(function () {
  'use strict';

  var R = window.N1Research;

  function show(el, on) { if (el) el.hidden = !on; }

  function renderCoverage(p) {
    var el = document.getElementById('hubCoverage');
    if (!el) return;
    var extra = '<p class="coverage-foot">' +
      'Latest built year: <strong>' + R.esc(p.latest_year === null || p.latest_year === undefined ? 'none' : p.latest_year) + '</strong>' +
      ' · Datasets built: <strong>' + (p.available_years || []).length + ' of 12</strong>' +
      ' · Generated ' + R.esc(R.fmtDate(p.generated_at)) + '</p>';
    el.innerHTML = R.coverageStrip(p.meta, extra);
  }

  function renderKpis(p) {
    var el = document.getElementById('hubKpis');
    if (!el) return;
    var counts = (p.data_quality || {}).counts || {};
    var totalDeaths = 0, totalInjuries = 0, totalCrashes = 0;
    (p.year_catalog || []).forEach(function (c) {
      if (!c.available) return;
      totalCrashes += Number(c.crashes || 0);
      totalDeaths += Number(c.deaths || 0);
      totalInjuries += Number(c.injuries || 0);
    });
    var infra = (p.data_quality || {}).infrastructure || {};
    var controls = (p.data_quality || {}).controls || {};
    var ctrlCounts = controls.counts || {};
    var matchedControls = ctrlCounts.controls !== undefined ? ctrlCounts.controls : null;
    var unmatchedSites = ctrlCounts.unmatched_sites || (controls.unmatched || []).length || 0;
    var controlNote = matchedControls === null ? 'matched control sites unavailable' :
      R.fmtNum(matchedControls) + ' matched control sites' +
      (unmatchedSites ? ' (' + R.fmtNum(unmatchedSites) + ' hotspot site unmatched)' : '');
    R.kpis(el, [
      { label: 'Crashes after dedupe', value: R.fmtNum(counts.events_after_dedupe !== undefined ? counts.events_after_dedupe : totalCrashes),
        note: R.fmtNum(counts.duplicates_removed || 0) + ' duplicate report(s) merged' },
      { label: 'Deaths recorded', value: R.fmtNum(totalDeaths), note: 'Across built years' },
      { label: 'Injuries recorded', value: R.fmtNum(totalInjuries), note: 'Across built years' },
      { label: 'Hotspot sites tracked', value: R.fmtNum(counts.hotspot_sites),
        note: R.fmtNum(counts.hotspot_rows) + ' yearly hotspot rows' },
      { label: 'Trusted spatial geocodes', value: R.fmtNum(counts.spatial_events_used),
        note: R.fmtNum(counts.excluded_from_spatial) + ' excluded from spatial analysis' },
      { label: 'Physical OSM features', value: R.fmtNum(infra.feature_count !== null && infra.feature_count !== undefined ? infra.feature_count : null),
        note: (infra.raw_feature_count ? R.fmtNum(infra.raw_feature_count) + ' raw OSM elements · ' : '') + controlNote, tone: 'accent' }
    ]);
  }

  function renderModules(p) {
    var el = document.getElementById('hubModules');
    if (!el) return;
    el.innerHTML = (p.modules || []).map(function (m) {
      var avail = m.available ? '<span class="status-pill" style="--status-color:#146b5e"><i></i>Available</span>' :
        '<span class="status-pill" style="--status-color:#a53228"><i></i>Unavailable</span>';
      var hl = (m.highlights || []).map(function (h) {
        return '<div class="module-highlight"><span>' + R.esc(h.label) + '</span><strong>' + R.esc(h.value) + '</strong></div>';
      }).join('');
      return '<article class="module-card' + (m.available ? '' : ' is-unavailable') + '">' +
        '<div class="module-card-head"><span class="module-no">' + R.esc(m.number) + '</span>' + avail + '</div>' +
        '<h3>' + R.esc(m.title) + '</h3>' +
        '<p>' + R.esc(m.subtitle) + '</p>' +
        (m.reason ? R.notice('warn', R.esc(m.reason)) : '') +
        '<div class="module-highlights">' + hl + '</div>' +
        '<div class="module-card-foot">' +
        '<a class="btn btn-primary btn-sm" href="' + R.esc(m.url) + '">Open module →</a>' +
        '<a class="text-link" href="' + R.esc(m.api) + '" target="_blank" rel="noopener">JSON API</a>' +
        '</div></article>';
    }).join('');
  }

  function renderCatalog(p) {
    var body = document.getElementById('yearCatalogBody');
    if (!body) return;
    body.innerHTML = (p.year_catalog || []).map(function (c) {
      if (!c.available) {
        return '<tr class="row-missing">' +
          '<th scope="row">' + R.yearPill(c.year, false) + '</th>' +
          '<td><span class="muted">No built dataset</span></td>' +
          '<td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td>' +
          '<td class="muted">—</td></tr>';
      }
      var src = (c.sources || []).length ? c.sources.join(', ') : 'Built dataset';
      return '<tr>' +
        '<th scope="row">' + R.yearPill(c.year, true) + '</th>' +
        '<td><span class="status-pill" style="--status-color:#146b5e"><i></i>Built</span></td>' +
        '<td class="num">' + R.fmtNum(c.crashes) + '</td>' +
        '<td class="num">' + R.fmtNum(c.deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(c.injuries) + '</td>' +
        '<td class="num">' + R.fmtNum(c.hotspots) + '</td>' +
        '<td class="num">' + R.fmtNum(c.trusted) + (c.untrusted ? ' <span class="muted">(' + R.fmtNum(c.untrusted) + ' untrusted)</span>' : '') + '</td>' +
        '<td class="small muted">' + R.esc(src) + '</td></tr>';
    }).join('');
  }

  function factRow(label, value) {
    return '<div><dt>' + R.esc(label) + '</dt><dd>' + value + '</dd></div>';
  }

  function renderSources(p) {
    var el = document.getElementById('hubSources');
    if (!el) return;
    var s = p.sources || {};
    var infra = s.infrastructure || {};
    var ctrl = s.controls || {};
    var ctrlMeta = (p.data_quality || {}).controls || {};
    var ctrlUnmatched = ctrlMeta.unmatched || [];
    var road = s.road || {};
    var html = '<div class="eyebrow">Inputs (read-only)</div><h3>Data sources</h3><dl class="fact-list">' +
      factRow('Crash events', R.esc(s.events || '—')) +
      factRow('Hotspot outputs', R.esc(s.hotspots || '—')) +
      factRow('Land cover', R.esc(s.segmentation || '—')) +
      factRow('OSM infrastructure', infra.status === 'ok'
        ? R.esc(R.fmtNum(infra.feature_count) + ' physical features' +
          (infra.raw_feature_count ? ' (deduplicated from ' + R.fmtNum(infra.raw_feature_count) + ' raw OSM elements)' : '') +
          ' · ' + (infra.license || 'ODbL') + ' · fetched ' + R.fmtDate(infra.fetched_at))
        : R.esc(infra.reason || 'unavailable')) +
      factRow('Matched controls', ctrl.status === 'ok'
        ? R.esc((ctrl.site_count || 0) + ' matched sites' +
          (ctrlUnmatched.length ? ' · ' + ctrlUnmatched.length + ' hotspot site unmatched (' +
            ctrlUnmatched.map(function (u) { return u.site_id; }).join(', ') + ')' : '') +
          ' · generated ' + R.fmtDate(ctrl.generated_at))
        : R.esc(ctrl.reason || 'unavailable')) +
      factRow('N1 road centreline', road.status === 'ok' || road.polyline_count
        ? R.esc((road.polyline_count || 0) + ' polylines · ' + R.fmtNum(road.total_km, 1) + ' km')
        : R.esc(road.reason || 'unavailable')) +
      '</dl>' +
      '<p class="muted small">' + R.esc((infra.counts_by_type ? 'OSM physical mapped counts (raw elements in parentheses where deduplicated differ): ' +
        Object.keys(infra.counts_by_type).sort().map(function (k) {
          var phys = infra.counts_by_type[k];
          var raw = infra.raw_counts_by_type ? infra.raw_counts_by_type[k] : null;
          return k + ' ' + phys + (raw !== null && raw !== undefined && raw !== phys ? ' (' + raw + ' raw)' : '');
        }).join(', ') + '.' : '')) + '</p>';
    el.innerHTML = html;
  }

  function renderRules(p) {
    var el = document.getElementById('hubRules');
    if (!el) return;
    var r = p.rules || {};
    var sections = (r.sections || []).map(function (s) { return s.label; }).join(' · ');
    el.innerHTML = '<div class="eyebrow">Spatial &amp; classification rules</div><h3>How the modules decide</h3><dl class="fact-list">' +
      factRow('Hotspot site matching', R.esc('Rows within ' + (r.site_match_km || 1) + ' km across years are one site')) +
      factRow('Site area catchment', R.esc((r.site_area_radius_km || 1) + ' km radius around each site centroid')) +
      factRow('Highway sections', R.esc(sections || '—')) +
      factRow('Infrastructure catchments', R.esc((r.catchments_m || []).join(' m / ') + ' m')) +
      factRow('Crash distance thresholds', R.esc((r.thresholds_m || []).join(' m / ') + ' m (primary ' + (r.primary_threshold_m || 500) + ' m)')) +
      factRow('Declining cutoff', R.esc('Latest hotspot crashes below ' + Math.round((r.decline_ratio || 0.8) * 100) + '% of the site peak')) +
      factRow('Urban/rural proxy', R.esc('Urban if ≥' + (r.urban_poi_500_threshold || 3) + ' mapped school / market / bus stop / fuel / commercial POI within 500 m')) +
      factRow('Trusted geocodes only', r.trusted_only_for_spatial ? 'Yes — untrusted or invalid coordinates are excluded from all spatial statistics' : 'No') +
      '</dl>';
  }

  function renderNotes(p) {
    var el = document.getElementById('hubNotes');
    if (!el) return;
    var notes = (p.notes || []).slice();
    (((p.data_quality || {}).controls || {}).unmatched || []).forEach(function (u) {
      notes.push('Unmatched hotspot site ' + u.site_id + ': ' + (u.reason || 'no eligible control found') +
        '. It stays in hotspot analyses but has no matched control pair.');
    });
    var readErrors = ((p.data_quality || {}).read_errors || []);
    readErrors.forEach(function (err) { notes.push('Dataset read error: ' + (typeof err === 'string' ? err : JSON.stringify(err))); });
    if ((p.data_quality || {}).store_error) notes.push('Store error: ' + p.data_quality.store_error);
    el.innerHTML = notes.map(function (n) {
      return '<div class="research-note"><span class="note-dot"></span><p>' + R.esc(n) + '</p></div>';
    }).join('');
  }

  function render(p) {
    renderCoverage(p);
    renderKpis(p);
    renderModules(p);
    renderCatalog(p);
    renderSources(p);
    renderRules(p);
    renderNotes(p);
  }

  function load() {
    var loading = document.getElementById('hubLoading');
    var errEl = document.getElementById('hubError');
    var content = document.getElementById('hubContent');
    show(errEl, false);
    show(content, false);
    show(loading, true);
    R.api('/api/research/overview').then(function (p) {
      render(p);
      show(loading, false);
      show(content, true);
    }).catch(function (err) {
      show(loading, false);
      errEl.innerHTML = '<strong>Could not load the research hub.</strong> ' + R.esc(err && err.message ? err.message : err);
      show(errEl, true);
    });
  }

  document.addEventListener('DOMContentLoaded', load);
})();
