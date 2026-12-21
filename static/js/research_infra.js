/* N1 Hotspot Lab — Research module 4: accident types & road infrastructure */
(function () {
  'use strict';

  var R = window.N1Research;
  var state = { data: null, seq: 0, ready: false, defaults: null, layerOn: {}, infraGroups: [], infraGroupMap: {} };

  var AXIS = {
    grid: { color: 'rgba(225,218,203,.7)' },
    ticks: { color: '#6f7a74', font: { family: 'Inter', size: 10 } },
    border: { color: '#d2c8b4' }
  };
  var THRESH = [100, 250, 500, 1000];
  var THRESH_COLORS = { '100': '#d9a441', '250': '#e2542c', '500': '#146b5e', '1000': '#3f6d9e' };

  function el(id) { return document.getElementById(id); }
  function show(node, on) { if (node) node.hidden = !on; }
  function find(list, fn) { for (var i = 0; i < (list || []).length; i += 1) if (fn(list[i])) return list[i]; return null; }

  function fmtVal(v, digits) {
    if (v === null || v === undefined || isNaN(Number(v))) return '—';
    var d = digits === undefined ? 1 : digits;
    return R.fmtNum(Number(v), d);
  }

  function fmtP(p) {
    if (p === null || p === undefined || isNaN(Number(p))) return '—';
    p = Number(p);
    if (p < 0.0001) return '<0.0001';
    return p.toFixed(4);
  }

  function params() {
    return {
      year: el('iYear') ? el('iYear').value : 'all',
      district: el('iDistrict') ? el('iDistrict').value : 'all',
      category: el('iCategory') ? el('iCategory').value : 'all',
      hotspot: el('iHotspot') ? el('iHotspot').value : 'all',
      infra: el('iInfra') ? el('iInfra').value : 'market',
      threshold: el('iThreshold') ? el('iThreshold').value : '500'
    };
  }

  function initFilters(p) {
    if (state.ready) return;
    state.ready = true;
    var o = p.options || {};
    var f = p.filters || {};
    R.setOptions(el('iYear'), R.yearOptions(o.years), f.year !== undefined ? String(f.year) : 'all');
    R.setOptions(el('iDistrict'), [{ value: 'all', label: 'All districts' }].concat(
      (o.districts || []).map(function (d) { return { value: d.value, label: d.label + ' · ' + d.crashes + ' crashes' }; })), f.district || 'all');
    R.setOptions(el('iCategory'), [{ value: 'all', label: 'All categories' }].concat(
      (o.categories || []).map(function (c) { return { value: c.key, label: c.label }; })), f.category || 'all');
    R.setOptions(el('iHotspot'), (o.hotspot || []).map(function (h) { return { value: h.value, label: h.label }; }), f.hotspot || 'all');
    R.setOptions(el('iInfra'), (o.infra_types || []).map(function (t) {
      var raw = (t.raw_mapped_count !== undefined && t.raw_mapped_count !== null && t.raw_mapped_count !== t.mapped_count)
        ? ' · ' + t.raw_mapped_count + ' raw OSM' : '';
      return { value: t.key, label: t.label + ' · ' + t.mapped_count + ' physical mapped' + raw + (t.low_coverage ? ' (low coverage)' : '') };
    }), f.infra || 'market');
    R.setOptions(el('iThreshold'), (o.thresholds || []).map(function (t) { return { value: String(t.value), label: t.label }; }), String(f.threshold || 500));
    state.defaults = {
      year: 'all', district: 'all', category: 'all', hotspot: 'all',
      infra: 'market', threshold: '500'
    };
  }

  /* ------------------------------------------------------------ KPIs */
  function renderKpis(p) {
    var h = p.headline || {};
    var cards;
    if (!p.available) {
      cards = [
        { label: 'Crashes in view', value: R.fmtNum(h.crashes_in_view), note: R.fmtNum(h.spatial_crashes_used) + ' have usable coordinates' },
        { label: 'Infrastructure snapshot', value: 'Unavailable', note: 'OSM snapshot missing or unreadable' },
        { label: 'Excluded untrusted geocodes', value: R.fmtNum(h.excluded_untrusted), note: 'Never used in spatial statistics' }
      ];
      R.kpis(el('infraKpis'), cards);
      return;
    }
    cards = [
      { label: 'Spatial crashes used', value: R.fmtNum(h.spatial_crashes_used),
        note: R.fmtNum(h.crashes_in_view) + ' in view · ' + R.fmtNum((h.excluded_untrusted || 0) + (h.excluded_invalid_coordinates || 0)) + ' excluded' },
      { label: 'Near ' + R.esc(p.selected ? p.selected.label.toLowerCase() : 'features') + ' ≤ ' + R.fmtNum(h.selected_threshold_m) + ' m',
        value: R.fmtNum(h.near_crashes), note: R.fmtPct(h.near_share_pct) + ' of mapped crashes', tone: 'accent' },
      { label: 'Deaths near (≤ ' + R.fmtNum(h.selected_threshold_m) + ' m)', value: R.fmtNum(h.near_deaths), note: R.fmtNum(h.near_injuries) + ' injuries recorded' },
      { label: 'Physical ' + R.esc((find((p.options || {}).infra_types, function (t) { return t.key === h.selected_infra; }) || {}).short || 'features') + ' mapped (deduped)',
        value: R.fmtNum(h.selected_infra_mapped_count),
        note: h.selected_infra_low_coverage ? 'Low OSM coverage — read with caution' : 'OSM physical features, not a field inventory' },
      { label: 'Median distance to nearest', value: h.selected_infra_mapped_count ? R.fmtKm((p.selected || {}).median_nearest_km, 2) : '—',
        note: 'Straight-line crash-to-feature distance' },
      { label: 'Built-year coverage', value: R.esc(h.selected_year_missing ? 'No data for ' + p.filters.year : (h.coverage_note || '—')),
        note: p.filters.year !== 'all' && !h.selected_year_missing ? 'Year filter: ' + p.filters.year : 'Year filter: all built years' }
    ];
    R.kpis(el('infraKpis'), cards);
  }

  /* ---------------------------------------------------------- alerts */
  function renderAlerts(p) {
    var h = p.headline || {};
    var box = el('infraAlerts');
    var html = '';
    if (!p.available) {
      html += R.notice('danger', '<strong>Infrastructure snapshot unavailable.</strong> ' + R.esc(p.reason || 'data/research/infrastructure_osm.json is missing.') +
        ' Run <code>python research_osm_fetch.py</code> to fetch the OSM snapshot; spatial statistics cannot be computed without it.');
      box.innerHTML = html;
      return;
    }
    if (h.selected_year_missing) {
      html += R.notice('warn', '<strong>No built crash dataset covers ' + R.esc(p.filters.year) + '.</strong> The view is empty for that year — nothing is estimated. Other built years remain available.');
    }
    var s = p.selected || {};
    if (s.low_coverage) {
      html += R.notice('warn', '<strong>' + R.esc(s.label) + ' have low OSM mapping coverage.</strong> ' + R.esc(s.coverage_note || '') +
        ' Near counts are a lower bound and only reflect what is mapped.');
    }
    if (h.spatial_crashes_used && s.mix_test && s.mix_test.valid) {
      var sig = Number(s.mix_test.p) < 0.05;
      html += R.notice('info', '<strong>Accident-type mix near vs far (exploratory χ²):</strong> χ² = ' + R.fmtNum(s.mix_test.chi2, 2) +
        ', df = ' + R.fmtNum(s.mix_test.dof) + ', p = ' + fmtP(s.mix_test.p) + (sig ? ' — a difference is suggested, but this is spatial association only, not causation.' : ' — no clear difference detected at p &lt; 0.05.') +
        ' ' + R.esc(s.mix_test.note || ''));
    }
    if (!h.spatial_crashes_used && !h.selected_year_missing) {
      html += R.notice('info', 'No geocoded (trusted) crashes are in the current view.');
    } else if (h.spatial_crashes_used && !h.near_crashes && !h.selected_year_missing) {
      html += R.notice('info', 'No crashes in this view lie within ' + R.fmtNum(h.selected_threshold_m) + ' m of a mapped ' +
        R.esc((find((p.options || {}).infra_types, function (t) { return t.key === h.selected_infra; }) || {}).short || 'feature') + '.');
    }
    box.innerHTML = html;
    var note = el('infraFilterNote');
    if (note) {
      note.textContent = 'Distances are straight-line from crash coordinates to the nearest mapped feature of each type. The year filter applies to the view, tables and map; the yearly trend deliberately ignores it.';
    }
  }

  /* ------------------------------------------------------------- map */
  function featureGeometryParts(f) {
    if (f && f.parts && f.parts.length) return f.parts;
    if (f && f.coords && f.coords.length) return [{ type: f.geometry_type || 'point', coords: f.coords }];
    return [{ type: 'point', coords: [[f.lat, f.lon]] }];
  }

  var MAP_PANES = [
    { name: 'infraFarPane', z: 410 },
    { name: 'crashFarPane', z: 415 },
    { name: 'crashNearPane', z: 425 },
    { name: 'infraSelPane', z: 435 }
  ];

  function ensureMapPanes(map) {
    MAP_PANES.forEach(function (pd) {
      if (!map.getPane(pd.name)) {
        var pane = map.createPane(pd.name);
        pane.style.zIndex = String(pd.z);
      }
    });
  }

  function clearInfraGroups(reg) {
    (state.infraGroups || []).forEach(function (g) {
      if (reg && reg.map && reg.map.hasLayer(g)) reg.map.removeLayer(g);
    });
    state.infraGroups = [];
    state.infraGroupMap = {};
  }

  function featureLabel(f, meta) {
    var typeName = (meta && (meta.short || meta.label)) || f.subtype || 'Mapped feature';
    return R.esc(typeName + ': ' + (f.name || f.subtype || 'mapped feature') +
      (f.osm_id ? ' · OSM ' + (f.osm_type || 'element') + '/' + f.osm_id : '') +
      (f.n_members && f.n_members > 1 ? ' · ' + f.n_members + ' merged OSM members' : ''));
  }

  function addMappedFeature(layer, f, meta, isSelected, fitPts) {
    var parts = featureGeometryParts(f);
    var color = (meta && meta.color) || '#146b5e';
    var pane = isSelected ? 'infraSelPane' : 'infraFarPane';
    var label = featureLabel(f, meta);
    parts.forEach(function (part) {
      var type = String((part && (part.type || part.geometry_type)) || f.geometry_type || 'point').toLowerCase();
      var raw = (part && part.coords) || (part && part.length ? part : null) || f.coords || [[f.lat, f.lon]];
      var latlngs = raw.map(function (c) { return [Number(c[0]), Number(c[1])]; });
      latlngs.forEach(function (ll) { fitPts.push(ll); });
      var shape;
      if (type === 'polygon' && latlngs.length >= 3) {
        if (isSelected) {
          L.polygon(latlngs, { pane: pane, color: '#ffffff', weight: 4.2, opacity: .55, fill: false, interactive: false }).addTo(layer);
        }
        shape = L.polygon(latlngs, {
          pane: pane, color: color, weight: isSelected ? 2.2 : 1.6,
          opacity: isSelected ? .96 : .85, fillColor: color,
          fillOpacity: isSelected ? .40 : .20, interactive: true
        });
      } else if (type === 'line' && latlngs.length >= 2) {
        if (isSelected) {
          L.polyline(latlngs, { pane: pane, color: '#ffffff', weight: 6.2, opacity: .55, interactive: false }).addTo(layer);
        }
        shape = L.polyline(latlngs, {
          pane: pane, color: color, weight: isSelected ? 3.4 : 2.3,
          opacity: isSelected ? .98 : .82, interactive: true
        });
      } else {
        shape = L.circleMarker(latlngs[0], {
          pane: pane, radius: isSelected ? 5.6 : 3.9, color: '#ffffff',
          weight: isSelected ? 1.8 : 1.0, opacity: isSelected ? 1 : .9,
          fillColor: color, fillOpacity: isSelected ? .98 : .82, interactive: true
        });
      }
      shape.bindTooltip(label, { direction: 'top', sticky: true });
      layer.addLayer(shape);
    });
  }

  function layerShape(features) {
    var kinds = {};
    (features || []).forEach(function (f) {
      if (f.geometry_type) kinds[f.geometry_type] = true;
    });
    if (kinds.polygon) return 'is-polygon';
    if (kinds.line) return 'is-line';
    return 'is-point';
  }

  function fallbackInfraLayers(p, m) {
    var types = (p.options || {}).infra_types || [];
    var sel = m.selected_infra;
    return types.map(function (t) {
      return {
        key: t.key, label: t.label, short: t.short, color: t.color || '#146b5e',
        low_coverage: t.low_coverage, mapped_count: t.mapped_count,
        features: t.key === sel ? (m.infra_features || []) : []
      };
    });
  }

  function renderLegend(reg, p, layersData, selKey, thr) {
    var wrap = el('infraMapLegend');
    if (!wrap) return;
    var items = layersData.map(function (layerMeta) {
      var key = layerMeta.key;
      var on = state.layerOn[key] !== false;
      var shape = layerShape(layerMeta.features);
      var color = layerMeta.color || '#146b5e';
      var isSel = key === selKey;
      var label = layerMeta.short || layerMeta.label || key;
      var title = (layerMeta.label || label) + ' · ' + R.fmtNum(layerMeta.mapped_count) + ' mapped physical features' +
        (layerMeta.low_coverage ? ' · low OSM coverage' : '');
      return '<div class="infra-legend-item' + (isSel ? ' is-selected' : '') + '" title="' + R.esc(title) + '">' +
        '<input type="checkbox" id="infraLayer_' + R.esc(key) + '" data-layer="' + R.esc(key) + '"' + (on ? ' checked' : '') +
        ' aria-label="Show ' + R.esc(label) + ' on the map">' +
        '<label for="infraLayer_' + R.esc(key) + '"><span class="infra-swatch ' + shape + '" style="--swatch:' + R.esc(color) + '"></span>' +
        '<span class="infra-legend-name">' + R.esc(label) + (layerMeta.low_coverage ? ' <span class="infra-legend-dagger" title="Low OSM coverage">†</span>' : '') + '</span></label>' +
        '<button type="button" class="infra-legend-count" data-pick="' + R.esc(key) + '" title="Highlight ' + R.esc(label.toLowerCase()) +
        ' and reload nearby crash counts">' + R.fmtNum(layerMeta.mapped_count) + '</button></div>';
    }).join('');
    wrap.innerHTML = '<div class="infra-legend-head"><span class="eyebrow">Map layers &amp; legend</span>' +
      '<span class="muted small">All 12 mapped infrastructure types are drawn; the selected type is highlighted. Tick to show/hide; click a count to select.</span></div>' +
      '<div class="infra-legend-grid">' + items + '</div>' +
      '<div class="infra-legend-crashes">' +
      '<span class="legend-item"><i class="crash-swatch is-near"></i>Crashes within ' + R.fmtNum(thr) + ' m</span>' +
      '<span class="legend-item"><i class="crash-swatch is-far"></i>Crashes farther away</span>' +
      '<span class="legend-item muted"><span class="infra-legend-dagger">†</span> low OSM coverage</span></div>';

    Array.prototype.forEach.call(wrap.querySelectorAll('input[data-layer]'), function (box) {
      box.addEventListener('change', function () {
        var key = box.getAttribute('data-layer');
        state.layerOn[key] = box.checked;
        var grp = state.infraGroupMap[key];
        if (!grp || !reg) return;
        if (box.checked) reg.map.addLayer(grp);
        else if (reg.map.hasLayer(grp)) reg.map.removeLayer(grp);
      });
    });
    Array.prototype.forEach.call(wrap.querySelectorAll('button[data-pick]'), function (btn) {
      btn.addEventListener('click', function () { selectInfra(btn.getAttribute('data-pick'), true); });
    });
  }

  function selectInfra(key, scrollToMap) {
    if (!el('iInfra') || !key) return;
    el('iInfra').value = key;
    load();
    if (scrollToMap) {
      var mapEl = el('infraMap');
      if (mapEl && mapEl.scrollIntoView) mapEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function renderMap(p) {
    var reg = R.getMap('infraMap');
    if (!reg) return;
    ensureMapPanes(reg.map);
    clearInfraGroups(reg);
    var m = p.map || {};
    var crashes = m.crashes || [];
    var features = m.infra_features || [];
    var layersData = (m.infra_layers && m.infra_layers.length) ? m.infra_layers : fallbackInfraLayers(p, m);
    var thr = p.headline.selected_threshold_m;
    var selKey = m.selected_infra;
    var selMeta = find((p.options || {}).infra_types, function (t) { return t.key === selKey; }) ||
      { short: 'Feature', label: p.headline.selected_infra_label || 'features' };

    var nearLayer = L.layerGroup(), farLayer = L.layerGroup();
    crashes.forEach(function (cr) {
      if (cr.near) {
        var mk = L.circleMarker([cr.lat, cr.lon], {
          pane: 'crashNearPane', radius: 4.6, color: '#fff', weight: 1.1, fillColor: '#ff552e', fillOpacity: .90
        });
        mk.bindPopup(popupHtml(cr, thr, selMeta));
        nearLayer.addLayer(mk);
      } else {
        var far = L.circleMarker([cr.lat, cr.lon], {
          pane: 'crashFarPane', radius: 3, stroke: false, fillColor: '#cbd5e1', fillOpacity: .48
        });
        far.bindPopup(popupHtml(cr, thr, selMeta));
        farLayer.addLayer(far);
      }
    });
    var crashLayers = {};
    crashLayers['Crashes within threshold'] = nearLayer;
    crashLayers['Crashes farther away'] = farLayer;
    R.setMapLayers(reg, crashLayers, Object.keys(crashLayers));

    var fitPts = [];
    var ordered = layersData.slice().sort(function (a, b) {
      return (a.key === selKey ? 1 : 0) - (b.key === selKey ? 1 : 0);
    });
    ordered.forEach(function (layerMeta) {
      var isSel = layerMeta.key === selKey;
      var grp = L.layerGroup();
      (layerMeta.features || []).forEach(function (f) {
        addMappedFeature(grp, f, layerMeta, isSel, fitPts);
      });
      state.infraGroups.push(grp);
      state.infraGroupMap[layerMeta.key] = grp;
      if (state.layerOn[layerMeta.key] !== false) grp.addTo(reg.map);
    });

    // Fit to the crashes in view (so filters zoom the map); if there are no
    // crashes in view (e.g. an unbuilt year), fall back to all mapped features.
    var coords = [];
    crashes.forEach(function (cr) { coords.push([cr.lat, cr.lon]); });
    if (!coords.length) coords = fitPts.slice();
    if (coords.length) R.fitBounds(reg, coords, { padding: [26, 26], maxZoom: 12 });
    else reg.map.setView([23.4, 90.9], 8);

    renderLegend(reg, p, layersData, selKey, thr);

    if (el('infraMapTitle')) el('infraMapTitle').textContent = 'All mapped infrastructure types with ' + selMeta.label.toLowerCase() + ' highlighted';

    // side card
    var side = el('infraSide');
    var row = find(p.infra_table || [], function (r) { return r.key === m.selected_infra; });
    var nn = (row && row.nearest_km) || {};
    var s = p.selected || {};
    var mix = s.mix_test || {};
    var nearBlock = row ? row.near[String(thr)] : null;
    var rawCount = row && row.raw_mapped_count !== undefined && row.raw_mapped_count !== null ? row.raw_mapped_count : null;
    side.innerHTML = '<div class="side-card-head">' +
      '<div class="eyebrow">Selected infrastructure</div>' +
      '<h3>' + R.esc(s.label || selMeta.label) + '</h3>' +
      '<p class="muted small">' + (s.low_coverage ? '<span class="data-pill is-partial">Low OSM coverage</span> ' : '<span class="data-pill is-measured">OSM mapped</span> ') +
      'Threshold: <strong>' + R.fmtNum(thr) + ' m</strong></p></div>' +
      '<dl class="fact-list">' +
      R.popupRow('All mapped types on map', R.fmtNum(m.all_infra_mapped_total) + ' <span class="muted">across ' + R.fmtNum(layersData.length) + ' types</span>') +
      R.popupRow('Physical mapped features (OSM)', R.fmtNum(m.infra_mapped_total) + ' <span class="muted">in snapshot' + (rawCount !== null ? ' · ' + R.fmtNum(rawCount) + ' raw OSM elements' : '') + '</span>') +
      R.popupRow('Crashes within threshold', R.fmtNum(s.near_crashes) + ' <span class="muted">(' + R.fmtPct(p.headline.near_share_pct) + ' of mapped crashes)</span>') +
      R.popupRow('Deaths · injuries near', R.fmtNum((nearBlock || {}).deaths) + ' · ' + R.fmtNum((nearBlock || {}).injuries)) +
      R.popupRow('Median nearest distance', nn.median === null || nn.median === undefined ? '—' : R.fmtKm(nn.median, 2) +
        (nn.p25 !== null && nn.p25 !== undefined ? ' <span class="muted">(IQR ' + R.fmtKm(nn.p25, 2) + ' – ' + R.fmtKm(nn.p75, 2) + ')</span>' : '')) +
      R.popupRow('Mean nearest distance', nn.mean === null || nn.mean === undefined ? '—' : R.fmtKm(nn.mean, 2)) +
      '</dl>' +
      '<p class="muted small coverage-note">' + R.esc(row ? row.coverage_note : '') + ' Mapped features are drawn with their real OSM point, line or polygon geometry; all infrastructure types are drawn on the map and the selected type is highlighted. Distances are exact great-circle distances to that geometry.</p>' +
      (mix.valid ? '<div class="mix-test"><span class="eyebrow">Accident-type mix test</span><p>χ² = ' + R.fmtNum(mix.chi2, 2) + ' · df ' + R.fmtNum(mix.dof) +
        ' · p = ' + fmtP(mix.p) + '</p><p class="muted small">Compares categories within ' + R.fmtNum(thr) + ' m with those farther away. ' + R.esc(mix.note || '') + '</p></div>' : '') +
      '<p class="muted small">' + R.esc(s.mix_test_note || '') + '</p>';
  }

  function popupHtml(cr, thr, selMeta) {
    return '<div class="research-popup">' +
      R.popupRow('Crash category', R.esc(cr.category_label || cr.category)) +
      R.popupRow('Year', R.esc(cr.year)) +
      R.popupRow('District', R.esc(cr.district || '—')) +
      R.popupRow('Deaths · injuries', R.fmtNum(cr.deaths) + ' · ' + R.fmtNum(cr.injuries)) +
      R.popupRow('Nearest ' + R.esc(selMeta.short.toLowerCase()), cr.nearest_km === null ? '—' : R.fmtKm(cr.nearest_km, 3)) +
      R.popupRow('Status', cr.near ? 'Within ' + R.fmtNum(thr) + ' m' : 'Farther than ' + R.fmtNum(thr) + ' m') +
      R.popupRow('Place', R.esc(cr.place || '—')) + '</div>';
  }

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
    var h = p.headline || {};
    var s = p.selected || {};
    var thr = h.selected_threshold_m;
    var types = (p.options || {}).infra_types || [];
    var selRow = find(p.infra_table || [], function (r) { return r.key === h.selected_infra; });
    var selMeta = find(types, function (t) { return t.key === h.selected_infra; }) || { short: 'Feature', label: 'features' };

    if (el('proxTitle')) el('proxTitle').textContent = 'Crashes near ' + selMeta.label.toLowerCase() + ' by threshold';
    if (el('proxSub')) el('proxSub').textContent = R.fmtNum(h.spatial_crashes_used) + ' mapped crashes in view · straight-line distance';
    if (el('shareTitle')) el('shareTitle').textContent = 'Crashes within ' + R.fmtNum(thr) + ' m by infrastructure type';
    if (el('mixTitle')) el('mixTitle').textContent = 'Accident-type mix near vs far';
    if (el('mixSub')) el('mixSub').textContent = 'Within ' + R.fmtNum(thr) + ' m of ' + selMeta.label.toLowerCase() + ' vs farther away' +
      (s.mix_test && s.mix_test.valid ? ' · χ² p = ' + fmtP(s.mix_test.p) : '');
    if (el('trendTitle')) el('trendTitle').textContent = 'Yearly trend near ' + selMeta.label.toLowerCase();
    if (el('trendSub')) el('trendSub').textContent = 'Crashes within each threshold by year (year filter not applied)';

    // 1. proximity profile for selected type
    if (!selRow) {
      destroyWithMessage('chartProxProfile', 'No infrastructure data for this selection.');
      destroyWithMessage('chartInfraShare', 'No infrastructure data for this selection.');
      destroyWithMessage('chartInfraMix', 'No infrastructure data for this selection.');
      destroyWithMessage('chartInfraTrend', 'No infrastructure data for this selection.');
      return;
    }
    R.mountChart('chartProxProfile', function () {
      return {
        type: 'bar',
        data: {
          labels: THRESH.map(function (t) { return '≤ ' + (t >= 1000 ? '1 km' : t + ' m'); }),
          datasets: [{
            label: 'Crashes within threshold',
            data: THRESH.map(function (t) { return selRow.near[String(t)].crashes; }),
            backgroundColor: THRESH.map(function (t) { return Number(t) === Number(thr) ? '#e2542c' : '#f1b7a5'; }),
            borderRadius: 5, barPercentage: .62, categoryPercentage: .72
          }]
        },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: Object.assign(R.tooltipStyle(), {
              callbacks: {
                label: function (ctx) {
                  var nb = selRow.near[String(THRESH[ctx.dataIndex])];
                  return ' ' + R.fmtNum(nb.crashes) + ' crashes (' + R.fmtPct(nb.share_pct) + ') · ' + R.fmtNum(nb.deaths) + ' deaths · ' + R.fmtNum(nb.injuries) + ' injuries';
                }
              }
            })
          },
          scales: {
            x: Object.assign({}, AXIS, { grid: { display: false } }),
            y: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) })
          }
        }
      };
    });

    // 2. share near selected threshold by type
    R.mountChart('chartInfraShare', function () {
      var rows = (p.infra_table || []).slice();
      return {
        type: 'bar',
        data: {
          labels: rows.map(function (r) { return r.short + (r.low_coverage ? ' †' : ''); }),
          datasets: [{
            label: 'Share of mapped crashes within ' + thr + ' m',
            data: rows.map(function (r) { return r.near[String(thr)].share_pct; }),
            backgroundColor: rows.map(function (r) {
              if (r.key === h.selected_infra) return '#e2542c';
              return r.low_coverage ? '#d9a441' : '#146b5e';
            }),
            borderRadius: 3, barPercentage: .74, categoryPercentage: .76
          }]
        },
        options: {
          indexAxis: 'y', responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { display: false },
            tooltip: Object.assign(R.tooltipStyle(), {
              callbacks: {
                label: function (ctx) {
                  var r = rows[ctx.dataIndex];
                  var nb = r.near[String(thr)];
                  return ' ' + R.fmtPct(nb.share_pct) + ' — ' + R.fmtNum(nb.crashes) + ' of ' + R.fmtNum(h.spatial_crashes_used) + ' mapped crashes · ' + R.fmtNum(r.mapped_count) + ' features mapped' +
                    (r.low_coverage ? ' · low OSM coverage' : '');
                }
              }
            })
          },
          scales: {
            x: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { callback: function (v) { return v + '%'; } }) }),
            y: Object.assign({}, AXIS, { grid: { display: false }, ticks: Object.assign({}, AXIS.ticks, { font: { family: 'Inter', size: 9.5 } }) })
          }
        }
      };
    });

    // 3. mix near vs far (100% stacked)
    var byCat = p.by_category || [];
    var allRow = find(byCat, function (r) { return r.key === 'all'; });
    var catDefs = ((p.options || {}).categories || []);
    var nearTotal = allRow ? allRow.near_crashes : 0;
    var allTotal = allRow ? allRow.all_crashes : 0;
    var farTotal = allTotal - nearTotal;
    if (!allTotal || !nearTotal || !farTotal) {
      destroyWithMessage('chartInfraMix', 'Need crashes both within and beyond ' + thr + ' m to compare the accident-type mix.');
    } else {
      R.mountChart('chartInfraMix', function () {
        return {
          type: 'bar',
          data: {
            labels: ['Within ' + thr + ' m (' + R.fmtNum(nearTotal) + ')', 'Farther away (' + R.fmtNum(farTotal) + ')'],
            datasets: catDefs.map(function (c) {
              var row = find(byCat, function (r) { return r.key === c.key; }) || { near_crashes: 0, all_crashes: 0 };
              var nearShare = 100 * row.near_crashes / nearTotal;
              var farShare = 100 * (row.all_crashes - row.near_crashes) / farTotal;
              return {
                label: c.label, backgroundColor: c.color, stack: 'mix', barPercentage: .58, categoryPercentage: .68,
                data: [Number(nearShare.toFixed(1)), Number(farShare.toFixed(1))],
                _counts: [row.near_crashes, row.all_crashes - row.near_crashes]
              };
            })
          },
          options: {
            indexAxis: 'y', responsive: true, maintainAspectRatio: false,
            plugins: {
              legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 8, font: { family: 'Inter', size: 9.5 } } },
              tooltip: Object.assign(R.tooltipStyle(), {
                mode: 'index', intersect: false,
                callbacks: {
                  label: function (ctx) {
                    if (!ctx.raw) return null;
                    var cnt = ctx.dataset._counts ? ctx.dataset._counts[ctx.dataIndex] : null;
                    return ' ' + ctx.dataset.label + ': ' + R.fmtPct(ctx.raw) + (cnt !== null ? ' (' + R.fmtNum(cnt) + ' crashes)' : '');
                  }
                }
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

    // 4. yearly trend by threshold
    var tr = p.trend;
    if (!tr || !tr.thresholds) {
      destroyWithMessage('chartInfraTrend', 'Trend unavailable.');
    } else {
      R.mountChart('chartInfraTrend', function () {
        return {
          type: 'line',
          data: {
            labels: tr.labels || [],
            datasets: THRESH.map(function (t) {
              var block = tr.thresholds[String(t)] || {};
              var isSel = Number(t) === Number(thr);
              return {
                label: '≤ ' + (t >= 1000 ? '1 km' : t + ' m'),
                data: block.near || [],
                borderColor: THRESH_COLORS[String(t)], backgroundColor: THRESH_COLORS[String(t)],
                borderWidth: isSel ? 2.8 : 1.7, pointRadius: isSel ? 3.4 : 2.2, pointHoverRadius: 4.5,
                pointBackgroundColor: '#fff', tension: .28, spanGaps: false,
                _deaths: block.near_deaths, _injuries: block.near_injuries, _total: block.total
              };
            })
          },
          options: {
            responsive: true, maintainAspectRatio: false,
            plugins: {
              legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 9, font: { family: 'Inter', size: 10 } } },
              tooltip: Object.assign(R.tooltipStyle(), {
                mode: 'index', intersect: false,
                callbacks: {
                  title: function (items) {
                    var i = items.length ? items[0].dataIndex : 0;
                    return (tr.labels || [])[i] + ((tr.available || [])[i] ? ' · ' + R.fmtNum(((tr.thresholds['500'] || {}).total || [])[i]) + ' crashes in view' : ' · No data');
                  },
                  label: function (ctx) {
                    if (ctx.raw === null || ctx.raw === undefined) return null;
                    var d = ctx.dataset._deaths ? ctx.dataset._deaths[ctx.dataIndex] : null;
                    var inj = ctx.dataset._injuries ? ctx.dataset._injuries[ctx.dataIndex] : null;
                    return ' ' + ctx.dataset.label + ': ' + R.fmtNum(ctx.raw) + ' crashes' + (d !== null && d !== undefined ? ' · ' + R.fmtNum(d) + ' deaths · ' + R.fmtNum(inj) + ' injuries' : '');
                  }
                }
              })
            },
            scales: {
              x: Object.assign({}, AXIS, { grid: { display: false } }),
              y: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) })
            }
          }
        };
      });
    }
  }

  /* ---------------------------------------------------------- tables */
  function renderInfraTable(p) {
    var wrap = el('infraTableWrap');
    var rows = p.infra_table || [];
    var thr = String((p.headline || {}).selected_threshold_m || 500);
    if (!rows.length) {
      wrap.innerHTML = '<p class="muted table-empty">Infrastructure data unavailable.</p>';
      return;
    }
    var head = '<thead><tr><th scope="col">Infrastructure type</th>' + R.sortableHead('Mapped (OSM)', 'num') +
      R.sortableHead('Nearest median', 'num') + R.sortableHead('IQR', 'num') +
      THRESH.map(function (t) {
        return R.sortableHead((t >= 1000 ? '1 km' : t + ' m'), 'num', String(t) === thr ? 'selected-col' : '');
      }).join('') + '</tr></thead>';
    var body = rows.map(function (r) {
      var nn = r.nearest_km || {};
      var tds = THRESH.map(function (t) {
        var nb = r.near[String(t)] || {};
        return '<td class="num' + (String(t) === thr ? ' selected-col' : '') + '" data-sort-value="' + (nb.crashes || 0) + '">' +
          '<strong>' + R.fmtNum(nb.crashes) + '</strong><div class="cell-sub">' + R.fmtPct(nb.share_pct) + ' · ' + R.fmtNum(nb.deaths) + ' deaths</div></td>';
      }).join('');
      return '<tr class="clickable-row infra-row' + (r.key === p.headline.selected_infra ? ' is-selected-row' : '') + '" data-infra="' + R.esc(r.key) + '" tabindex="0">' +
        '<td><strong>' + R.esc(r.label) + '</strong>' + (r.low_coverage ? ' <span class="data-pill is-partial">Low coverage</span>' : '') +
        '<div class="cell-sub">' + R.esc(r.coverage_note || '') + '</div></td>' +
        '<td class="num" data-sort-value="' + r.mapped_count + '">' + R.fmtNum(r.mapped_count) +
        (r.raw_mapped_count !== undefined && r.raw_mapped_count !== null && r.raw_mapped_count !== r.mapped_count
          ? '<div class="cell-sub">' + R.fmtNum(r.raw_mapped_count) + ' raw → ' + R.fmtNum(r.mapped_count) + ' physical</div>'
          : '<div class="cell-sub">physical features</div>') + '</td>' +
        '<td class="num" data-sort-value="' + (nn.median === null || nn.median === undefined ? -1 : nn.median) + '">' + (nn.median === null || nn.median === undefined ? '—' : R.fmtKm(nn.median, 2)) + '</td>' +
        '<td class="num small muted">' + (nn.p25 === null || nn.p25 === undefined ? '—' : R.fmtKm(nn.p25, 1) + ' – ' + R.fmtKm(nn.p75, 1)) + '</td>' +
        tds + '</tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table" id="infraTable"><thead>' + head + '</thead><tbody>' + body + '</tbody></table>' +
      '<p class="table-hint muted small">Click a row to select that infrastructure type. Counts are crashes within straight-line distance of the nearest mapped feature; “deaths” is deaths on those crashes.</p>';
    R.enableSorting(el('infraTable'));
    Array.prototype.forEach.call(wrap.querySelectorAll('tr.infra-row'), function (row) {
      function pick() { selectInfra(row.dataset.infra, true); }
      row.addEventListener('click', pick);
      row.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') pick(); });
    });
  }

  function renderByCategory(p) {
    var wrap = el('byCategoryWrap');
    var rows = p.by_category || [];
    var s = p.selected || {};
    var selMeta = find((p.options || {}).infra_types, function (t) { return t.key === (p.headline || {}).selected_infra; }) || { short: 'feature' };
    var thr = (p.headline || {}).selected_threshold_m;
    if (el('byCategoryTitle')) el('byCategoryTitle').textContent = 'Accident categories within ' + R.fmtNum(thr) + ' m of ' + selMeta.label.toLowerCase();
    if (el('byCategoryAside')) el('byCategoryAside').textContent = 'Counts are crashes of each accident category; “share of category near” is the percentage of that category lying within the threshold. χ² tests the category mix vs farther away (exploratory).';
    if (!rows.length) {
      wrap.innerHTML = '<p class="muted table-empty">No category breakdown available.</p>';
      return;
    }
    var body = rows.map(function (r) {
      var isAll = r.key === 'all';
      return '<tr' + (isAll ? ' class="row-total"' : '') + '>' +
        '<td>' + (isAll ? '<strong>All crashes</strong>' : '<span class="cat-dot" style="background:' + R.esc(r.color) + '"></span>' + R.esc(r.label)) + '</td>' +
        '<td class="num" data-sort-value="' + r.all_crashes + '">' + R.fmtNum(r.all_crashes) + ' <span class="muted">(' + R.fmtPct(r.all_share_pct) + ')</span></td>' +
        '<td class="num" data-sort-value="' + r.near_crashes + '"><strong>' + R.fmtNum(r.near_crashes) + '</strong></td>' +
        '<td class="num" data-sort-value="' + r.share_of_category_near_pct + '">' + R.fmtPct(r.share_of_category_near_pct) + '</td>' +
        '<td class="num" data-sort-value="' + r.near_within_100m + '">' + R.fmtNum(r.near_within_100m) + '</td>' +
        '<td class="num" data-sort-value="' + r.near_deaths + '">' + R.fmtNum(r.near_deaths) + ' <span class="muted">/ ' + R.fmtNum(r.all_deaths) + '</span></td>' +
        '<td class="num" data-sort-value="' + r.near_injuries + '">' + R.fmtNum(r.near_injuries) + '</td>' +
        '<td class="num" data-sort-value="' + r.near_fatal_crashes + '">' + R.fmtNum(r.near_fatal_crashes) + '</td>' +
        '<td class="num" data-sort-value="' + (r.median_nearest_km === null ? -1 : r.median_nearest_km) + '">' + (r.median_nearest_km === null ? '—' : R.fmtKm(r.median_nearest_km, 3)) + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table" id="byCategoryTable"><thead><tr>' +
      '<th scope="col">Accident category</th>' + R.sortableHead('All crashes in view', 'num') + R.sortableHead('Near ≤ ' + thr + ' m', 'num') +
      R.sortableHead('Share of category near', 'num') + R.sortableHead('Near ≤ 100 m', 'num') +
      R.sortableHead('Deaths near / all', 'num') + R.sortableHead('Injuries near', 'num') + R.sortableHead('Fatal crashes near', 'num') +
      R.sortableHead('Median nearest distance', 'num') + '</tr></thead><tbody>' + body + '</tbody></table>';
    R.enableSorting(el('byCategoryTable'));
  }

  function renderGeography(p) {
    var thr = (p.headline || {}).selected_threshold_m;
    var dwrap = el('byDistrictWrap');
    var drows = (p.by_district || []).slice();
    var dbody = drows.map(function (r) {
      return '<tr><td><strong>' + R.esc(r.district) + '</strong></td><td class="num">' + R.fmtNum(r.crashes) + '</td>' +
        '<td class="num">' + R.fmtNum(r.near_crashes) + '</td><td class="num">' + R.fmtPct(r.near_share_pct) + '</td>' +
        '<td class="num">' + R.fmtNum(r.deaths) + '</td><td class="num">' + R.fmtNum(r.near_deaths) + '</td>' +
        '<td class="num">' + (r.median_nearest_km === null ? '—' : R.fmtKm(r.median_nearest_km, 2)) + '</td></tr>';
    }).join('') || '<tr><td colspan="7" class="muted">No crashes in view.</td></tr>';
    dwrap.innerHTML = '<div class="table-card-head"><h3>By district</h3><p class="muted small">Selected infrastructure and threshold (' + R.fmtNum(thr) + ' m).</p></div>' +
      '<div class="table-scroll"><table class="data-table research-table"><thead><tr><th scope="col">District</th>' +
      '<th scope="col" class="num">Crashes</th><th scope="col" class="num">Near</th><th scope="col" class="num">Near share</th>' +
      '<th scope="col" class="num">Deaths</th><th scope="col" class="num">Near deaths</th><th scope="col" class="num">Median distance</th>' +
      '</tr></thead><tbody>' + dbody + '</tbody></table></div>';

    var hwrap = el('byHotspotWrap');
    var hrows = p.by_hotspot || [];
    var hbody = hrows.map(function (r) {
      return '<tr><td>' + (r.key === 'in' ? '<span class="site-dot is-hot"></span>' : '<span class="site-dot is-ctl"></span>') + '<strong>' + R.esc(r.label) + '</strong></td>' +
        '<td class="num">' + R.fmtNum(r.crashes) + '</td><td class="num">' + R.fmtNum(r.near_crashes) + '</td>' +
        '<td class="num">' + R.fmtPct(r.near_share_pct) + '</td><td class="num">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(r.near_deaths) + '</td>' +
        '<td class="num">' + (r.median_nearest_km === null ? '—' : R.fmtKm(r.median_nearest_km, 2)) + '</td></tr>';
    }).join('') || '<tr><td colspan="7" class="muted">No crashes in view.</td></tr>';
    hwrap.innerHTML = '<div class="table-card-head"><h3>By exported hotspot status</h3><p class="muted small">Hotspot-status filter is not applied to this table.</p></div>' +
      '<div class="table-scroll"><table class="data-table research-table"><thead><tr><th scope="col">Group</th>' +
      '<th scope="col" class="num">Crashes</th><th scope="col" class="num">Near</th><th scope="col" class="num">Near share</th>' +
      '<th scope="col" class="num">Deaths</th><th scope="col" class="num">Near deaths</th><th scope="col" class="num">Median distance</th>' +
      '</tr></thead><tbody>' + hbody + '</tbody></table></div>';
  }

  function renderNotes(p) {
    var wrap = el('infraNotes');
    var items = (p.limitations || p.notes || []).slice();
    if (p.available) {
      var snap = (p.headline || {}).infra_snapshot || {};
      var dd = snap.dedupe || {};
      var ts = (snap.osm_base_timestamps || [])[0] || ((snap.pbf || {}).header_timestamp) || null;
      items.push('OSM snapshot: ' + (snap.source || 'OpenStreetMap') + ' · ' + (snap.license || 'ODbL') +
        (ts ? ' · OSM data timestamp ' + ts : '') + ' · fetched ' + R.fmtDate(snap.fetched_at) + ' · ' +
        R.fmtNum(snap.feature_count) + ' physical features within ' + R.fmtNum(snap.near_road_km, 1) + ' km of the N1 corridor' +
        (snap.raw_feature_count !== undefined && snap.raw_feature_count !== null
          ? ' (assembled from ' + R.fmtNum(snap.raw_feature_count) + ' raw OSM elements; ' + R.fmtNum(dd.removed_total) + ' duplicate/yard elements merged or excluded)'
          : '') + '.');
      items.push('Representative geometry: one physical feature per deduplicated OSM item (real point, line or polygon geometry; multi-part clusters keep all member ways). Exact great-circle distances to that geometry define the 100 m / 250 m / 500 m / 1 km thresholds. Deduplication fixes double counting inside OSM data; it cannot verify field ground truth or fill gaps where OSM has no mapped feature.');
    }
    wrap.innerHTML = '<div class="eyebrow">Limitations</div><h3>What these numbers can and cannot say</h3><ul class="research-note-list">' +
      items.map(function (n) { return '<li>' + R.esc(n) + '</li>'; }).join('') + '</ul>';
  }

  /* ---------------------------------------------------------- render */
  function render(p) {
    state.data = p;
    renderAlerts(p);
    renderKpis(p);
    var sections = document.querySelectorAll('#infraContent .research-section');
    Array.prototype.forEach.call(sections, function (s) { s.hidden = !p.available; });
    if (!p.available) return;
    renderMap(p);
    renderCharts(p);
    renderInfraTable(p);
    renderByCategory(p);
    renderGeography(p);
    renderNotes(p);
  }

  function load() {
    var seq = ++state.seq;
    var loading = el('infraLoading');
    var errEl = el('infraError');
    var content = el('infraContent');
    show(errEl, false);
    if (!state.data) show(loading, true);
    R.api('/api/research/infrastructure', params()).then(function (data) {
      if (seq !== state.seq) return;
      initFilters(data);
      show(loading, false);
      show(content, true);
      render(data);
      R.invalidate('infraMap');
    }).catch(function (err) {
      if (seq !== state.seq) return;
      show(loading, false);
      if (!state.data) show(content, false);
      errEl.innerHTML = '<strong>Could not load infrastructure analysis.</strong> ' + R.esc(err && err.message ? err.message : err);
      show(errEl, true);
    });
  }

  function bind() {
    ['iYear', 'iDistrict', 'iCategory', 'iHotspot', 'iInfra', 'iThreshold'].forEach(function (id) {
      var node = el(id);
      if (node) node.addEventListener('change', load);
    });
    var reset = el('iReset');
    if (reset) reset.addEventListener('click', function () {
      var d = state.defaults || { year: 'all', district: 'all', category: 'all', hotspot: 'all', infra: 'market', threshold: '500' };
      var map = { iYear: d.year, iDistrict: d.district, iCategory: d.category, iHotspot: d.hotspot, iInfra: d.infra, iThreshold: d.threshold };
      Object.keys(map).forEach(function (id) { if (el(id)) el(id).value = map[id]; });
      state.layerOn = {};
      load();
    });
  }

  document.addEventListener('DOMContentLoaded', function () { bind(); load(); });
})();
