/* N1 Hotspot Lab — Research module 2: hotspots vs matched non-hotspot controls */
(function () {
  'use strict';

  var R = window.N1Research;
  var state = {
    data: null, seq: 0, ready: false, group: 'all', year: 'all',
    layerOn: {}, infraGroups: [], infraGroupMap: {}, mapOrderLayers: [],
    filterSig: null, pendingRefit: true
  };

  var GROUP_LABELS = {
    road_geometry: 'Road geometry',
    infrastructure: 'Infrastructure',
    landcover: 'Land cover',
    crash_burden: 'Crash history'
  };

  var CAT_LABELS = {
    pedestrian: 'Pedestrian-related', head_on: 'Head-on', rear_end: 'Rear-end',
    motorcycle: 'Motorcycle-related', sideswipe: 'Sideswipe / overtaking',
    loss_of_control: 'Loss of control / overturning', run_off_road: 'Run-off-road',
    other: 'Other / mixed / unspecified'
  };
  var CAT_COLORS = {
    pedestrian: '#e2542c', head_on: '#146b5e', rear_end: '#d9a441', motorcycle: '#3f6d9e',
    sideswipe: '#8d5b8c', loss_of_control: '#7a8f3a', run_off_road: '#b4553c', other: '#7c8580'
  };

  var AXIS = {
    grid: { color: 'rgba(225,218,203,.7)' },
    ticks: { color: '#6f7a74', font: { family: 'Inter', size: 10 } },
    border: { color: '#d2c8b4' }
  };

  function el(id) { return document.getElementById(id); }
  function show(node, on) { if (node) node.hidden = !on; }
  function find(list, fn) { for (var i = 0; i < (list || []).length; i += 1) if (fn(list[i])) return list[i]; return null; }

  function fmtVal(v) {
    if (v === null || v === undefined || isNaN(Number(v))) return '—';
    var n = Number(v);
    return Math.abs(n - Math.round(n)) < 1e-9 ? R.fmtNum(n, 0) : R.fmtNum(n, 2);
  }

  function fmtP(p) {
    if (p === null || p === undefined || isNaN(Number(p))) return '—';
    p = Number(p);
    if (p < 0.0001) return '<0.0001';
    return p.toFixed(4);
  }

  function pCell(test) {
    if (!test || !test.valid) return '<span class="muted">—</span>';
    var p = Number(test.p);
    var sig = p < 0.05;
    if (test.descriptive_only) {
      return '<span class="p-val">' + fmtP(p) + '</span> <span class="muted small">descriptive</span>';
    }
    return '<span class="p-val' + (sig ? ' is-sig' : '') + '">' + fmtP(p) + '</span>' +
      (sig ? ' <span class="sig-tag">nominal</span>' : '');
  }

  function qCell(test) {
    if (!test || !test.valid) return '<span class="muted">—</span>';
    if (test.q === null || test.q === undefined) return '<span class="muted">—</span>';
    var q = Number(test.q);
    return '<span class="p-val' + (q < 0.05 ? ' is-sig' : '') + '">' + fmtP(q) + '</span>' +
      (q < 0.05 ? ' <span class="sig-tag">FDR&lt;0.05</span>' : '');
  }

  function params() {
    return {
      district: el('cDistrict') ? el('cDistrict').value : 'all',
      section: el('cSection') ? el('cSection').value : 'all',
      setting: el('cSetting') ? el('cSetting').value : 'all'
    };
  }

  function initFilters(p) {
    if (state.ready) return;
    state.ready = true;
    var o = p.options || {};
    R.setOptions(el('cDistrict'), [{ value: 'all', label: 'All districts' }].concat(
      (o.districts || []).map(function (d) { return { value: d, label: d }; })), 'all');
    R.setOptions(el('cSection'), [{ value: 'all', label: 'All highway sections' }].concat(
      (o.sections || []).map(function (s) { return { value: s.key, label: s.label }; })), 'all');
    R.setOptions(el('cSetting'), [{ value: 'all', label: 'Urban and rural' }].concat(
      (o.settings || []).map(function (s) { return { value: s.value, label: s.label }; })), 'all');
  }

  /* ------------------------------------------------------------ KPIs */
  function renderKpis(p) {
    var h = p.headline || {};
    var cl = p.crash_level || {};
    var cards;
    if (p.available) {
      cards = [
        { label: 'Matched pairs in view', value: R.fmtNum(h.pairs_in_view), note: R.fmtNum(h.hotspot_sites_total) + ' hotspot sites · ' + R.fmtNum(h.control_sites_total) + ' controls' },
        { label: 'Inferential paired tests', value: R.fmtNum(h.valid_tests), note: R.fmtNum(h.significant_tests_fdr05 || 0) + ' with q < 0.05 (BH FDR) · ' + R.fmtNum(h.significant_tests_p05) + ' nominal p < 0.05', tone: 'accent' },
        { label: 'Land-cover pairs', value: R.fmtNum(h.landcover_pairs_available) + ' / ' + R.fmtNum(h.pairs_in_view), note: 'Same segmentation model on both circles' },
        { label: 'Crash-level crashes', value: R.fmtNum(h.crash_level_crashes), note: R.fmtNum(cl.excluded_untrusted || 0) + ' untrusted geocode(s) excluded' },
        { label: 'Physical OSM features', value: R.fmtNum(h.mapped_features_total), note: (h.raw_mapped_features_total ? R.fmtNum(h.raw_mapped_features_total) + ' raw OSM elements · ' : '') + 'deduplicated snapshot' },
        { label: 'Matching distance rule', value: R.fmtNum(h.match_km, 0) + ' km', note: 'Controls stay ≥2 km from any hotspot site' }
      ];
    } else {
      cards = [
        { label: 'Matched pairs in view', value: '0', note: 'Control sites unavailable' },
        { label: 'Hotspot sites', value: R.fmtNum(h.hotspot_sites_total), note: 'From existing hotspot builds' },
        { label: 'Crash-level crashes', value: R.fmtNum((cl.groups || []).reduce(function (a, g) { return a + Number(g.crashes || 0); }, 0)), note: 'Contrast still works without controls' },
        { label: 'Inferential paired tests', value: '—', note: 'Needs matched controls', tone: 'accent' },
        { label: 'Land-cover pairs', value: '—', note: 'Needs matched controls' },
        { label: 'Latest built year', value: R.esc(h.latest_year === null || h.latest_year === undefined ? '—' : h.latest_year), note: (h.available_years || []).join(', ') || 'No built years' }
      ];
    }
    R.kpis(el('compareKpis'), cards);
  }

  /* ---------------------------------------------------------- alerts */
  function renderAlerts(p) {
    var box = el('compareAlerts');
    var html = '';
    if (!p.available) {
      html += R.notice('warn', '<strong>Matched control sites are unavailable.</strong> ' + R.esc(p.reason || 'Run research_build_controls.py to build them.') +
        ' The crash-level inside-vs-outside hotspot contrast below still works from the existing build outputs.');
    } else {
      var h = p.headline || {};
      var cm = p.controls_meta || {};
      var unmatched = cm.unmatched || [];
      if (unmatched.length) {
        html += R.notice('warn', '<strong>' + unmatched.length + ' hotspot site' + (unmatched.length === 1 ? '' : 's') +
          ' could not be matched.</strong> ' + unmatched.map(function (u) {
            return R.esc(u.site_id || 'site') + ': ' + R.esc(u.reason || 'no district-verified control');
          }).join('; ') + '. These sites are excluded from paired comparisons rather than relabelled to a district the geocoder contradicts.');
      }
      if (!h.pairs_in_view) html += R.notice('info', 'No matched pairs satisfy the current district / section / setting filters.');
      if (h.pairs_in_view && h.landcover_pairs_available < h.pairs_in_view) {
        html += R.notice('warn', 'Land-cover comparisons cover ' + h.landcover_pairs_available + ' of ' + h.pairs_in_view + ' pairs; missing control segmentation is reported as unavailable, never estimated.');
      }
      var notes = (p.notes || []);
      var exploratory = find(notes, function (n) { return /exploratory/i.test(n); });
      if (exploratory) html += R.notice('info', '<strong>Exploratory design.</strong> ' + R.esc(exploratory));
    }
    box.innerHTML = html;
    var note = el('compareFilterNote');
    if (note) note.textContent = 'Filters narrow the matched pairs and the crash-level contrast; controls are matched on district, section and setting, so filtering to one stratum leaves only its pairs.';
  }

  /* ------------------------------------------------------------- map */
  function builtYearsText(p) {
    var m = p.map || {};
    return R.builtYearsLabel(m.year_catalog || (p.options || {}).years || []) || 'none yet';
  }

  function mapViewFor(p, yearKey) {
    var m = p.map || {};
    if (!yearKey || yearKey === 'all') {
      return {
        year: null, available: true, state: 'all_built_years', status_note: 'All built years',
        active_pair_ids: (p.pairs || []).map(function (x) { return x.pair_id; }),
        active_pair_count: (p.pairs || []).length,
        ranked_site_count: null,
        ranked_site_ids: [], matched_site_ids: [], unmatched_site_ids: [], filtered_out_site_ids: [],
        crash_count: (m.crashes || []).length,
        hotspots: m.hotspots || [], controls: m.controls || [], links: m.links || [],
        crashes: m.crashes || [], notes: [], segmentation_note: m.segmentation_note || '',
        infra_layers: m.infra_layers || [],
        all_infra_mapped_total: m.all_infra_mapped_total,
        infra_snapshot: m.infra_snapshot || null,
        imagery: m.default_imagery || (m.year_imagery || {})['all'] || null
      };
    }
    var v = (m.year_views || {})[String(yearKey)];
    if (!v) {
      return {
        year: Number(yearKey), available: false, state: 'no_built_dataset', status_note: 'No built dataset',
        active_pair_ids: [], active_pair_count: 0, ranked_site_count: 0,
        ranked_site_ids: [], matched_site_ids: [], unmatched_site_ids: [], filtered_out_site_ids: [],
        crash_count: 0, hotspots: [], controls: [], links: [], crashes: [],
        infra_layers: m.infra_layers || [],
        all_infra_mapped_total: m.all_infra_mapped_total,
        infra_snapshot: m.infra_snapshot || null,
        notes: ['No built dataset exists for ' + yearKey + '. Nothing is estimated.'], segmentation_note: '',
        imagery: (m.year_imagery || {})[String(yearKey)] || m.default_imagery || null
      };
    }
    var out = {};
    Object.keys(v).forEach(function (k) { out[k] = v[k]; });
    // Every year view carries its own OSM snapshot layers (fallback copy is
    // defensive only, for older payloads or a missing snapshot file).
    if (!out.infra_layers) out.infra_layers = m.infra_layers || [];
    if (!out.infra_snapshot) out.infra_snapshot = m.infra_snapshot || null;
    if (out.all_infra_mapped_total === undefined) out.all_infra_mapped_total = m.all_infra_mapped_total;
    out.crashes = v.available
      ? (m.crashes || []).filter(function (cr) { return Number(cr.year) === Number(yearKey); })
      : [];
    return out;
  }

  function openPair(pairId, yearKey) {
    var p = state.data;
    if (!p) return;
    var pair = find(p.pairs, function (x) { return x.pair_id === pairId; });
    if (!pair) return;
    var key = (yearKey && String(yearKey) !== 'all') ? String(yearKey) : '';
    var view = key ? mapViewFor(p, key) : null;
    var unavailableYear = !!(view && view.available === false);
    var yHot = null, yCtl = null;
    if (view && view.available !== false) {
      yHot = find(view.hotspots || [], function (x) {
        return x.pair_id === pair.pair_id || x.site_id === pair.hotspot.site_id;
      });
      yCtl = find(view.controls || [], function (x) {
        return x.pair_id === pair.pair_id || x.site_id === pair.control.site_id;
      });
    }
    var types = (p.options || {}).infra_types || [];
    function side(s, isHotspot, ySide) {
      var rg = s.road_geometry || {};
      var sd = s.setting_detail || {};
      var latestYear = R.latestSeenYear(s);
      var placeName = s.name || '—';
      if (isHotspot) {
        placeName = ySide
          ? R.hotspotLabel(ySide.main_place || ySide.name || s.name, key || ySide.year)
          : R.hotspotLatestLabel(s.name, s);
      }
      var facts;
      if (isHotspot) {
        if (ySide) {
          facts = R.popupRow('Status (latest built year)', R.esc(s.status_label || s.status || '—')) +
            R.popupRow(key + ' hotspot rank', ySide.rank ? '#' + ySide.rank + ' · ' + R.fmtNum(ySide.crashes) + ' crashes' : 'Not ranked') +
            R.popupRow(key + ' hotspot toll', R.fmtNum(ySide.deaths) + ' deaths · ' + R.fmtNum(ySide.injuries) + ' injuries') +
            R.popupRow('Circle radius (' + key + ')', ySide.radius_m ? R.fmtM(ySide.radius_m) : '—') +
            R.popupRow('Area crashes 1 km (' + key + ')', R.fmtNum(ySide.area_crashes) + ' · ' + R.fmtNum(ySide.area_deaths) + ' deaths · ' + R.fmtNum(ySide.area_injuries) + ' injuries') +
            R.popupRow('Peak hotspot (all years)', s.peak_crashes ? R.fmtNum(s.peak_crashes) + ' crashes · seen ' + (s.years_seen || []).join(', ') : '—');
        } else {
          facts = R.popupRow('Status', R.esc(s.status_label || s.status || '—')) +
            R.popupRow('Latest hotspot' + (latestYear ? ' (' + latestYear + ')' : ''), s.latest_rank ? '#' + s.latest_rank + ' · ' + R.fmtNum(s.latest_crashes) + ' crashes' : 'Not ranked') +
            R.popupRow('Peak hotspot', s.peak_crashes ? R.fmtNum(s.peak_crashes) + ' crashes · seen ' + (s.years_seen || []).join(', ') : '—') +
            R.popupRow('Circle radius', s.radius_m ? R.fmtM(s.radius_m) : '—');
        }
      } else {
        facts = R.popupRow('Matched hotspot', R.esc(s.nearest_hotspot_site_id || (ySide && ySide.matched_site_id) || '—')) +
          R.popupRow('Nearest tracked hotspot', R.fmtKm(s.hotspot_min_distance_km, 2)) +
          R.popupRow('District source', R.titleCase(s.district_source || '—')) +
          R.popupRow('Distance to pair hotspot', R.fmtKm(s.separation_km, 2));
        if (ySide) {
          facts += R.popupRow('Area crashes 1 km (' + key + ')', R.fmtNum(ySide.area_crashes) + ' · ' + R.fmtNum(ySide.area_deaths) + ' deaths · ' + R.fmtNum(ySide.area_injuries) + ' injuries');
        }
      }
      var lc = ySide ? ySide.landcover : s.landcover;
      var lcTitle = ySide
        ? (isHotspot ? 'Land cover (year-specific hotspot circle, ' + key + ')' : 'Land cover (latest-matched control — NOT year-specific)')
        : 'Land cover (circle)';
      var lcNote = ySide && ySide.landcover_note ? '<p class="muted small">' + R.esc(ySide.landcover_note) + '</p>' : '';
      var yearClass = (ySide && !isHotspot) ? ' is-control-latest' : '';
      return '<div class="drawer-side' + yearClass + '">' +
        '<h4><span class="site-dot ' + (isHotspot ? 'is-hot' : 'is-ctl') + '"></span>' + (isHotspot ? 'Hotspot site' : 'Matched control') + ' ' + R.esc(s.site_id) + '</h4>' +
        '<p class="drawer-place">' + R.esc(placeName) + '</p>' +
        '<dl class="fact-list">' +
        facts +
        R.popupRow('District · section · setting', R.esc((pair.district || s.district || '—') + ' · ' + R.titleCase(pair.section || s.section) + ' · ' + R.titleCase(pair.setting || s.setting))) +
        R.popupRow('Crashes within 1 km (all built years)', R.fmtNum(s.area_crashes_all) + ' · ' + R.fmtNum(s.area_deaths_all) + ' deaths · ' + R.fmtNum(s.area_injuries_all) + ' injuries') +
        R.popupRow('Road geometry', rg.status === 'ok'
          ? R.fmtNum(rg.curvature_deg_per_km, 1) + '°/km curvature · ' + R.fmtNum(rg.sharp_turns_ge_30deg) + ' sharp turns · ' + R.fmtKm(rg.n1_length_km, 1) + ' N1 in 2 km'
          : R.esc(rg.reason || 'unavailable')) +
        '<div><dt>Infrastructure within 500 m</dt><dd>' + R.infraListHtml(s.infra, 500, types) + '</dd></div>' +
        '<div><dt>Infrastructure within 1 km</dt><dd>' + R.infraListHtml(s.infra, 1000, types) + '</dd></div>' +
        '</dl>' +
        '<div class="drawer-sub"><h5>' + R.esc(lcTitle) + '</h5>' + R.sharesHtml(lc) + lcNote + '</div>' +
        '<p class="muted small">Urban/rural proxy: ' + R.fmtNum(sd.poi_500, 0) + ' mapped POI within 500 m ' +
        (sd.poi_breakdown ? '(' + Object.keys(sd.poi_breakdown).filter(function (k) { return sd.poi_breakdown[k]; }).map(function (k) { return R.titleCase(k) + ' ' + sd.poi_breakdown[k]; }).join(', ') + ')' : '') + '</p>' +
        '</div>';
    }
    var h = pair.hotspot, c = pair.control;
    var yearNotice = '';
    if (key) {
      var ySnap = R.normalizeInfraSnapshot(view && view.infra_snapshot);
      var snapLine = ySnap.kind === 'fallback'
        ? ' OSM infrastructure layers use the current ' + ySnap.snapshot_year + ' snapshot as an explicit fallback for ' + key + '.'
        : ' OSM infrastructure layers use the ' + ySnap.snapshot_label + ' for this map year; paired statistics, site profiles and controls stay on the fixed 2026 snapshot.';
      yearNotice = unavailableYear
        ? R.notice('warn', '<strong>No built dataset covers ' + R.esc(key) + '.</strong> Hotspot, control and crash layers are empty for this year; nothing is estimated.' + R.esc(snapLine))
        : R.notice('info', '<strong>' + R.esc(key) + ' map year.</strong> Hotspot rank, crashes, area counts and hotspot land cover are year-specific. Control land cover is the latest-matched segmentation and is <strong>not year-specific</strong>.' + R.esc(snapLine));
    }
    var body = yearNotice + '<div class="pair-drawer-head">' +
      R.popupRow('Pair', R.esc(pair.pair_id) + ' · ' + R.fmtKm(pair.separation_km, 2) + ' apart') +
      R.popupRow('Stratum', R.esc(pair.district + ' · ' + R.titleCase(pair.section) + ' · ' + R.titleCase(pair.setting))) +
      '</div>' +
      '<div class="pair-drawer-grid">' + side(h, true, yHot) + side(c, false, yCtl) + '</div>';
    var hotTitle = key
      ? R.hotspotLabel((yHot && (yHot.main_place || yHot.name)) || h.name || h.site_id, key)
      : R.hotspotLatestLabel(h.name || h.site_id, h);
    R.openDrawer({
      kicker: 'Matched pair ' + pair.pair_id + (key ? ' · ' + key + (unavailableYear ? ' (no built dataset)' : ' map year') : ''),
      title: hotTitle + ' vs ' + (c.name || c.site_id),
      subtitle: pair.district + ' · ' + R.titleCase(pair.section) + ' · ' + R.titleCase(pair.setting),
      html: body
    });
  }

  function teardownCompareInfra(reg) {
    if (!reg) return;
    (state.infraGroups || []).forEach(function (g) {
      if (reg.map.hasLayer(g)) reg.map.removeLayer(g);
    });
    state.infraGroups = [];
    state.infraGroupMap = {};
  }

  function restackCompareMap(reg) {
    if (!reg || !reg.map) return;
    R.restackVectorLayers(reg, (state.infraGroups || []).concat(state.mapOrderLayers || []));
  }

  function renderMapYearBar(p) {
    R.mapYearBar(el('compareMapYearBar'), {
      years: (p.map || {}).year_catalog || [],
      active: state.year || 'all',
      includeAll: true,
      allLabel: 'All built years',
      onPick: function (val) {
        state.year = val || 'all';
        renderMap(p);
      }
    });
  }

  function renderYearSummary(p, view) {
    var wrap = el('compareYearSummary');
    var note = el('compareMapYearNote');
    if (!wrap) return;
    var isAll = state.year === 'all';
    var missing = view.available === false;
    var h = p.headline || {};
    var m = p.map || {};
    var yLabel = isAll ? 'All built years' : String(view.year);
    var statusLabel = missing ? 'No built dataset' : 'Built dataset';
    var imagery = view.imagery || (m.year_imagery || {})[isAll ? 'all' : String(view.year)] || m.default_imagery;
    var infraSnap = R.normalizeInfraSnapshot(view.infra_snapshot || m.infra_snapshot);
    function stat(label, value) {
      return '<span class="map-year-stat"><em>' + R.esc(label) + '</em><b>' + R.esc(value) + '</b></span>';
    }
    var html = '<div class="map-year-summary-body' + (missing ? ' is-missing' : '') + '">' +
      '<div class="map-year-summary-head"><span class="eyebrow">Map view</span>' +
      '<strong>' + R.esc(yLabel) + '</strong>' +
      '<span class="map-year-status ' + (missing ? 'is-missing' : 'is-built') + '">' + R.esc(statusLabel) + '</span></div>';
    if (isAll) {
      html += '<div class="map-year-stats">' +
        stat('Matched pairs', (p.pairs || []).length) +
        stat('Hotspot sites', (m.hotspots || []).length) +
        stat('Matched controls', (m.controls || []).length) +
        stat('Trusted crashes in view', (m.crashes || []).length) +
        '</div>' +
        '<p class="map-year-caveat">Default view keeps all ' + (p.pairs || []).length +
        ' matched pairs and all ' + (m.crashes || []).length + ' trusted crashes across the built years (' + builtYearsText(p) + '). ' +
        'Choose a year above to see that year\'s ranked hotspots, active pairs, crash dots, year-specific hotspot land cover and that year\'s OSM infrastructure snapshot. ' +
        'Control land cover was segmented once using the matched hotspot\'s latest radius and imagery year, so it is not year-specific.</p>' +
        '<p class="map-year-caveat map-year-imagery-caveat">' + R.esc(R.imageryNote(imagery, infraSnap)) + '</p>';
    } else if (!missing) {
      html += '<div class="map-year-stats">' +
        stat('Active matched pairs', view.active_pair_count) +
        stat('Ranked hotspot sites', view.ranked_site_count) +
        stat('Unmatched ranked sites', (view.unmatched_site_ids || []).length) +
        stat('Trusted crashes in view', view.crash_count) +
        '</div>';
      if ((view.unmatched_site_ids || []).length) {
        html += '<p class="map-year-caveat"><strong>Ranked but unmatched (no control):</strong> ' +
          R.esc(view.unmatched_site_ids.join(', ')) + '. These sites are counted as ranked sites for ' + R.esc(view.year) +
          ' but are not paired on the map.</p>';
      }
      if ((view.filtered_out_site_ids || []).length) {
        html += '<p class="map-year-caveat">' + R.esc(view.filtered_out_site_ids.length) + ' ranked site(s) for ' +
          R.esc(view.year) + ' are excluded by the current district / section / setting filters.</p>';
      }
      html += '<p class="map-year-caveat">' + R.esc(view.segmentation_note || m.segmentation_note || '') + '</p>' +
        '<p class="map-year-caveat map-year-imagery-caveat">' + R.esc(R.imageryNote(imagery, infraSnap)) + '</p>';
      if ((view.notes || []).length) {
        html += '<ul class="map-year-notes">' + view.notes.map(function (n) { return '<li>' + R.esc(n) + '</li>'; }).join('') + '</ul>';
      }
    } else {
      html += '<div class="map-year-stats">' +
        stat('Active matched pairs', 0) + stat('Ranked hotspot sites', 0) + stat('Trusted crashes in view', 0) +
        '</div>' +
        '<p class="map-year-caveat map-year-caveat-strong">No built crash dataset covers ' + R.esc(view.year) +
        '. Hotspot, control, link and crash map layers are empty; nothing is interpolated or estimated. ' +
        (infraSnap.kind === 'year_specific'
          ? 'The 12 mapped OSM infrastructure layers stay visible using the ' + R.esc(infraSnap.snapshot_label) +
            ' (year-specific OSM snapshot for ' + R.esc(view.year) + ').</p>'
          : 'The 12 mapped OSM infrastructure layers stay visible using the current ' +
            R.esc(infraSnap.snapshot_year === null ? 2026 : infraSnap.snapshot_year) +
            ' OSM snapshot as an explicit fallback for ' + R.esc(view.year) + '.</p>') +
        '<p class="map-year-caveat map-year-imagery-caveat">' + R.esc(R.imageryNote(imagery, infraSnap)) + '</p>' +
        ((view.notes || []).length ? '<ul class="map-year-notes">' + view.notes.map(function (n) { return '<li>' + R.esc(n) + '</li>'; }).join('') + '</ul>' : '');
    }
    html += '</div>';
    wrap.innerHTML = html;
    if (note) {
      var im = R.normalizeImagery(imagery);
      if (isAll) {
        note.textContent = 'All built years (' + builtYearsText(p) + '): ' + (p.pairs || []).length + ' matched pairs and ' +
          (m.crashes || []).length + ' trusted crashes. Year chips switch the map only; filters and statistical tables stay unchanged. ' +
          'Base map: ' + im.label + ' — pick a built year for that year’s dated Esri Wayback imagery. ' +
          'OSM infrastructure: ' + infraSnap.snapshot_label + ' (current snapshot). ' +
          R.ZOOM_VIEW_HINT;
      } else if (missing) {
        note.textContent = 'No built dataset for ' + view.year + ': hotspot, control, link and crash layers are empty. ' +
          (infraSnap.kind === 'year_specific'
            ? 'Mapped OSM infrastructure uses the ' + infraSnap.snapshot_label + ' (year-specific). '
            : 'Mapped OSM infrastructure remains visible using the current ' + (infraSnap.snapshot_year === null ? 2026 : infraSnap.snapshot_year) +
              ' snapshot as an explicit fallback. ') +
          'Base map: current Esri imagery (no historical ' + view.year + ' map is assigned). ' +
          R.ZOOM_VIEW_HINT;
      } else {
        note.textContent = view.year + ' built dataset: ' + view.active_pair_count + ' active matched pair(s), ' +
          view.ranked_site_count + ' ranked hotspot site(s) and ' + view.crash_count + ' trusted crash(es) in view. ' +
          'Base map: ' + im.label + '. OSM infrastructure: ' + infraSnap.snapshot_label + ' (year-specific). ' + R.ZOOM_VIEW_HINT;
      }
    }
  }

  function renderMapLegend(p, view) {
    var wrap = el('compareMapLegend');
    if (!wrap) return;
    var missing = view.available === false;
    var footer = '';
    if (missing) {
      footer += '<span class="legend-item muted">No hotspot, control, link or crash layers for ' + R.esc(view.year) + ' (no built dataset)</span>';
    } else {
      footer += '<span class="legend-item"><i style="background:#e2542c;border-radius:50%"></i>Hotspot site</span>' +
        '<span class="legend-item"><i style="background:#146b5e;border-radius:50%"></i>Matched control</span>' +
        '<span class="legend-item"><i style="background:#8a7c64;border-radius:0;height:2px"></i>Pair link</span>' +
        '<span class="legend-item"><i style="background:#e2542c;border-radius:50%;opacity:.62"></i>Crash in hotspot circle</span>' +
        '<span class="legend-item"><i style="background:#7c8580;border-radius:50%;opacity:.55"></i>Other trusted crash</span>';
    }
    var pMap = p.map || {};
    var legendImagery = R.normalizeImagery(view.imagery || pMap.default_imagery);
    var legendSnap = R.normalizeInfraSnapshot(view.infra_snapshot || pMap.infra_snapshot);
    var legendLayers = view.infra_layers || pMap.infra_layers || [];
    var snapText = legendSnap.kind === 'year_specific'
      ? 'OSM infrastructure: ' + legendSnap.snapshot_label + ' (year-specific)'
      : legendSnap.kind === 'fallback'
        ? 'OSM infrastructure: current ' + (legendSnap.snapshot_year === null ? 2026 : legendSnap.snapshot_year) +
          ' snapshot (explicit fallback for ' + view.year + ')'
        : 'OSM infrastructure: ' + legendSnap.snapshot_label + ' (current, all built years)';
    footer += '<span class="legend-item muted">Base imagery: ' + R.esc(legendImagery.label) + '</span>';
    footer += '<span class="legend-item muted">' + R.esc(snapText) + '</span>';
    footer += '<span class="legend-item muted"><span class="infra-legend-dagger">†</span> low OSM coverage</span>';
    R.renderInfraLegend({
      wrap: wrap,
      layers: legendLayers,
      layerOn: state.layerOn,
      prefix: 'compareInfraLayer_',
      note: 'All 12 mapped OSM infrastructure types are drawn with real point/line/polygon geometry for the selected map year. Tick to show/hide a type; click any mapped feature for its name and OSM details. Snapshot: ' + legendSnap.snapshot_label + '.',
      footerHtml: footer,
      onToggle: function (key, on) {
        var reg = R.getMap('compareMap');
        var grp = state.infraGroupMap[key];
        if (!reg || !grp) return;
        if (on) { reg.map.addLayer(grp); }
        else if (reg.map.hasLayer(grp)) reg.map.removeLayer(grp);
        restackCompareMap(reg);
      }
    });
  }

  function renderSidePairs(p, view) {
    var list = el('pairList');
    if (!list) return;
    var isAll = state.year === 'all';
    var missing = view.available === false;
    var active = view.active_pair_ids || [];
    var pairs = isAll ? (p.pairs || []) : (p.pairs || []).filter(function (pr) {
      return active.indexOf(pr.pair_id) >= 0;
    });
    var title = el('pairListTitle');
    var note = el('pairListNote');
    if (title) {
      title.textContent = isAll
        ? pairs.length + ' matched pair' + (pairs.length === 1 ? '' : 's')
        : missing
          ? 'No matched pairs in ' + view.year
          : pairs.length + ' active pair' + (pairs.length === 1 ? '' : 's') + ' in ' + view.year;
    }
    if (note) {
      note.textContent = isAll
        ? 'Click a pair to open both site profiles.'
        : missing
          ? 'No built dataset exists for ' + view.year + ' — nothing is estimated.'
          : 'Active pairs are those whose hotspot site was ranked in ' + view.year + '. Control land cover stays latest-matched (not year-specific).';
    }
    if (missing) {
      list.innerHTML = '<li class="muted small">No built dataset for ' + R.esc(view.year) + ' — no hotspot or control pairs exist.</li>';
      return;
    }
    var yearAttr = isAll ? '' : String(view.year);
    list.innerHTML = pairs.length ? pairs.map(function (pr) {
      var hs = pr.hotspot, ct = pr.control;
      var extra = '';
      var hy = null;
      if (!isAll) {
        hy = find(view.hotspots || [], function (h) { return h.pair_id === pr.pair_id; });
        if (hy) extra = ' · #' + R.esc(hy.rank) + ' · ' + R.fmtNum(hy.crashes) + ' crashes';
      }
      var hotName = hy
        ? R.hotspotLabel(hy.main_place || hy.name || hs.name, view.year)
        : R.hotspotLatestLabel(hs.name, hs);
      return '<li><button type="button" class="pair-item" data-pair="' + R.esc(pr.pair_id) + '" data-year="' + R.esc(yearAttr) + '">' +
        '<span class="pair-badge">' + R.esc(pr.pair_id) + '</span>' +
        '<span class="pair-copy"><strong>' + R.esc(hs.site_id + ' ' + hotName) + '</strong>' +
        '<span>vs ' + R.esc(ct.site_id + ' ' + (ct.name || '')) + '</span>' +
        '<em>' + R.esc(pr.district + ' · ' + R.titleCase(pr.section) + ' · ' + R.titleCase(pr.setting)) + ' · ' + R.fmtKm(pr.separation_km, 2) + ' apart' + extra + '</em></span>' +
        '<span class="pair-arrow" aria-hidden="true">→</span></button></li>';
    }).join('') : '<li class="muted small">No matched pairs in this view' + (isAll ? '.' : ' for ' + R.esc(view.year) + '.') + '</li>';
  }

  function renderMap(p) {
    renderMapYearBar(p);
    var reg = R.getMap('compareMap');
    var view = mapViewFor(p, state.year);
    if (!reg) {
      renderYearSummary(p, view);
      renderSidePairs(p, view);
      return;
    }
    var m = p.map || {};
    var layersData = view.infra_layers || m.infra_layers || [];
    teardownCompareInfra(reg);
    var overlay = R.buildInfraOverlay(reg, layersData, state.layerOn);
    state.infraGroups = overlay.groups;
    state.infraGroupMap = overlay.groupMap;
    var renderer = overlay.renderer;
    var pairYearKey = (state.year && state.year !== 'all') ? String(state.year) : '';

    var hots = L.layerGroup();
    var ctls = L.layerGroup();
    var links = L.layerGroup();
    var crashes = L.layerGroup();
    var pairById = {};
    (p.pairs || []).forEach(function (pr) { pairById[pr.pair_id] = pr; });

    (view.links || []).forEach(function (lk) {
      var line = L.polyline([[lk.h_lat, lk.h_lon], [lk.c_lat, lk.c_lon]], {
        renderer: renderer, color: '#8a7c64', weight: 1.3, opacity: .55, dashArray: '4 5'
      });
      line.bindTooltip(R.esc(lk.pair_id + ' · ' + lk.separation_km + ' km'));
      links.addLayer(line);
    });
    (view.controls || []).forEach(function (c) {
      var mk = L.circleMarker([c.lat, c.lon], {
        renderer: renderer, radius: 7, color: '#ffffff', weight: 2, fillColor: '#146b5e', fillOpacity: .95
      });
      mk.bindTooltip(R.esc(c.site_id + ' · ' + (c.name || '') + (c.pair_id ? ' · pair ' + c.pair_id : '')), { direction: 'top' });
      mk.on('click', function () { openPair(c.pair_id, pairYearKey); });
      ctls.addLayer(mk);
    });
    (view.hotspots || []).forEach(function (h) {
      var mk = L.circleMarker([h.lat, h.lon], {
        renderer: renderer, radius: 7, color: '#ffffff', weight: 2, fillColor: '#e2542c', fillOpacity: .95
      });
      var hotName = pairYearKey
        ? R.hotspotLabel(h.main_place || h.name || '', pairYearKey)
        : R.hotspotLatestLabel(h.name || '', pairById[h.pair_id] && pairById[h.pair_id].hotspot);
      var tip = h.site_id + ' · ' + hotName;
      if (h.rank !== null && h.rank !== undefined) tip += ' · #' + h.rank + ' · ' + R.fmtNum(h.crashes) + ' crashes';
      mk.bindTooltip(R.esc(tip), { direction: 'top' });
      mk.on('click', function () { openPair(h.pair_id, pairYearKey); });
      hots.addLayer(mk);
    });
    (view.crashes || []).forEach(function (cr) {
      var inside = cr.in_hotspot;
      var dot = L.circleMarker([cr.lat, cr.lon], {
        renderer: renderer, radius: inside ? 3.2 : 2.6, stroke: false,
        fillColor: inside ? '#e2542c' : '#7c8580', fillOpacity: inside ? .62 : .42
      });
      dot.bindPopup('<div class="research-popup">' +
        R.popupRow('Crash', R.esc(cr.category_label || cr.category)) +
        R.popupRow('Year', R.esc(cr.year)) +
        R.popupRow('District', R.esc(cr.district || '—')) +
        R.popupRow('Deaths · Injuries', R.fmtNum(cr.deaths) + ' · ' + R.fmtNum(cr.injuries)) +
        R.popupRow('Place', R.esc(cr.place || '—')) + '</div>');
      crashes.addLayer(dot);
    });

    var layers = {
      'Hotspot sites': hots,
      'Matched controls': ctls,
      'Pair links': links,
      'Crash dots': crashes
    };
    R.applyMapImagery(reg, view.imagery || m.default_imagery || (m.year_imagery || {})['all'],
      view.infra_snapshot || m.infra_snapshot);
    R.setMapLayers(reg, layers, ['Hotspot sites', 'Matched controls', 'Pair links', 'Crash dots']);
    state.mapOrderLayers = [links, crashes, ctls, hots];
    restackCompareMap(reg);

    // Only fit on first render or when a non-year filter changes. Switching
    // the map year keeps the user's current zoom and centre.
    if (state.pendingRefit) {
      var coords = [];
      (view.hotspots || []).forEach(function (h) { coords.push([h.lat, h.lon]); });
      (view.controls || []).forEach(function (c) { coords.push([c.lat, c.lon]); });
      if (coords.length) R.fitBounds(reg, coords, { padding: [30, 30], maxZoom: 12 });
      else if (overlay.fitPts.length) R.fitBounds(reg, overlay.fitPts, { padding: [26, 26], maxZoom: 12 });
      else reg.map.setView([23.4, 90.9], 8);
      state.pendingRefit = false;
    }

    renderYearSummary(p, view);
    renderSidePairs(p, view);
    renderMapLegend(p, view);
  }
  document.addEventListener('click', function (ev) {
    var btn = ev.target.closest ? ev.target.closest('.pair-item') : null;
    if (btn) openPair(btn.dataset.pair, btn.dataset.year || '');
  });

  /* ---------------------------------------------------------- charts */
  function destroyWithMessage(id, msg) {
    R.destroyChart(id);
    var canvas = el(id);
    if (!canvas) return;
    var wrap = canvas.parentElement;
    if (wrap && !wrap.querySelector('.chart-fallback')) {
      var fb = document.createElement('div');
      fb.className = 'chart-fallback';
      fb.textContent = msg;
      wrap.appendChild(fb);
    }
  }

  function renderCharts(p) {
    if (!p.available) {
      ['chartCompareInfra', 'chartCompareLandcover'].forEach(function (id) {
        destroyWithMessage(id, 'Charts need matched controls. The crash-level chart below is drawn from existing builds.');
      });
      return;
    }
    var comps = p.comparisons || [];
    var types = (p.options || {}).infra_types || [];

    // Infrastructure medians at 500 m
    var infra500 = types.map(function (t) {
      return find(comps, function (c) { return c.key === 'infra_' + t.key + '_500m'; });
    }).filter(Boolean);
    if (!infra500.length || !infra500.some(function (c) { return c.n_available; })) {
      destroyWithMessage('chartCompareInfra', 'Infrastructure snapshot unavailable for these pairs.');
    } else {
      R.mountChart('chartCompareInfra', function () {
        return {
          type: 'bar',
          data: {
            labels: infra500.map(function (c) { return c.short_label + (c.low_coverage ? ' †' : ''); }),
            datasets: [
              { label: 'Hotspot sites', data: infra500.map(function (c) { return (c.hotspot || {}).median; }), backgroundColor: '#e2542c', borderRadius: 3, barPercentage: .76, categoryPercentage: .72 },
              { label: 'Matched controls', data: infra500.map(function (c) { return (c.control || {}).median; }), backgroundColor: '#146b5e', borderRadius: 3, barPercentage: .76, categoryPercentage: .72 }
            ]
          },
          options: {
            indexAxis: 'y', responsive: true, maintainAspectRatio: false,
            plugins: {
              legend: { position: 'top', align: 'end', labels: { boxWidth: 9, boxHeight: 9, font: { family: 'Inter', size: 10.5 } } },
              tooltip: Object.assign(R.tooltipStyle(), {
                callbacks: {
                  label: function (ctx) {
                    var c = infra500[ctx.dataIndex] || {};
                    return ' ' + ctx.dataset.label + ' median: ' + fmtVal(ctx.raw) + (c.low_coverage ? ' (low OSM coverage)' : '');
                  }
                }
              })
            },
            scales: {
              x: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) }),
              y: Object.assign({}, AXIS, { grid: { display: false } })
            }
          }
        };
      });
    }

    // Land cover medians
    var lc = comps.filter(function (c) { return c.group === 'landcover'; });
    if (!lc.length || !lc.some(function (c) { return c.n_available; })) {
      destroyWithMessage('chartCompareLandcover', 'Control land-cover segmentation is unavailable for these pairs; nothing is estimated.');
    } else {
      R.mountChart('chartCompareLandcover', function () {
        return {
          type: 'bar',
          data: {
            labels: lc.map(function (c) { return c.label.replace('Built-up: ', '').replace('Vegetation: ', ''); }),
            datasets: [
              { label: 'Hotspot sites', data: lc.map(function (c) { return (c.hotspot || {}).median; }), backgroundColor: '#e2542c', borderRadius: 3, barPercentage: .76, categoryPercentage: .72 },
              { label: 'Matched controls', data: lc.map(function (c) { return (c.control || {}).median; }), backgroundColor: '#146b5e', borderRadius: 3, barPercentage: .76, categoryPercentage: .72 }
            ]
          },
          options: {
            indexAxis: 'y', responsive: true, maintainAspectRatio: false,
            plugins: {
              legend: { position: 'top', align: 'end', labels: { boxWidth: 9, boxHeight: 9, font: { family: 'Inter', size: 10.5 } } },
              tooltip: Object.assign(R.tooltipStyle(), {
                callbacks: {
                  label: function (ctx) {
                    return ' ' + ctx.dataset.label + ' median: ' + (ctx.raw === null || ctx.raw === undefined ? '—' : R.fmtPct(ctx.raw));
                  }
                }
              })
            },
            scales: {
              x: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { callback: function (v) { return v + '%'; } }) }),
              y: Object.assign({}, AXIS, { grid: { display: false } })
            }
          }
        };
      });
    }
  }

  /* --------------------------------------------------------- tables */
  function renderGroupChips(p) {
    var box = el('groupChips');
    if (!p.available) { box.innerHTML = ''; return; }
    var counts = {};
    (p.comparison_groups || []).forEach(function (g) { counts[g.key] = g.count; });
    var items = [{ key: 'all', label: 'All metrics', count: (p.comparisons || []).length }].concat(
      ['road_geometry', 'infrastructure', 'landcover', 'crash_burden'].map(function (k) {
        return { key: k, label: GROUP_LABELS[k], count: counts[k] || 0 };
      }));
    box.innerHTML = items.map(function (it) {
      return '<button type="button" class="group-chip' + (state.group === it.key ? ' is-active' : '') + '" data-group="' + it.key + '" role="tab" aria-selected="' + (state.group === it.key) + '">' +
        R.esc(it.label) + ' <span class="tab-count">' + it.count + '</span></button>';
    }).join('');
  }

  function renderComparisons() {
    var p = state.data;
    var wrap = el('comparisonsWrap');
    if (!p) return;
    if (!p.available) {
      wrap.innerHTML = '<p class="muted table-empty">Paired comparisons need matched control sites. The crash-level contrast below is still available.</p>';
      return;
    }
    var rows = (p.comparisons || []).filter(function (c) {
      return state.group === 'all' || c.group === state.group;
    });
    if (!rows.length) {
      wrap.innerHTML = '<p class="muted table-empty">No comparisons in this group for the current selection.</p>';
      return;
    }
    var body = rows.map(function (c) {
      var hs = c.hotspot || {}, cs = c.control || {};
      var test = c.test || {};
      var avail = R.availBadge(c.availability);
      var extra = '';
      if (c.availability === 'unavailable') extra = '<div class="cell-sub">' + R.esc(c.reason || test.reason || 'Unavailable') + '</div>';
      else if (c.availability === 'partial') extra = '<div class="cell-sub">Partial: ' + R.fmtNum(c.n_available, 0) + ' of ' + R.fmtNum(c.n_pairs, 0) + ' pairs</div>';
      else if (c.low_coverage) extra = '<div class="cell-sub cell-warn">Low OSM coverage</div>';
      if (c.setting_proxy_overlap) extra += '<div class="cell-sub cell-warn">Descriptive only — circular with setting match</div>';
      else if (c.selection_related) extra += '<div class="cell-sub">Selection-related · descriptive only</div>';
      else if (c.context_only) extra += '<div class="cell-sub cell-warn">Context only — coordinate construction artifact, not tested</div>';
      if (!c.availability || c.availability === 'unavailable') {
        return '<tr class="row-unavailable">' +
          '<td><strong>' + R.esc(c.label) + '</strong><div class="cell-sub">' + R.esc(c.unit || '') + '</div></td>' +
          '<td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td><td>—</td><td>—</td>' +
          '<td>' + avail + extra + '</td></tr>';
      }
      var unit = c.unit || '';
      var testNote = (!test.valid && test.reason) ? '<div class="cell-sub">' + R.esc(test.reason) + '</div>' : '';
      return '<tr>' +
        '<td><strong>' + R.esc(c.label) + '</strong><div class="cell-sub">' + R.esc(unit) + (c.n_pairs ? ' · ' + R.fmtNum(c.n_available, 0) + ' of ' + R.fmtNum(c.n_pairs, 0) + ' pairs' : '') + '</div>' + (extra && (c.availability === 'measured' || c.availability === 'partial') ? extra : '') + '</td>' +
        '<td class="num" data-sort-value="' + hs.median + '">' + fmtVal(hs.median) + ' <span class="muted">med</span><div class="cell-sub">mean ' + fmtVal(hs.mean) + '</div></td>' +
        '<td class="num" data-sort-value="' + cs.median + '">' + fmtVal(cs.median) + ' <span class="muted">med</span><div class="cell-sub">mean ' + fmtVal(cs.mean) + '</div></td>' +
        '<td class="num" data-sort-value="' + c.diff_median + '">' + fmtVal(c.diff_median) + (c.pct_diff_median !== null && c.pct_diff_median !== undefined ? ' <span class="muted">(' + (c.pct_diff_median > 0 ? '+' : '') + R.fmtNum(c.pct_diff_median, 1) + '%)</span>' : '') + '</td>' +
        '<td class="num">' + R.fmtNum(c.hotspot_higher, 0) + ' / ' + R.fmtNum(c.hotspot_lower, 0) + ' / ' + R.fmtNum(c.ties, 0) + '<div class="cell-sub">H&gt;C · H&lt;C · tie</div></td>' +
        '<td>' + pCell(test) + testNote + '</td>' +
        '<td>' + qCell(test) + '</td>' +
        '<td>' + avail + extra + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table" id="comparisonsTable"><thead><tr>' +
      '<th scope="col">Metric</th><th scope="col" class="num">Hotspot median</th><th scope="col" class="num">Control median</th>' +
      '<th scope="col" class="num">Difference (H − C)</th><th scope="col" class="num">Pairs H&gt;C / H&lt;C / tie</th>' +
      '<th scope="col">Wilcoxon p</th><th scope="col">BH q (FDR)</th><th scope="col">Availability</th></tr></thead><tbody>' + body + '</tbody></table>' +
      '<p class="table-hint muted small">Inferential tests: two-sided paired Wilcoxon signed-rank; q-values are Benjamini-Hochberg FDR-adjusted across all valid inferential tests. Descriptive, circular and context-only rows are shown without tests.</p>';
  }

  function renderPairsTable(p) {
    var wrap = el('pairsWrap');
    var rows = p.pairs || [];
    if (!rows.length) {
      wrap.innerHTML = '<p class="muted table-empty">' + (p.available ? 'No matched pairs satisfy the current filters.' : 'Matched control sites are unavailable.') + '</p>';
      return;
    }
    var body = rows.map(function (pr) {
      var h = pr.hotspot, c = pr.control;
      var hg = h.road_geometry || {}, cg = c.road_geometry || {};
      function infraTotal(side, key) {
        var b = (side.infra || {})[String(key)] || {};
        return ['flyover', 'foot_overbridge', 'uturn', 'bridge', 'toll_plaza', 'intersection', 'railway_crossing', 'bus_stop', 'market', 'school', 'fuel_station', 'commercial_area']
          .reduce(function (a, k) { return a + Number(b[k] || 0); }, 0);
      }
      function lcBuilding(side) {
        var lc = side.landcover || {};
        if (lc.status !== 'ok') return null;
        return (lc.shares || {}).building;
      }
      return '<tr class="clickable-row pair-row" data-pair="' + R.esc(pr.pair_id) + '" tabindex="0">' +
        '<td><strong>' + R.esc(pr.pair_id) + '</strong></td>' +
        '<td><strong>' + R.esc(h.site_id + ' ' + R.hotspotLatestLabel(h.name, h)) + '</strong><div class="cell-sub">' + R.esc(pr.district + ' · ' + R.titleCase(pr.section) + ' · ' + R.titleCase(pr.setting)) + '</div></td>' +
        '<td><span class="site-dot is-hot"></span><strong>' + R.esc(h.site_id) + '</strong><div class="cell-sub">' + R.esc(h.status_label || h.status || '') + ' · rank ' + (h.latest_rank || '—') + '</div></td>' +
        '<td><span class="site-dot is-ctl"></span><strong>' + R.esc(c.site_id) + '</strong><div class="cell-sub">' + R.esc(c.district_source === 'nominatim' ? 'Nominatim district' : 'District estimate') + '</div></td>' +
        '<td class="num">' + R.fmtKm(pr.separation_km, 2) + '</td>' +
        '<td class="num">' + R.fmtNum(h.area_crashes_all) + ' / ' + R.fmtNum(c.area_crashes_all) + '</td>' +
        '<td class="num">' + fmtVal(hg.curvature_deg_per_km) + ' / ' + fmtVal(cg.curvature_deg_per_km) + '</td>' +
        '<td class="num">' + R.fmtNum(infraTotal(h, 500)) + ' / ' + R.fmtNum(infraTotal(c, 500)) + '</td>' +
        '<td class="num">' + (lcBuilding(h) === null || lcBuilding(c) === null ? '—' : R.fmtPct(lcBuilding(h), 1) + ' / ' + R.fmtPct(lcBuilding(c), 1)) + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table" id="pairsTable"><thead><tr>' +
      '<th scope="col">Pair</th><th scope="col">Location stratum</th><th scope="col">Hotspot site</th><th scope="col">Matched control</th>' +
      '<th scope="col" class="num">Apart</th><th scope="col" class="num">Crashes 1 km (H / C)</th>' +
      '<th scope="col" class="num">Curvature °/km (H / C)</th><th scope="col" class="num">Infra 500 m (H / C)</th>' +
      '<th scope="col" class="num">Building % (H / C)</th></tr></thead><tbody>' + body + '</tbody></table>' +
      '<p class="table-hint muted small">Click any row for both site profiles.</p>';
    wrap.querySelectorAll('.pair-row').forEach(function (row) {
      row.addEventListener('click', function () { openPair(row.dataset.pair); });
      row.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') openPair(row.dataset.pair); });
    });
  }

  function renderStrata(p) {
    var wrap = el('strataWrap');
    var strata = p.strata || {};
    var specs = [
      { key: 'by_district', title: 'By district' },
      { key: 'by_section', title: 'By highway section' },
      { key: 'by_setting', title: 'By urban/rural setting' }
    ];
    wrap.innerHTML = specs.map(function (sp) {
      var rows = strata[sp.key] || [];
      var body = rows.map(function (r) {
        var h = r.hotspot || {}, c = r.control || {};
        return '<tr><td><strong>' + R.esc(r.label) + '</strong></td><td class="num">' + R.fmtNum(r.pairs) + '</td>' +
          '<td class="num">' + fmtVal(h.area_crashes_median) + ' / ' + fmtVal(c.area_crashes_median) + '</td>' +
          '<td class="num">' + fmtVal(h.curvature_median) + ' / ' + fmtVal(c.curvature_median) + '</td>' +
          '<td class="num">' + fmtVal(h.infra_500_median) + ' / ' + fmtVal(c.infra_500_median) + '</td>' +
          '<td class="num">' + (h.building_pct_median === null ? '—' : R.fmtPct(h.building_pct_median, 1)) + ' / ' + (c.building_pct_median === null ? '—' : R.fmtPct(c.building_pct_median, 1)) + '</td></tr>';
      }).join('');
      if (!body) body = '<tr><td colspan="6" class="muted">No pairs.</td></tr>';
      return '<article class="research-panel strata-panel"><h3>' + R.esc(sp.title) + '</h3>' +
        '<div class="table-scroll"><table class="data-table research-table strata-table"><thead><tr>' +
        '<th scope="col">Stratum</th><th scope="col" class="num">Pairs</th><th scope="col" class="num">Crashes 1 km</th>' +
        '<th scope="col" class="num">Curvature</th><th scope="col" class="num">Infra 500 m</th><th scope="col" class="num">Building %</th>' +
        '</tr></thead><tbody>' + body + '</tbody></table></div>' +
        '<p class="muted small">Hotspot median / control median.</p></article>';
    }).join('');
  }

  function renderUnavailable(p) {
    var wrap = el('unavailableWrap');
    var rows = p.unavailable_metrics || [];
    var body = rows.map(function (u) {
      return '<tr><td><strong>' + R.esc(u.label) + '</strong></td><td>' + R.esc(R.titleCase(u.group)) + '</td>' +
        '<td>' + R.availBadge('unavailable') + '</td><td class="small muted">' + R.esc(u.reason) + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table"><thead><tr><th scope="col">Metric</th><th scope="col">Group</th>' +
      '<th scope="col">Status</th><th scope="col">Why it is unavailable</th></tr></thead><tbody>' +
      (body || '<tr><td colspan="4" class="muted">None listed.</td></tr>') + '</tbody></table>';
  }

  function renderMethod(p) {
    var wrap = el('compareMethod');
    var cm = p.controls_meta || {};
    var m = cm.method || {};
    var counts = cm.counts || {};
    var notes = (p.notes || []).slice();
    wrap.innerHTML = '<div class="eyebrow">Matching method</div><h3>How controls were selected</h3>' +
      '<dl class="fact-list">' +
      R.popupRow('Candidates', R.esc(m.candidate_source || '—')) +
      R.popupRow('Exclusion', R.esc('At least ' + (cm.match_km !== undefined ? cm.match_km : (m.min_distance_to_hotspot_km || 2)) + ' km from every tracked hotspot site; controls at least ' + (m.min_separation_between_controls_km || 2) + ' km apart')) +
      R.popupRow('Matching', R.esc(m.matching || '—')) +
      R.popupRow('District source', R.esc(m.district_source || '—') + (cm.district_source_counts ? ' (' + Object.keys(cm.district_source_counts).map(function (k) { return k + ': ' + cm.district_source_counts[k]; }).join(', ') + ')' : '')) +
      R.popupRow('Setting proxy', R.esc(m.setting_proxy || '—')) +
      R.popupRow('Land cover', R.esc(m.landcover || '—') + (cm.landcover_status_counts ? ' (' + Object.keys(cm.landcover_status_counts).map(function (k) { return k + ': ' + cm.landcover_status_counts[k]; }).join(', ') + ')' : '')) +
      (cm.unmatched && cm.unmatched.length ? R.popupRow('Unmatched sites', R.esc(cm.unmatched.map(function (u) { return (u.site_id || 'site') + ' — ' + (u.reason || 'no district-verified control'); }).join('; '))) : '') +
      R.popupRow('Generated', R.esc(R.fmtDate(cm.generated_at))) +
      '</dl>' +
      (notes.length ? '<ul class="research-note-list">' + notes.map(function (n) { return '<li>' + R.esc(n) + '</li>'; }).join('') + '</ul>' : '');
  }

  /* --------------------------------------------------- crash-level */
  function renderCrashLevel(p) {
    var cl = p.crash_level || {};
    var section = el('crashLevelSection');
    show(section, true);
    if (el('crashLevelNote')) el('crashLevelNote').textContent = cl.note || '';
    var groups = cl.groups || [];
    var gin = find(groups, function (g) { return g.key === 'in'; }) || { deaths: 0, injuries: 0, crashes: 0, deaths_per_100_crashes: 0, mean_severity: 0, fatal_crashes: 0, shares: {} };
    var gout = find(groups, function (g) { return g.key === 'out'; }) || { deaths: 0, injuries: 0, crashes: 0, deaths_per_100_crashes: 0, mean_severity: 0, fatal_crashes: 0, shares: {} };
    var tests = cl.tests || {};
    R.kpis(el('crashLevelKpis'), [
      { label: 'Crashes inside hotspot circles', value: R.fmtNum(gin.crashes), note: R.fmtNum(gin.deaths) + ' deaths · ' + R.fmtNum(gin.injuries) + ' injuries' },
      { label: 'Crashes outside hotspot circles', value: R.fmtNum(gout.crashes), note: R.fmtNum(gout.deaths) + ' deaths · ' + R.fmtNum(gout.injuries) + ' injuries' },
      { label: 'Deaths per 100 — inside', value: R.fmtNum(gin.deaths_per_100_crashes, 1), note: 'Mean severity ' + R.fmtNum(gin.mean_severity, 2), tone: 'accent' },
      { label: 'Deaths per 100 — outside', value: R.fmtNum(gout.deaths_per_100_crashes, 1), note: 'Mean severity ' + R.fmtNum(gout.mean_severity, 2) },
      { label: 'Deaths per crash difference', html: pCell(tests.deaths_per_crash), note: 'Mann–Whitney U · descriptive only, not an inferential test' },
      { label: 'Severity difference', html: pCell(tests.severity), note: 'Mann–Whitney U · descriptive only, not an inferential test' }
    ]);

    // groups table
    var gbody = groups.map(function (g) {
      return '<tr><td>' + (g.key === 'in' ? '<span class="site-dot is-hot"></span>' : '<span class="site-dot is-ctl"></span>') + '<strong>' + R.esc(g.label) + '</strong></td>' +
        '<td class="num">' + R.fmtNum(g.crashes) + '</td><td class="num">' + R.fmtNum(g.deaths) + '</td><td class="num">' + R.fmtNum(g.injuries) + '</td>' +
        '<td class="num">' + R.fmtNum(g.fatal_crashes) + '</td><td class="num">' + R.fmtNum(g.deaths_per_100_crashes, 1) + '</td>' +
        '<td class="num">' + R.fmtNum(g.injuries_per_100_crashes, 1) + '</td><td class="num">' + R.fmtNum(g.mean_severity, 2) + '</td></tr>';
    }).join('');
    el('crashGroupsWrap').innerHTML = '<div class="table-scroll"><table class="data-table research-table"><thead><tr>' +
      '<th scope="col">Group</th><th scope="col" class="num">Crashes</th><th scope="col" class="num">Deaths</th><th scope="col" class="num">Injuries</th>' +
      '<th scope="col" class="num">Fatal crashes</th><th scope="col" class="num">Deaths / 100</th><th scope="col" class="num">Injuries / 100</th>' +
      '<th scope="col" class="num">Mean severity</th></tr></thead><tbody>' + gbody + '</tbody></table></div>';

    // tests panel
    var testDefs = [
      { key: 'category_mix', label: 'Accident-type mix (inside vs outside)' },
      { key: 'deaths_per_crash', label: 'Deaths per crash (inside vs outside)' },
      { key: 'severity', label: 'Crash severity score (inside vs outside)' }
    ];
    el('crashTestsWrap').innerHTML = '<div class="eyebrow">Descriptive group contrasts</div><h3>Inside vs outside exported circles (not inferential tests)</h3>' +
      testDefs.map(function (td) {
        var t = tests[td.key] || {};
        var stat = '';
        if (t.valid) {
          if (td.key === 'category_mix') stat = 'χ² = ' + R.fmtNum(t.chi2, 2) + ' · df ' + R.fmtNum(t.dof) + ' · descriptive p = ' + fmtP(t.p) + (t.expected_lt_5_pct !== undefined ? ' · ' + R.fmtNum(t.expected_lt_5_pct, 1) + '% cells expected &lt; 5' : '');
          else stat = (t.test || 'Mann–Whitney U') + ' · statistic ' + R.fmtNum(t.statistic, 1) + ' · descriptive p = ' + fmtP(t.p);
        } else {
          stat = t.reason || 'Not enough data for this test.';
        }
        return '<div class="test-row"><div><strong>' + R.esc(td.label) + '</strong><div class="cell-sub">' + R.esc(t.test || (td.key === 'category_mix' ? 'Chi-square test of independence' : 'Mann–Whitney U (two-sided)')) + '</div></div>' +
          '<div class="test-result">' + (t.valid ? stat : '<span class="muted">' + R.esc(stat) + '</span>') + '</div></div>';
      }).join('') +
      '<p class="muted small">Descriptive only: hotspot circles were selected for crash clustering, so these inside-vs-outside contrasts are selection-related. The p-values describe group separation and are not reported as inferential significance tests.</p>';

    // chart of mixes
    if (!gin.crashes || !gout.crashes) {
      destroyWithMessage('chartCrashMix', 'Need crashes inside and outside hotspot circles to draw the mix chart.');
    } else {
      var cats = (((p.options || {}).categories) || []);
      if (!cats.length) {
        cats = Object.keys(gin.shares || {}).map(function (k) {
          return { key: k, label: CAT_LABELS[k] || R.titleCase(k), color: CAT_COLORS[k] || '#7c8580' };
        });
      }
      R.mountChart('chartCrashMix', function () {
        return {
          type: 'bar',
          data: {
            labels: [['Inside exported', 'hotspot circles'], ['Outside exported', 'hotspot circles']],
            datasets: cats.map(function (c) {
              return {
                label: c.label, backgroundColor: c.color, stack: 'mix', barPercentage: .62, categoryPercentage: .7,
                data: [Number((gin.shares || {})[c.key] || 0), Number((gout.shares || {})[c.key] || 0)]
              };
            })
          },
          options: {
            indexAxis: 'y', responsive: true, maintainAspectRatio: false,
            plugins: {
              legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 8, font: { family: 'Inter', size: 9.5 } } },
              tooltip: Object.assign(R.tooltipStyle(), {
                mode: 'index', intersect: false,
                callbacks: { label: function (ctx) { return ctx.raw ? ' ' + ctx.dataset.label + ': ' + R.fmtPct(ctx.raw) : null; } }
              })
            },
            scales: {
              x: Object.assign({}, AXIS, { stacked: true, min: 0, max: 100, ticks: Object.assign({}, AXIS.ticks, { callback: function (v) { return v + '%'; } }) }),
              y: Object.assign({}, AXIS, { stacked: true, grid: { display: false } })
            }
          }
        };
      });
    }
  }

  function renderNotes(p) {
    var notes = (p.notes || []).slice();
    (p.unavailable_metrics || []).slice(0, 1).forEach(function () { /* already listed in unavailable table */ });
    var cm = p.controls_meta || {};
    (cm.notes || []).forEach(function (n) { if (notes.indexOf(n) < 0) notes.push(n); });
    el('compareNotes').innerHTML = notes.map(function (n) {
      return '<div class="research-note"><span class="note-dot"></span><p>' + R.esc(n) + '</p></div>';
    }).join('');
  }

  function render(p) {
    state.data = p;
    renderAlerts(p);
    renderKpis(p);
    renderMethod(p);
    renderGroupChips(p);
    renderComparisons();
    renderPairsTable(p);
    renderStrata(p);
    renderUnavailable(p);
    renderCharts(p);
    renderCrashLevel(p);
    renderNotes(p);
    if (p.available) renderMap(p);
    show(el('compareMain'), !!p.available);
  }

  function load() {
    var seq = ++state.seq;
    var sig = JSON.stringify(params());
    if (state.filterSig !== sig) {
      state.filterSig = sig;
      state.pendingRefit = true;
    }
    state.year = 'all';
    var loading = el('compareLoading');
    var errEl = el('compareError');
    var content = el('compareContent');
    show(errEl, false);
    if (!state.data) show(loading, true);
    R.api('/api/research/hotspots-vs-controls', params()).then(function (data) {
      if (seq !== state.seq) return;
      initFilters(data);
      show(loading, false);
      show(content, true);
      render(data);
      R.invalidate('compareMap');
    }).catch(function (err) {
      if (seq !== state.seq) return;
      show(loading, false);
      if (!state.data) show(content, false);
      errEl.innerHTML = '<strong>Could not load the hotspot-vs-control comparison.</strong> ' + R.esc(err && err.message ? err.message : err);
      show(errEl, true);
    });
  }

  function bind() {
    ['cDistrict', 'cSection', 'cSetting'].forEach(function (id) {
      var node = el(id);
      if (node) node.addEventListener('change', load);
    });
    var reset = el('cReset');
    if (reset) reset.addEventListener('click', function () {
      ['cDistrict', 'cSection', 'cSetting'].forEach(function (id) {
        var node = el(id);
        if (node) node.value = 'all';
      });
      load();
    });
    var chips = el('groupChips');
    if (chips) chips.addEventListener('click', function (ev) {
      var b = ev.target.closest ? ev.target.closest('.group-chip') : null;
      if (!b) return;
      state.group = b.dataset.group;
      renderGroupChips(state.data);
      renderComparisons();
    });
  }

  document.addEventListener('DOMContentLoaded', function () { bind(); load(); });
})();
