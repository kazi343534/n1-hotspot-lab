/* N1 Hotspot Lab — Research module 4: accident types & road infrastructure */
(function () {
  'use strict';

  var R = window.N1Research;
  var N = window.N1;
  var state = {
    data: null, seq: 0, ready: false, defaults: null, layerOn: {}, infraGroups: [], infraGroupMap: {},
    infraTypes: [], vectorRenderer: null, selectedGroup: null, selectedKey: null,
    crashNearLayer: null, crashFarLayer: null,
    manualPins: [], manualLoaded: false, manualError: '', manualShow: true, drawGeom: 'point',
    manualShapeGroup: null, manualMarkerGroup: null, draftGroup: null, placingGroup: null,
    manualMarkers: {}, draftMarker: null, rubberLine: null,
    placing: null, draft: null, draftRedrawn: false, editingId: null, formMode: null,
    confirmDeleteId: null, manualSaving: false, mapClickBound: false,
    viewSig: null, pendingRefit: true
  };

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
    state.infraTypes = (o.infra_types || []).slice();
    populateManualPinTypes();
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
    var snap = R.normalizeInfraSnapshot((p.map || {}).infra_snapshot || h.infra_snapshot);
    if (h.selected_year_missing) {
      html += R.notice('warn', '<strong>No built crash dataset covers ' + R.esc(p.filters.year) + '.</strong> The view is empty for that year — nothing is estimated. Other built years remain available.');
    }
    if (snap.kind === 'fallback') {
      html += R.notice('warn', '<strong>OSM infrastructure fallback.</strong> ' + R.esc(R.infraSnapshotNote(snap)));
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

  // One shared canvas renderer draws every vector layer (all OSM infrastructure
  // types + crashes + manual shapes) so click / hover hit-testing sees every
  // layer.  Separate per-pane canvases would stack on top of each other and the
  // top canvas would swallow clicks meant for features drawn below it.  Draw
  // order inside the shared canvas reproduces the old pane stacking and is
  // managed by restackVectorOrder().
  var MAP_PANES = [
    { name: 'infraVectorPane', z: 430 },
    { name: 'manualPinPane', z: 445 },
    { name: 'manualDraftPane', z: 448 }
  ];

  function ensureMapPanes(map) {
    MAP_PANES.forEach(function (pd) {
      if (!map.getPane(pd.name)) {
        var pane = map.createPane(pd.name);
        pane.style.zIndex = String(pd.z);
      }
    });
  }

  function vectorRenderer(map) {
    // tolerance widens the click/hover hit area around thin lines and small
    // dots so every feature is comfortably clickable on the shared canvas.
    if (!state.vectorRenderer) state.vectorRenderer = L.canvas({ pane: 'infraVectorPane', padding: 0.1, tolerance: 5 });
    return state.vectorRenderer;
  }

  function restackVectorOrder(reg) {
    if (!reg || !reg.map) return;
    var map = reg.map;
    (state.infraGroups || []).forEach(function (g) {
      if (g !== state.selectedGroup && map.hasLayer(g) && g.bringToFront) g.bringToFront();
    });
    if (state.crashFarLayer && map.hasLayer(state.crashFarLayer) && state.crashFarLayer.bringToFront) state.crashFarLayer.bringToFront();
    if (state.crashNearLayer && map.hasLayer(state.crashNearLayer) && state.crashNearLayer.bringToFront) state.crashNearLayer.bringToFront();
    if (state.selectedGroup && map.hasLayer(state.selectedGroup) && state.selectedGroup.bringToFront) state.selectedGroup.bringToFront();
    if (state.manualShapeGroup && map.hasLayer(state.manualShapeGroup) && state.manualShapeGroup.bringToFront) state.manualShapeGroup.bringToFront();
    if (state.placingGroup && map.hasLayer(state.placingGroup) && state.placingGroup.bringToFront) state.placingGroup.bringToFront();
    if (state.draftGroup && map.hasLayer(state.draftGroup) && state.draftGroup.bringToFront) state.draftGroup.bringToFront();
  }

  function clearInfraGroups(reg) {
    (state.infraGroups || []).forEach(function (g) {
      if (reg && reg.map && reg.map.hasLayer(g)) reg.map.removeLayer(g);
    });
    state.infraGroups = [];
    state.infraGroupMap = {};
    state.selectedGroup = null;
    state.selectedKey = null;
    state.crashNearLayer = null;
    state.crashFarLayer = null;
  }

  function typeLower(name) {
    var text = String(name || 'feature');
    return /^[A-Z]-/.test(text) ? text : text.charAt(0).toLowerCase() + text.slice(1);
  }

  function fmtLatLon(lat, lon) {
    var a = Number(lat), b = Number(lon);
    if (!isFinite(a) || !isFinite(b)) return '—';
    return a.toFixed(5) + ', ' + b.toFixed(5);
  }

  function featureDisplayName(f, meta) {
    var name = String(f && f.name ? f.name : '').trim();
    if (name) return name;
    var typeName = (meta && (meta.short || meta.label)) || R.titleCase((f && f.subtype) || 'mapped feature');
    return 'Unnamed ' + typeLower(typeName);
  }

  function featureGeometryLabel(f) {
    var type = String((f && f.geometry_type) || 'point').toLowerCase();
    var base = type === 'polygon' ? 'Polygon' : type === 'line' ? 'Line' : 'Point';
    var parts = featureGeometryParts(f);
    return parts.length > 1 ? base + ' · ' + parts.length + ' geometry parts' : base;
  }

  function featureLabel(f, meta) {
    var typeName = (meta && (meta.short || meta.label)) || R.titleCase(f.subtype || 'Mapped feature');
    return R.esc(typeName + ': ' + featureDisplayName(f, meta) +
      (f.osm_id ? ' · OSM ' + (f.osm_type || 'element') + '/' + f.osm_id : '') +
      (f.n_members && f.n_members > 1 ? ' · ' + f.n_members + ' merged OSM members' : ''));
  }

  function featurePopupHtml(f, meta, isSelected) {
    var name = String(f.name || '').trim();
    var typeName = (meta && (meta.short || meta.label)) || R.titleCase(f.subtype || 'mapped feature');
    var color = (meta && meta.color) || '#146b5e';
    var title = featureDisplayName(f, meta);
    var html = '<div class="research-popup infra-popup" data-osm-feature="1">' +
      '<div class="infra-popup-kicker"><span class="infra-popup-swatch" style="background:' + R.esc(color) + '"></span>' +
      R.esc(typeName) + ' <span class="muted">· OSM mapped' + (isSelected ? ' · selected type' : '') + '</span></div>' +
      '<div class="infra-popup-title' + (name ? '' : ' is-unnamed') + '">' + R.esc(title) + '</div>';
    if (!name) {
      html += '<p class="infra-popup-note">No name is recorded in OpenStreetMap for this ' + R.esc(typeLower(typeName)) +
        '. The snapshot leaves the name empty rather than guessing one.</p>';
    }
    var variants = f.name_variants || [];
    if (variants.length) {
      html += '<div class="popup-row is-stack"><span>Also named in OSM</span><strong>' +
        variants.map(function (v) { return R.esc(v); }).join(' · ') + '</strong></div>';
    }
    html += R.popupRow('OSM category', R.esc(f.subtype || typeName));
    if (f.osm_type || f.osm_id) {
      html += R.popupRow('OSM element', R.esc((f.osm_type || 'element') + '/' +
        (f.osm_id === null || f.osm_id === undefined ? '—' : f.osm_id)));
    }
    html += R.popupRow('Geometry', R.esc(featureGeometryLabel(f)));
    if (f.n_members && f.n_members > 1) html += R.popupRow('Merged OSM members', R.fmtNum(f.n_members));
    var tags = f.tags || {};
    var tagKeys = Object.keys(tags);
    if (tagKeys.length) {
      html += '<div class="popup-row is-stack"><span>OSM tags</span><strong>' +
        tagKeys.map(function (k) { return R.esc(k + '=' + tags[k]); }).join(' · ') + '</strong></div>';
    }
    html += R.popupRow('Location', fmtLatLon(f.lat, f.lon));
    var activeSnap = state.data
      ? R.normalizeInfraSnapshot((state.data.map || {}).infra_snapshot || (state.data.headline || {}).infra_snapshot)
      : null;
    html += '<p class="infra-popup-foot">From the active OSM snapshot' +
      (activeSnap && activeSnap.snapshot_label ? ' (' + R.esc(activeSnap.snapshot_label) + ')' : '') +
      ' — mapped, not field-verified. Counts are physical mapped features.</p></div>';
    return html;
  }

  function addMappedFeature(layer, f, meta, isSelected, fitPts, renderer) {
    var parts = featureGeometryParts(f);
    var color = (meta && meta.color) || '#146b5e';
    var label = featureLabel(f, meta);
    parts.forEach(function (part) {
      var type = String((part && (part.type || part.geometry_type)) || f.geometry_type || 'point').toLowerCase();
      var raw = (part && part.coords) || (part && part.length ? part : null) || f.coords || [[f.lat, f.lon]];
      var latlngs = raw.map(function (c) { return [Number(c[0]), Number(c[1])]; });
      latlngs.forEach(function (ll) { fitPts.push(ll); });
      var shape;
      if (type === 'polygon' && latlngs.length >= 3) {
        if (isSelected) {
          L.polygon(latlngs, { renderer: renderer, color: '#ffffff', weight: 4.2, opacity: .55, fill: false, interactive: false }).addTo(layer);
        }
        shape = L.polygon(latlngs, {
          renderer: renderer, color: color, weight: isSelected ? 2.2 : 1.6,
          opacity: isSelected ? .96 : .85, fillColor: color,
          fillOpacity: isSelected ? .40 : .20, interactive: true
        });
      } else if (type === 'line' && latlngs.length >= 2) {
        if (isSelected) {
          L.polyline(latlngs, { renderer: renderer, color: '#ffffff', weight: 6.2, opacity: .55, interactive: false }).addTo(layer);
        }
        shape = L.polyline(latlngs, {
          renderer: renderer, color: color, weight: isSelected ? 3.4 : 2.3,
          opacity: isSelected ? .98 : .82, interactive: true
        });
      } else {
        shape = L.circleMarker(latlngs[0], {
          renderer: renderer, radius: isSelected ? 5.6 : 3.9, color: '#ffffff',
          weight: isSelected ? 1.8 : 1.0, opacity: isSelected ? 1 : .9,
          fillColor: color, fillOpacity: isSelected ? .98 : .82, interactive: true
        });
      }
      shape.bindTooltip(label, { direction: 'top', sticky: true });
      shape.bindPopup(function () { return featurePopupHtml(f, meta, isSelected); }, {
        maxWidth: 330, minWidth: 240, autoPanPadding: [26, 26]
      });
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
    var legendSnap = R.normalizeInfraSnapshot((p.map || {}).infra_snapshot || (p.headline || {}).infra_snapshot);
    var legendSnapKind = legendSnap.kind === 'year_specific' ? 'year-specific' : (legendSnap.kind === 'fallback' ? 'explicit fallback' : 'current');
    wrap.innerHTML = '<div class="infra-legend-head"><span class="eyebrow">Map layers &amp; legend</span>' +
      '<span class="muted small">All 12 mapped infrastructure types are drawn; the selected type is highlighted. Tick to show/hide; click a count to select; click any mapped feature for its name and OSM details.</span></div>' +
      '<div class="infra-legend-grid">' + items + '</div>' +
      '<div class="infra-legend-crashes">' +
      '<span class="legend-item"><i class="crash-swatch is-near"></i>Crashes within ' + R.fmtNum(thr) + ' m</span>' +
      '<span class="legend-item"><i class="crash-swatch is-far"></i>Crashes farther away</span>' +
      '<span class="legend-item"><span class="manual-legend-pin" aria-hidden="true"></span>Manual pin (not in OSM counts)</span>' +
      '<span class="legend-item muted"><span class="infra-legend-dagger">†</span> low OSM coverage</span>' +
      '<span class="legend-item muted">OSM snapshot: ' + R.esc(legendSnap.snapshot_label) + ' (' + R.esc(legendSnapKind) + ')</span>' +
      '<span class="legend-item muted">Base imagery: ' + R.esc(R.normalizeImagery((p.map || {}).imagery || (p.map || {}).default_imagery).label) + '</span></div>';

    Array.prototype.forEach.call(wrap.querySelectorAll('input[data-layer]'), function (box) {
      box.addEventListener('change', function () {
        var key = box.getAttribute('data-layer');
        state.layerOn[key] = box.checked;
        var grp = state.infraGroupMap[key];
        if (!grp || !reg) return;
        if (box.checked) { reg.map.addLayer(grp); restackVectorOrder(reg); }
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

  function builtYearsText(p) {
    var m = p.map || {};
    return R.builtYearsLabel((p.options || {}).years || m.year_catalog || []) || 'none yet';
  }

  function renderMapYearBar(p) {
    var h = p.headline || {};
    var f = p.filters || {};
    var catalog = (p.options || {}).years || [];
    var active = f.year !== undefined && f.year !== null ? String(f.year) : 'all';
    R.mapYearBar(el('infraMapYearBar'), {
      years: catalog,
      active: active,
      includeAll: true,
      allLabel: 'All built years',
      onPick: function (val) {
        var sel = el('iYear');
        if (!sel) return;
        sel.value = val || 'all';
        load();
      }
    });
    var note = el('infraMapYearNote');
    if (!note) return;
    var activeRow = find(catalog, function (c) { return String(c.year) === active; });
    var snap = R.normalizeInfraSnapshot((p.map || {}).infra_snapshot || h.infra_snapshot);
    var snapYear = snap.snapshot_year === null ? 2026 : snap.snapshot_year;
    if (active === 'all') {
      note.textContent = 'All built years (' + builtYearsText(p) + '): crash dots follow every built year. Year chips switch the map year; years without a built dataset show empty crash dots. OSM infrastructure shows the current ' + snapYear + ' snapshot in this all-built-years view (not year-specific here).';
    } else if (h.selected_year_missing || (activeRow && activeRow.available === false)) {
      note.textContent = 'No built dataset for ' + active + ': crash dots are empty and nothing is estimated. The 12 mapped OSM infrastructure layers stay visible using ' +
        (snap.kind === 'year_specific'
          ? 'the ' + snap.snapshot_label + ' (year-specific OSM snapshot for ' + active + ').'
          : 'the current ' + snapYear + ' snapshot as an explicit fallback for ' + active + ' (no ' + active + ' OSM snapshot exists).');
    } else {
      var crashes = activeRow && activeRow.trusted !== undefined && activeRow.trusted !== null
        ? activeRow.trusted : h.spatial_crashes_used;
      note.textContent = active + ' built dataset: ' + R.fmtNum(crashes) + ' trusted geocoded crash(es) in view. OSM infrastructure uses the ' + snap.snapshot_label + ' (year-specific snapshot).';
    }
    var imagery = (p.map || {}).imagery || ((p.map || {}).year_imagery || {})[active] || (p.map || {}).default_imagery;
    if (imagery) {
      var im = R.normalizeImagery(imagery);
      if (active === 'all') {
        note.textContent += ' Base map: ' + im.label + ' — pick a built year for that year’s dated Esri Wayback imagery.';
      } else if (im.kind === 'historical') {
        note.textContent += ' Base map: ' + im.label + ' — dated Esri Wayback release ' + (im.release || '') + ' from the ' + active + ' build.';
      } else if (im.year && !im.available) {
        note.textContent += ' Base map: ' + im.label + ' — no ' + active + ' historical map is assigned.';
      } else {
        note.textContent += ' Base map: ' + im.label + '.';
      }
    }
    note.textContent += ' ' + R.ZOOM_VIEW_HINT;
  }

  function renderMap(p) {
    renderMapYearBar(p);
    var reg = R.getMap('infraMap');
    if (!reg) return;
    ensureMapPanes(reg.map);
    bindMapEvents(reg);
    clearInfraGroups(reg);
    var renderer = vectorRenderer(reg.map);
    var m = p.map || {};
    var crashes = m.crashes || [];
    var features = m.infra_features || [];
    var layersData = (m.infra_layers && m.infra_layers.length) ? m.infra_layers : fallbackInfraLayers(p, m);
    var thr = p.headline.selected_threshold_m;
    var selKey = m.selected_infra;
    var selMeta = find((p.options || {}).infra_types, function (t) { return t.key === selKey; }) ||
      { short: 'Feature', label: p.headline.selected_infra_label || 'features' };

    var nearLayer = L.featureGroup(), farLayer = L.featureGroup();
    crashes.forEach(function (cr) {
      if (cr.near) {
        var mk = L.circleMarker([cr.lat, cr.lon], {
          renderer: renderer, radius: 4.6, color: '#fff', weight: 1.1, fillColor: '#ff552e', fillOpacity: .90
        });
        mk.bindPopup(popupHtml(cr, thr, selMeta));
        nearLayer.addLayer(mk);
      } else {
        var far = L.circleMarker([cr.lat, cr.lon], {
          renderer: renderer, radius: 3, stroke: false, fillColor: '#cbd5e1', fillOpacity: .48
        });
        far.bindPopup(popupHtml(cr, thr, selMeta));
        farLayer.addLayer(far);
      }
    });
    var crashLayers = {};
    crashLayers['Crashes within threshold'] = nearLayer;
    crashLayers['Crashes farther away'] = farLayer;
    R.applyMapImagery(reg, m.imagery || m.default_imagery || (m.year_imagery || {})['all'],
      m.infra_snapshot || (p.headline || {}).infra_snapshot);
    R.setMapLayers(reg, crashLayers, Object.keys(crashLayers));
    state.crashNearLayer = nearLayer;
    state.crashFarLayer = farLayer;

    var fitPts = [];
    var ordered = layersData.slice().sort(function (a, b) {
      return (a.key === selKey ? 1 : 0) - (b.key === selKey ? 1 : 0);
    });
    ordered.forEach(function (layerMeta) {
      var isSel = layerMeta.key === selKey;
      var grp = L.featureGroup();
      (layerMeta.features || []).forEach(function (f) {
        addMappedFeature(grp, f, layerMeta, isSel, fitPts, renderer);
      });
      state.infraGroups.push(grp);
      state.infraGroupMap[layerMeta.key] = grp;
      if (isSel) { state.selectedGroup = grp; state.selectedKey = layerMeta.key; }
      if (state.layerOn[layerMeta.key] !== false) grp.addTo(reg.map);
    });
    restackVectorOrder(reg);

    // Fit to the crashes in view when a non-year filter changes (or on first
    // render); switching only the year keeps the user's current zoom/centre.
    // Without crashes in view (e.g. an unbuilt year), fit all mapped features.
    if (state.pendingRefit) {
      var coords = [];
      crashes.forEach(function (cr) { coords.push([cr.lat, cr.lon]); });
      if (!coords.length) coords = fitPts.slice();
      if (coords.length) R.fitBounds(reg, coords, { padding: [26, 26], maxZoom: 12 });
      else reg.map.setView([23.4, 90.9], 8);
      state.pendingRefit = false;
    }

    renderLegend(reg, p, layersData, selKey, thr);
    renderManualPinsOnMap();

    if (el('infraMapTitle')) {
      var yearSel = p.filters && p.filters.year !== undefined && p.filters.year !== null ? String(p.filters.year) : 'all';
      var titleYear = yearSel === 'all' ? 'all built years'
        : ((p.headline || {}).selected_year_missing ? yearSel + ' (no built dataset)' : yearSel);
      el('infraMapTitle').textContent = 'All mapped infrastructure types with ' + selMeta.label.toLowerCase() + ' highlighted · ' + titleYear;
    }

    // side card
    var side = el('infraSide');
    var row = find(p.infra_table || [], function (r) { return r.key === m.selected_infra; });
    var nn = (row && row.nearest_km) || {};
    var s = p.selected || {};
    var mix = s.mix_test || {};
    var nearBlock = row ? row.near[String(thr)] : null;
    var rawCount = row && row.raw_mapped_count !== undefined && row.raw_mapped_count !== null ? row.raw_mapped_count : null;
    var sideSnap = R.normalizeInfraSnapshot(m.infra_snapshot || (p.headline || {}).infra_snapshot);
    var sideSnapKind = sideSnap.kind === 'year_specific' ? 'year-specific' : (sideSnap.kind === 'fallback' ? 'explicit fallback' : 'current');
    side.innerHTML = '<div class="side-card-head">' +
      '<div class="eyebrow">Selected infrastructure</div>' +
      '<h3>' + R.esc(s.label || selMeta.label) + '</h3>' +
      '<p class="muted small">' + (s.low_coverage ? '<span class="data-pill is-partial">Low OSM coverage</span> ' : '<span class="data-pill is-measured">OSM mapped</span> ') +
      'Threshold: <strong>' + R.fmtNum(thr) + ' m</strong></p></div>' +
      '<dl class="fact-list">' +
      R.popupRow('OSM snapshot', R.esc(sideSnap.snapshot_label) + ' <span class="muted">(' + R.esc(sideSnapKind) + ')</span>') +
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

  /* ------------------------------------------- manual infrastructure pins */
  function requestJson(url, method, body) {
    var opts = { method: method, headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    return N.request(url, opts);
  }

  function errMessage(err) {
    return err && err.message ? err.message : String(err);
  }

  function findPin(id) {
    return find(state.manualPins || [], function (p) { return p.id === id; });
  }

  function replacePin(updated) {
    for (var i = 0; i < state.manualPins.length; i += 1) {
      if (state.manualPins[i].id === updated.id) { state.manualPins[i] = updated; return; }
    }
    state.manualPins.push(updated);
  }

  function typeMeta(key) {
    return find(state.infraTypes, function (t) { return t.key === key; });
  }

  function pinColor(pin) {
    return (pin && pin.type_color) || (typeMeta(pin && pin.type) || {}).color || '#e2542c';
  }

  /* Geometry helpers — kept in step with research_manual_infra.py. */
  function round6(v) { return Number(Number(v).toFixed(6)); }

  function geometryTypeOf(pin) {
    return pin && pin.geometry_type ? pin.geometry_type : 'point';
  }

  function pinCoords(pin) {
    if (pin && pin.coords && pin.coords.length) {
      return pin.coords.map(function (c) { return [Number(c[0]), Number(c[1])]; });
    }
    return [[Number(pin.lat), Number(pin.lon)]];
  }

  function geometryWord(g) { return g === 'polygon' ? 'area' : g === 'line' ? 'line' : 'point'; }

  function polylineLengthKm(coords) {
    var R_EARTH = 6371.0088, total = 0;
    for (var i = 1; i < coords.length; i += 1) {
      var a = coords[i - 1], b = coords[i];
      var la1 = a[0] * Math.PI / 180, la2 = b[0] * Math.PI / 180;
      var dlat = la2 - la1, dlon = (b[1] - a[1]) * Math.PI / 180;
      var h = Math.sin(dlat / 2) * Math.sin(dlat / 2) + Math.cos(la1) * Math.cos(la2) * Math.sin(dlon / 2) * Math.sin(dlon / 2);
      total += 2 * R_EARTH * Math.asin(Math.min(1, Math.sqrt(h)));
    }
    return total;
  }

  function polygonAreaM2(coords) {
    if (!coords || coords.length < 3) return 0;
    var lat0 = 0, lon0 = 0, i;
    for (i = 0; i < coords.length; i += 1) { lat0 += coords[i][0]; lon0 += coords[i][1]; }
    lat0 /= coords.length; lon0 /= coords.length;
    var kx = Math.cos(lat0 * Math.PI / 180);
    var MY = 110540, MX = 111320, pts = [], a2 = 0;
    for (i = 0; i < coords.length; i += 1) pts.push([(coords[i][1] - lon0) * kx * MX, (coords[i][0] - lat0) * MY]);
    for (i = 0; i < pts.length; i += 1) {
      var p = pts[i], q = pts[(i + 1) % pts.length];
      a2 += p[0] * q[1] - q[0] * p[1];
    }
    return Math.abs(a2) / 2;
  }

  function geometryAnchor(g, coords) {
    if (g === 'point') return { lat: round6(coords[0][0]), lon: round6(coords[0][1]) };
    var lat0 = 0, lon0 = 0, i;
    for (i = 0; i < coords.length; i += 1) { lat0 += coords[i][0]; lon0 += coords[i][1]; }
    lat0 /= coords.length; lon0 /= coords.length;
    var kx = Math.cos(lat0 * Math.PI / 180);
    if (g === 'line') {
      var total = 0, segs = [];
      for (i = 1; i < coords.length; i += 1) {
        var d = Math.hypot((coords[i][1] - coords[i - 1][1]) * kx, coords[i][0] - coords[i - 1][0]);
        segs.push(d); total += d;
      }
      var half = total / 2, acc = 0;
      for (i = 0; i < segs.length; i += 1) {
        if (segs[i] > 0 && acc + segs[i] >= half) {
          var t = (half - acc) / segs[i];
          return { lat: round6(coords[i][0] + (coords[i + 1][0] - coords[i][0]) * t),
            lon: round6(coords[i][1] + (coords[i + 1][1] - coords[i][1]) * t) };
        }
        acc += segs[i];
      }
      return { lat: round6(coords[0][0]), lon: round6(coords[0][1]) };
    }
    var pts = [], a2 = 0, cx = 0, cy = 0;
    for (i = 0; i < coords.length; i += 1) pts.push([(coords[i][1] - lon0) * kx, coords[i][0] - lat0]);
    for (i = 0; i < pts.length; i += 1) {
      var a = pts[i], b = pts[(i + 1) % pts.length];
      var cross = a[0] * b[1] - b[0] * a[1];
      a2 += cross; cx += (a[0] + b[0]) * cross; cy += (a[1] + b[1]) * cross;
    }
    if (Math.abs(a2) < 1e-18) return { lat: round6(lat0), lon: round6(lon0) };
    return { lat: round6(lat0 + cy / (3 * a2)), lon: round6(lon0 + (cx / (3 * a2)) / kx) };
  }

  function makeDraftGeometry(g, coords) {
    var cs = coords.map(function (c) { return [round6(c[0]), round6(c[1])]; });
    var a = geometryAnchor(g, cs);
    return { geometry_type: g, coords: cs, lat: a.lat, lon: a.lon };
  }

  function fmtDistance(km) {
    if (km === null || km === undefined || !isFinite(km)) return '—';
    if (km < 1) return Math.round(km * 1000) + ' m';
    return km.toFixed(2) + ' km';
  }

  function fmtArea(m2) {
    if (!isFinite(m2)) return '—';
    if (m2 < 10000) return Math.round(m2) + ' m²';
    return (m2 / 10000).toFixed(2) + ' ha';
  }

  function geometrySummary(g, coords) {
    g = g || 'point';
    coords = coords || [];
    if (g === 'point') return 'Point';
    if (g === 'line') return 'Line · ' + coords.length + ' points · ' + fmtDistance(polylineLengthKm(coords));
    return 'Area · ' + coords.length + ' points · ' + fmtArea(polygonAreaM2(coords));
  }

  function pinGeometrySummary(pin) {
    return geometrySummary(geometryTypeOf(pin), pinCoords(pin));
  }

  function populateManualPinTypes() {
    var sel = el('manualPinType');
    if (!sel) return;
    var types = state.infraTypes || [];
    if (!types.length) return;
    var cur = sel.value;
    sel.innerHTML = types.map(function (t) {
      return '<option value="' + R.esc(t.key) + '">' + R.esc(t.label || t.short || t.key) + '</option>';
    }).join('');
    if (cur && typeMeta(cur)) sel.value = cur;
    else if (el('iInfra') && typeMeta(el('iInfra').value)) sel.value = el('iInfra').value;
    else sel.value = types[0].key;
  }

  function manualPinIcon(pin, opts) {
    opts = opts || {};
    var color = pinColor(pin);
    var cls = 'manual-pin-icon' + (opts.selected ? ' is-selected' : '') + (opts.draft ? ' is-draft' : '');
    return L.divIcon({
      className: 'manual-pin-div-icon',
      html: '<span class="' + cls + '" style="--pin-color:' + R.esc(color) + '">' +
        '<svg viewBox="0 0 30 40" width="30" height="40" aria-hidden="true" focusable="false">' +
        '<path class="manual-pin-body" d="M15 1.6C7.7 1.6 1.8 7.5 1.8 14.8c0 9.2 10.1 20.3 12.3 22.7a1.2 1.2 0 0 0 1.8 0c2.2-2.4 12.3-13.5 12.3-22.7C28.2 7.5 22.3 1.6 15 1.6Z"/>' +
        '<circle class="manual-pin-core" cx="15" cy="14.8" r="6.2" style="fill:' + R.esc(color) + '"/>' +
        '</svg></span>',
      iconSize: [30, 40], iconAnchor: [15, 38], popupAnchor: [0, -34], tooltipAnchor: [0, -28]
    });
  }

  function vertexIcon(color, opts) {
    opts = opts || {};
    return L.divIcon({
      className: 'manual-vertex-div-icon' + (opts.draggable ? ' is-draggable' : ''),
      html: '<span class="manual-vertex' + (opts.draft ? ' is-draft' : '') + '" style="--pin-color:' + R.esc(color) + '"></span>',
      iconSize: [16, 16], iconAnchor: [8, 8]
    });
  }

  function manualHandleIcon(pin, opts) {
    opts = opts || {};
    return L.divIcon({
      className: 'manual-handle-div-icon',
      html: '<span class="manual-shape-handle' + (opts.selected ? ' is-selected' : '') + '" style="--pin-color:' + R.esc(pinColor(pin)) + '"></span>',
      iconSize: [18, 18], iconAnchor: [9, 9]
    });
  }

  function manualPinPopupHtml(pin) {
    var g = geometryTypeOf(pin);
    var gWord = geometryWord(g);
    var confirm = state.confirmDeleteId === pin.id;
    return '<div class="research-popup infra-popup manual-pin-popup" data-manual-popup="' + R.esc(pin.id) + '" data-manual-geometry="' + R.esc(g) + '">' +
      '<div class="infra-popup-kicker"><span class="manual-pin-kicker-dot" style="background:' + R.esc(pinColor(pin)) + '"></span>' +
      R.esc(pin.type_short || pin.type_label || R.titleCase(pin.type)) + ' <span class="muted">· manual ' + R.esc(gWord) + '</span></div>' +
      '<div class="infra-popup-title">' + R.esc(pin.name) + '</div>' +
      '<p class="infra-popup-note manual-pin-popup-warn"><strong>Not OSM data.</strong> User-added ' + R.esc(gWord) +
      ' stored separately; excluded from OSM counts, charts and distance statistics.</p>' +
      (pin.notes ? '<p class="manual-pin-notes">' + R.esc(pin.notes) + '</p>' : '') +
      R.popupRow('Type', R.esc(pin.type_label || R.titleCase(pin.type))) +
      R.popupRow('Geometry', R.esc(pinGeometrySummary(pin))) +
      R.popupRow('Location', fmtLatLon(pin.lat, pin.lon) + (g === 'point' ? '' : ' <span class="muted">(shape anchor)</span>')) +
      R.popupRow('Position', pin.inside_corridor === false ? 'Outside OSM snapshot corridor' : 'Inside OSM snapshot corridor') +
      R.popupRow('Added', R.fmtDate(pin.created_at)) +
      (pin.updated_at && pin.updated_at !== pin.created_at ? R.popupRow('Last edited', R.fmtDate(pin.updated_at)) : '') +
      '<div class="manual-pin-popup-actions">' +
      '<button type="button" class="btn btn-ghost btn-sm" data-manual-action="edit" data-pin-id="' + R.esc(pin.id) + '">Edit</button>' +
      '<button type="button" class="btn btn-ghost btn-sm" data-manual-action="move" data-pin-id="' + R.esc(pin.id) + '">Move on map</button>' +
      '<button type="button" class="btn btn-danger btn-sm" data-manual-action="delete" data-pin-id="' + R.esc(pin.id) + '">' +
      (confirm ? 'Confirm delete' : 'Delete') + '</button>' +
      '</div>' +
      '<p class="infra-popup-foot">' + (g === 'point' ? 'Drag the pin to reposition it, or use Move on map.'
        : 'Drag the type-coloured handle to move the whole shape, or use Move on map.') +
      ' Manual pins never change OSM counts or statistics.</p></div>';
  }

  function bindMapEvents(reg) {
    if (!reg || state.mapClickBound) return;
    state.mapClickBound = true;
    reg.map.on('click', onMapClick);
    reg.map.on('dblclick', onMapDblClick);
    reg.map.on('mousemove', onMapMove);
    reg.map.on('overlayadd', function () { restackVectorOrder(reg); });
  }

  function ensureManualMapBinding() {
    var reg = R.getMap('infraMap');
    if (!reg) return null;
    bindMapEvents(reg);
    return reg;
  }

  function removeManualLayers(reg) {
    [state.manualShapeGroup, state.manualMarkerGroup, state.placingGroup, state.draftGroup].forEach(function (g) {
      if (g && reg && reg.map.hasLayer(g)) reg.map.removeLayer(g);
    });
    state.manualShapeGroup = null;
    state.manualMarkerGroup = null;
    state.placingGroup = null;
    state.draftGroup = null;
    state.manualMarkers = {};
    state.draftMarker = null;
    state.rubberLine = null;
  }

  function manualFeatureLayers(group, geom, coords, color, opts) {
    opts = opts || {};
    var renderer = vectorRenderer();
    var latlngs = (coords || []).map(function (c) { return [Number(c[0]), Number(c[1])]; });
    if (geom !== 'polygon' && geom !== 'line') return [];
    if (latlngs.length < 2 || (geom === 'polygon' && latlngs.length < 3)) return [];
    var made = [];
    if (geom === 'polygon') {
      made.push(L.polygon(latlngs, {
        renderer: renderer, color: '#ffffff', weight: opts.casingWeight || 6.8, opacity: .82,
        fill: false, interactive: false
      }).addTo(group));
      made.push(L.polygon(latlngs, {
        renderer: renderer, color: color, weight: opts.weight || 3.2, opacity: .96, fillColor: color,
        fillOpacity: opts.fillOpacity != null ? opts.fillOpacity : .30,
        dashArray: opts.dashArray === undefined ? '9 6' : opts.dashArray,
        interactive: !!opts.interactive
      }).addTo(group));
    } else {
      made.push(L.polyline(latlngs, {
        renderer: renderer, color: '#ffffff', weight: opts.casingWeight || 6.8, opacity: .82, interactive: false
      }).addTo(group));
      made.push(L.polyline(latlngs, {
        renderer: renderer, color: color, weight: opts.weight || 3.6, opacity: .96,
        dashArray: opts.dashArray === undefined ? '9 6' : opts.dashArray,
        interactive: !!opts.interactive
      }).addTo(group));
    }
    return made;
  }

  function closeManualPopup(reg) {
    // Close an open manual-pin popup before its layer is rebuilt, so popup
    // action buttons never linger with stale state.
    var pop = reg && reg.map && reg.map._popup;
    if (!pop || typeof pop.isOpen !== 'function' || !pop.isOpen()) return;
    var node = typeof pop.getElement === 'function' ? pop.getElement() : null;
    if (node && node.querySelector && node.querySelector('.manual-pin-popup')) reg.map.closePopup(pop);
  }

  function placingPreviewColor(placing) {
    var key = '';
    if (placing && placing.stash && placing.stash.values && placing.stash.values.type) key = placing.stash.values.type;
    if (!key) {
      var typeSel = el('manualPinType');
      key = (typeSel && typeSel.value) || (el('iInfra') ? el('iInfra').value : '');
    }
    var meta = typeMeta(key);
    return (meta && meta.color) || '#e2542c';
  }

  function renderPlacingOverlay(reg) {
    if (!reg) reg = ensureManualMapBinding();
    if (!reg || !state.placingGroup) return;
    var group = state.placingGroup;
    group.clearLayers();
    state.rubberLine = null;
    var placing = state.placing;
    if (!placing || placing.geometry_type === 'point' || placing.mode === 'move') { restackVectorOrder(reg); return; }
    var color = placingPreviewColor(placing);
    var pts = (placing.vertices || []).map(function (v) { return [v.lat, v.lon]; });
    var geom = placing.geometry_type;
    if (pts.length >= 2) {
      manualFeatureLayers(group, geom === 'polygon' && pts.length < 3 ? 'line' : geom, pts, color, {
        interactive: false, weight: 3.0, casingWeight: 6.0, fillOpacity: .22, dashArray: '4 5'
      });
    }
    if (pts.length >= 1) {
      var last = pts[pts.length - 1];
      state.rubberLine = L.polyline([last, last], {
        renderer: vectorRenderer(), color: color, weight: 2.2, opacity: .75,
        dashArray: '3 5', interactive: false
      }).addTo(group);
      if (placing.cursor && (Math.abs(placing.cursor.lat - last[0]) > 1e-7 || Math.abs(placing.cursor.lon - last[1]) > 1e-7)) {
        state.rubberLine.setLatLngs([last, [placing.cursor.lat, placing.cursor.lon]]);
      }
    }
    pts.forEach(function (p, i) {
      group.addLayer(L.marker(p, {
        pane: 'manualDraftPane', icon: vertexIcon(color, { draft: false }), interactive: false,
        keyboard: false, zIndexOffset: 1000 + i
      }));
    });
    restackVectorOrder(reg);
  }

  function draftTypeColor() {
    var typeSel = el('manualPinType');
    var meta = typeMeta(typeSel ? typeSel.value : '');
    return (meta && meta.color) || '#e2542c';
  }

  function renderDraftOverlay(reg) {
    if (!reg) reg = ensureManualMapBinding();
    if (!reg || !state.draftGroup) return;
    var group = state.draftGroup;
    group.clearLayers();
    state.draftMarker = null;
    if (state.placing || !state.draft) { restackVectorOrder(reg); return; }
    var d = state.draft;
    var color = draftTypeColor();
    var geom = d.geometry_type || 'point';
    if (geom === 'point') {
      var marker = L.marker([d.lat, d.lon], {
        pane: 'manualDraftPane', icon: manualPinIcon({ type_color: color }, { draft: true }),
        draggable: !state.manualSaving, keyboard: false, zIndexOffset: 1200
      });
      marker.bindTooltip(R.esc('New manual pin — drag to adjust, then save'), {
        direction: 'top', offset: [0, -30], permanent: true, className: 'manual-pin-draft-tip'
      });
      marker.on('dragend', function (ev) {
        var ll = ev.target.getLatLng();
        state.draft = makeDraftGeometry('point', [[ll.lat, ll.lng]]);
        updateManualCoordsText();
        updateManualGeometryInfo();
      });
      state.draftMarker = marker;
      group.addLayer(marker);
      marker.openTooltip();
    } else {
      manualFeatureLayers(group, geom, d.coords, color, {
        interactive: false, weight: 3.4, casingWeight: 6.8, fillOpacity: .30, dashArray: '9 6'
      });
      d.coords.forEach(function (c, i) {
        var vm = L.marker([c[0], c[1]], {
          pane: 'manualDraftPane', icon: vertexIcon(color, { draft: true, draggable: true }),
          draggable: !state.manualSaving, keyboard: true, zIndexOffset: 1300 + i,
          title: 'Drag point ' + (i + 1) + ' to adjust the ' + geometryWord(geom)
        });
        vm.bindTooltip(R.esc('Drag point ' + (i + 1)), { direction: 'top', offset: [0, -10] });
        vm.on('drag', function (ev) {
          var ll = ev.target.getLatLng();
          var preview = d.coords.map(function (p) { return [p[0], p[1]]; });
          preview[i] = [ll.lat, ll.lng];
          group.eachLayer(function (layer) {
            if (layer instanceof L.Polygon || layer instanceof L.Polyline) layer.setLatLngs(preview);
          });
        });
        vm.on('dragend', function (ev) {
          var ll = ev.target.getLatLng();
          var next = d.coords.map(function (p) { return [p[0], p[1]]; });
          next[i] = [round6(ll.lat), round6(ll.lng)];
          state.draft = makeDraftGeometry(geom, next);
          updateManualCoordsText();
          updateManualGeometryInfo();
          renderDraftOverlay(reg);
        });
        group.addLayer(vm);
      });
    }
    restackVectorOrder(reg);
  }

  function renderManualPinsOnMap() {
    var reg = ensureManualMapBinding();
    if (!reg) return;
    ensureMapPanes(reg.map);
    closeManualPopup(reg);
    removeManualLayers(reg);
    state.manualShapeGroup = L.featureGroup();
    state.manualMarkerGroup = L.featureGroup();
    state.placingGroup = L.featureGroup();
    state.draftGroup = L.featureGroup();
    var pins = state.manualPins || [];

    pins.forEach(function (pin) {
      if (state.placing && state.placing.mode === 'redraw' && state.placing.pinId === pin.id) return;
      if (state.formMode === 'edit' && state.draft && state.editingId === pin.id) return;
      var g = geometryTypeOf(pin);
      var selected = state.editingId === pin.id;
      var meta = typeMeta(pin.type) || {};
      if (g === 'line' || g === 'polygon') {
        var layers = manualFeatureLayers(state.manualShapeGroup, g, pinCoords(pin), pinColor(pin), {
          interactive: !state.placing, weight: selected ? 4.0 : 3.4
        });
        if (!layers.length) return;
        var body = layers[layers.length - 1];
        var label = R.esc((pin.type_short || meta.short || 'Manual feature') + ': ' + pin.name + ' · manual ' + geometryWord(g) + ' · not in OSM counts');
        body.bindTooltip(label, { direction: 'top', sticky: true });
        body.bindPopup(function () { return manualPinPopupHtml(pin); }, { maxWidth: 330, minWidth: 250, autoPanPadding: [26, 26] });
        state.manualMarkers[pin.id] = body;
        var origin = pinCoords(pin);
        var handle = L.marker([pin.lat, pin.lon], {
          pane: 'manualPinPane', icon: manualHandleIcon(pin, { selected: selected }),
          draggable: !state.placing && !state.manualSaving, interactive: !state.placing, keyboard: true,
          title: pin.name + ' — drag to move this manual ' + geometryWord(g),
          zIndexOffset: selected ? 800 : 200
        });
        handle.bindTooltip(R.esc('Drag to move · click for details'), { direction: 'top', offset: [0, -12] });
        handle.on('click', function () { openManualPinPopup(pin.id); });
        handle.on('dragstart', function () { handle.closePopup(); if (reg.map._popup) reg.map.closePopup(); });
        handle.on('drag', function (ev) {
          var ll = ev.target.getLatLng();
          var dlat = ll.lat - pin.lat, dlon = ll.lng - pin.lon;
          var moved = origin.map(function (c) { return [c[0] + dlat, c[1] + dlon]; });
          layers.forEach(function (layer) { layer.setLatLngs(moved); });
        });
        handle.on('dragend', function (ev) {
          if (state.placing) { renderManualPinsOnMap(); return; }
          var ll = ev.target.getLatLng();
          moveManualPin(pin.id, ll.lat, ll.lng, { fromDrag: true });
        });
        state.manualMarkerGroup.addLayer(handle);
        return;
      }
      var marker = L.marker([pin.lat, pin.lon], {
        pane: 'manualPinPane',
        icon: manualPinIcon(pin, { selected: selected }),
        draggable: !state.placing && !state.manualSaving,
        interactive: !state.placing,
        keyboard: true,
        title: pin.name + ' — manual pin (not in OSM counts)',
        riseOnHover: true,
        zIndexOffset: selected ? 600 : 0
      });
      marker.bindPopup(function () { return manualPinPopupHtml(pin); }, {
        maxWidth: 330, minWidth: 250, autoPanPadding: [26, 26]
      });
      marker.bindTooltip(R.esc('Manual pin: ' + pin.name), { direction: 'top', offset: [0, -30] });
      marker.on('dragstart', function () { marker.closePopup(); });
      marker.on('dragend', function (ev) {
        if (state.placing) { renderManualPinsOnMap(); return; }
        var ll = ev.target.getLatLng();
        moveManualPin(pin.id, ll.lat, ll.lng, { fromDrag: true });
      });
      state.manualMarkers[pin.id] = marker;
      state.manualMarkerGroup.addLayer(marker);
    });

    if (state.manualShow) {
      if (state.manualShapeGroup.getLayers().length) state.manualShapeGroup.addTo(reg.map);
      if (state.manualMarkerGroup.getLayers().length) state.manualMarkerGroup.addTo(reg.map);
    }
    state.placingGroup.addTo(reg.map);
    state.draftGroup.addTo(reg.map);
    renderPlacingOverlay(reg);
    renderDraftOverlay(reg);
    restackVectorOrder(reg);
  }

  function setManualStatus(message, kind) {
    var box = el('manualPinStatus');
    if (!box) return;
    if (!message) {
      box.hidden = true;
      box.textContent = '';
      box.className = 'manual-pin-status';
      return;
    }
    box.textContent = message;
    box.className = 'manual-pin-status' + (kind ? ' is-' + kind : '');
    box.hidden = false;
  }

  function addButtonLabel() {
    if (state.placing) {
      if (state.placing.mode === 'move' || (state.placing.mode === 'new' && state.placing.geometry_type === 'point')) return 'Cancel placing';
      return 'Cancel drawing';
    }
    if (state.drawGeom === 'line') return '＋ Draw line on map';
    if (state.drawGeom === 'polygon') return '＋ Draw area on map';
    return '＋ Drop a pin on map';
  }

  function renderManualList() {
    var wrap = el('manualPinList');
    if (!wrap) return;
    if (!state.manualLoaded) {
      wrap.innerHTML = '<p class="manual-pin-empty">Loading manual pins…</p>';
      return;
    }
    if (state.manualError) {
      wrap.innerHTML = '<p class="manual-pin-empty">Manual pins are unavailable: ' + R.esc(state.manualError) + '</p>';
      return;
    }
    var pins = state.manualPins || [];
    if (!pins.length) {
      wrap.innerHTML = '<p class="manual-pin-empty">No manual pins yet. Pick Point, Line or Area above and click <strong>' +
        R.esc(addButtonLabel()) + '</strong> to add missing infrastructure that OSM does not map.</p>';
      return;
    }
    var items = pins.map(function (pin) {
      var confirm = state.confirmDeleteId === pin.id;
      var g = geometryTypeOf(pin);
      var geomText = g === 'point' ? 'Point' : (g === 'line' ? 'Line' : 'Area') + ' · ' + pinCoords(pin).length + ' pts';
      var sub = (pin.type_short || pin.type_label || R.titleCase(pin.type)) + ' · ' + geomText + ' · ' +
        fmtLatLon(pin.lat, pin.lon) + (pin.inside_corridor === false ? ' · outside OSM corridor' : '');
      return '<li class="manual-pin-item" data-pin-id="' + R.esc(pin.id) + '" data-pin-geometry="' + R.esc(g) + '">' +
        '<button type="button" class="manual-pin-item-main" data-manual-action="focus" data-pin-id="' + R.esc(pin.id) + '" title="Show on map and open details">' +
        '<span class="manual-pin-dot is-' + R.esc(g) + '" style="--pin-color:' + R.esc(pinColor(pin)) + '"></span>' +
        '<span class="manual-pin-item-copy"><strong>' + R.esc(pin.name) + '</strong><small>' + R.esc(sub) + '</small></span></button>' +
        '<span class="manual-pin-item-actions">' +
        '<button type="button" class="manual-pin-mini" data-manual-action="edit" data-pin-id="' + R.esc(pin.id) + '">Edit</button>' +
        '<button type="button" class="manual-pin-mini" data-manual-action="move" data-pin-id="' + R.esc(pin.id) + '">Move</button>' +
        '<button type="button" class="manual-pin-mini is-danger' + (confirm ? ' is-confirm' : '') + '" data-manual-action="delete" data-pin-id="' + R.esc(pin.id) + '">' +
        (confirm ? 'Confirm delete' : 'Delete') + '</button>' +
        '</span></li>';
    }).join('');
    wrap.innerHTML = '<div class="manual-pin-list-head"><span class="eyebrow">Saved manual pins</span>' +
      '<span class="muted small">' + R.fmtNum(pins.length) + ' pin' + (pins.length === 1 ? '' : 's') +
      ' · excluded from all OSM counts and statistics</span></div>' +
      '<ul class="manual-pin-items">' + items + '</ul>';
  }

  function renderManualPanel() {
    // Do not create the Leaflet map here: the panel renders before the
    // payload arrives and the map container is hidden until data loads.
    var mapEl = el('infraMap');
    var reg = mapEl && mapEl.classList.contains('leaflet-container') ? R.getMap('infraMap') : null;
    var addBtn = el('manualPinAdd');
    var showBox = el('manualPinShow');
    var geomSel = el('manualPinGeom');
    if (showBox) showBox.checked = !!state.manualShow;
    var blocked = !!state.manualError || !reg || !(state.infraTypes || []).length;
    if (geomSel) {
      geomSel.disabled = blocked || !!state.placing;
      if (geomSel.value !== state.drawGeom) geomSel.value = state.drawGeom;
    }
    if (addBtn) {
      addBtn.disabled = blocked;
      addBtn.textContent = addButtonLabel();
      addBtn.setAttribute('aria-pressed', state.placing ? 'true' : 'false');
      addBtn.title = state.manualError ? 'Manual pin store unavailable' : (!reg ? 'Map unavailable' : '');
    }
    var mode = el('manualPinMode');
    var modeText = el('manualPinModeText');
    var undoBtn = el('manualPinUndoPoint');
    var finishBtn = el('manualPinFinishDraw');
    if (mode) mode.hidden = !state.placing;
    var isDraw = !!(state.placing && state.placing.mode !== 'move' && state.placing.geometry_type !== 'point');
    if (undoBtn) undoBtn.hidden = !isDraw;
    if (finishBtn) finishBtn.hidden = !isDraw;
    if (isDraw) {
      var g = state.placing.geometry_type;
      var n = (state.placing.vertices || []).length;
      var min = g === 'polygon' ? 3 : 2;
      if (undoBtn) undoBtn.disabled = n === 0;
      if (finishBtn) {
        finishBtn.disabled = n < min;
        finishBtn.textContent = g === 'polygon' ? 'Finish area' : 'Finish line';
      }
    }
    if (state.placing && modeText) {
      if (state.placing.mode === 'move') {
        var p = findPin(state.placing.pinId);
        modeText.textContent = 'Click the map to move "' + (p ? p.name : 'pin') + '". You can also drag ' +
          (geometryTypeOf(p) === 'point' ? 'pins directly' : 'the shape handle') + '. Esc cancels.';
      } else if (isDraw) {
        var gg = state.placing.geometry_type;
        var nn = (state.placing.vertices || []).length;
        var finishLabel = gg === 'polygon' ? 'Finish area' : 'Finish line';
        modeText.textContent = (state.placing.mode === 'redraw' ? 'Redrawing: click' : 'Click') +
          ' the map to add points ' + (gg === 'polygon' ? 'around the boundary' : 'along the line') +
          ' (' + nn + ' added). Double-click the last point, press Enter or click ' + finishLabel + '. Esc cancels.';
      } else if (state.placing.mode === 'redraw') {
        modeText.textContent = 'Click the map to place the point again. Esc cancels.';
      } else {
        modeText.textContent = 'Click the map where the missing infrastructure is located. Esc cancels.';
      }
    }
    var mapEl2 = el('infraMap');
    if (mapEl2) mapEl2.classList.toggle('is-placing-pin', !!state.placing);
    renderManualList();
  }

  function currentFormGeometry() {
    if (state.formMode === 'edit' && state.editingId) {
      var pin = findPin(state.editingId);
      if (pin) {
        if (state.draft) {
          return { geometry_type: state.draft.geometry_type, coords: state.draft.coords,
            lat: state.draft.lat, lon: state.draft.lon, redrawn: !!state.draftRedrawn };
        }
        return { geometry_type: geometryTypeOf(pin), coords: pinCoords(pin), lat: pin.lat, lon: pin.lon, redrawn: false };
      }
    }
    if (state.draft) {
      return { geometry_type: state.draft.geometry_type, coords: state.draft.coords,
        lat: state.draft.lat, lon: state.draft.lon, redrawn: !!state.draftRedrawn };
    }
    return null;
  }

  function updateManualCoordsText() {
    var box = el('manualPinCoords');
    if (!box) return;
    var c = currentFormGeometry();
    if (!c) { box.textContent = ''; return; }
    var inside = c.lat >= 22.25 && c.lat <= 23.76 && c.lon >= 90.36 && c.lon <= 92.03;
    box.innerHTML = 'Location: <strong>' + fmtLatLon(c.lat, c.lon) + '</strong>' +
      (c.geometry_type === 'point' ? '' : ' <span class="muted">(shape anchor)</span>') + ' · ' +
      (inside ? 'inside the OSM snapshot corridor' : 'outside the OSM snapshot corridor (still saved as a manual pin; never used in statistics)');
  }

  function updateManualGeometryInfo() {
    var info = el('manualPinGeomInfo');
    if (!info) return;
    var c = currentFormGeometry();
    var redrawBtn = el('manualPinRedraw');
    if (!c) { info.textContent = ''; if (redrawBtn) redrawBtn.hidden = true; return; }
    var g = c.geometry_type || 'point';
    info.innerHTML = '<span class="manual-pin-geom-swatch is-' + R.esc(g) + '" style="--pin-color:' + R.esc(draftTypeColor()) + '"></span>' +
      '<span><strong>Geometry:</strong> ' + R.esc(geometrySummary(g, c.coords)) +
      (c.redrawn ? ' <em>· redrawn — press ' + (state.formMode === 'edit' ? 'Update pin' : 'Save pin') + ' to keep</em>' : '') + '</span>';
    if (redrawBtn) {
      redrawBtn.hidden = false;
      redrawBtn.textContent = g === 'point' ? 'Re-place point' : (g === 'line' ? 'Redraw line' : 'Redraw area');
    }
  }

  function openManualForm(mode, pin, opts) {
    var form = el('manualPinForm');
    if (!form) return;
    opts = opts || {};
    state.formMode = mode;
    state.editingId = mode === 'edit' && pin ? pin.id : null;
    state.draftRedrawn = !!opts.redrawn;
    state.confirmDeleteId = null;
    state.placing = null;
    var reg = ensureManualMapBinding();
    if (reg && reg.map.doubleClickZoom) reg.map.doubleClickZoom.enable();
    if (el('manualPinId')) el('manualPinId').value = state.editingId || '';
    populateManualPinTypes();
    var typeSel = el('manualPinType');
    var vals = opts.values || null;
    if (mode === 'edit' && pin) {
      if (typeSel) typeSel.value = (vals && vals.type) || pin.type;
      if (el('manualPinName')) el('manualPinName').value = vals ? vals.name : (pin.name || '');
      if (el('manualPinNotes')) el('manualPinNotes').value = vals ? vals.notes : (pin.notes || '');
    } else {
      var curSel = (vals && vals.type) || (el('iInfra') ? el('iInfra').value : '');
      if (typeSel) typeSel.value = typeMeta(curSel) ? curSel : ((state.infraTypes[0] || {}).key || '');
      if (el('manualPinName')) el('manualPinName').value = vals ? vals.name : '';
      if (el('manualPinNotes')) el('manualPinNotes').value = vals ? vals.notes : '';
    }
    if (el('manualPinSave')) {
      el('manualPinSave').disabled = false;
      el('manualPinSave').textContent = mode === 'edit' ? 'Update pin' : 'Save pin';
    }
    var msg = el('manualPinFormMsg');
    if (msg) { msg.hidden = true; msg.textContent = ''; }
    if (el('manualPinName')) el('manualPinName').classList.remove('is-invalid');
    form.hidden = false;
    updateManualCoordsText();
    updateManualGeometryInfo();
    renderManualPinsOnMap();
    renderManualPanel();
    if (form.scrollIntoView) { try { form.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (e) { /* ignore */ } }
    if (el('manualPinName')) {
      try { el('manualPinName').focus({ preventScroll: true }); } catch (e) { el('manualPinName').focus(); }
    }
  }

  function closeManualForm() {
    var form = el('manualPinForm');
    var reg = ensureManualMapBinding();
    if (reg && reg.map.doubleClickZoom) reg.map.doubleClickZoom.enable();
    state.formMode = null;
    state.editingId = null;
    state.draft = null;
    state.draftRedrawn = false;
    state.placing = null;
    state.manualSaving = false;
    if (form) form.hidden = true;
    if (el('manualPinSave')) { el('manualPinSave').disabled = false; el('manualPinSave').textContent = 'Save pin'; }
    var msg = el('manualPinFormMsg');
    if (msg) { msg.hidden = true; msg.textContent = ''; }
    if (el('manualPinName')) el('manualPinName').classList.remove('is-invalid');
    renderManualPinsOnMap();
    renderManualPanel();
  }

  function readFormValues() {
    return {
      type: el('manualPinType') ? el('manualPinType').value : '',
      name: el('manualPinName') ? el('manualPinName').value : '',
      notes: el('manualPinNotes') ? el('manualPinNotes').value : ''
    };
  }

  function beginPlacing(mode, pinId, opts) {
    if (state.manualSaving) return;
    if (state.manualError) { setManualStatus('Manual pins are unavailable: ' + state.manualError, 'error'); return; }
    var reg = ensureManualMapBinding();
    if (!reg) { setManualStatus('The map is unavailable, so a pin cannot be placed.', 'error'); return; }
    opts = opts || {};
    var geom = opts.geometry_type || state.drawGeom || 'point';
    state.placing = {
      mode: mode || 'new', pinId: pinId || null, geometry_type: geom,
      vertices: [], cursor: null, lastClick: null, stash: opts.stash || null
    };
    state.draft = null;
    state.formMode = null;
    state.editingId = null;
    state.confirmDeleteId = null;
    var form = el('manualPinForm');
    if (form) form.hidden = true;
    var msg = el('manualPinFormMsg');
    if (msg) { msg.hidden = true; msg.textContent = ''; }
    if (el('manualPinName')) el('manualPinName').classList.remove('is-invalid');
    if (!state.manualShow) {
      state.manualShow = true;
      if (el('manualPinShow')) el('manualPinShow').checked = true;
    }
    reg.map.closePopup();
    if (geom !== 'point' && reg.map.doubleClickZoom) reg.map.doubleClickZoom.disable();
    renderManualPinsOnMap();
    renderManualPanel();
    setManualStatus('', '');
    var mapEl = el('infraMap');
    if (mapEl && mapEl.scrollIntoView) { try { mapEl.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e) { /* ignore */ } }
  }

  function endPlacingRestore(placing) {
    var reg = ensureManualMapBinding();
    if (reg && reg.map.doubleClickZoom) reg.map.doubleClickZoom.enable();
    state.placing = null;
    if (placing && placing.stash) {
      state.draft = placing.stash.draft || null;
      state.draftRedrawn = !!placing.stash.draftRedrawn;
      var pin = placing.stash.pinId ? findPin(placing.stash.pinId) : null;
      openManualForm(placing.stash.formMode, pin, { values: placing.stash.values, redrawn: !!placing.stash.draftRedrawn });
    } else {
      renderManualPinsOnMap();
      renderManualPanel();
    }
  }

  function cancelPlacing() {
    if (!state.placing) return;
    endPlacingRestore(state.placing);
  }

  function completeDrawing(draft) {
    var placing = state.placing;
    var reg = ensureManualMapBinding();
    if (reg && reg.map.doubleClickZoom) reg.map.doubleClickZoom.enable();
    state.placing = null;
    state.draft = draft;
    if (reg) reg.map.closePopup();
    if (placing && placing.mode === 'redraw' && placing.stash) {
      var pin = placing.stash.pinId ? findPin(placing.stash.pinId) : null;
      openManualForm(placing.stash.formMode, pin, { values: placing.stash.values, redrawn: true });
    } else {
      openManualForm('new', null);
      var word = draft.geometry_type === 'point' ? 'Pin placed at' : (draft.geometry_type === 'line' ? 'Line drawn at' : 'Area drawn at');
      setManualStatus(word + ' ' + fmtLatLon(draft.lat, draft.lon) + '. Choose a type and enter a name, then save.', 'info');
    }
  }

  function finishPlacing() {
    var placing = state.placing;
    if (!placing || placing.mode === 'move') return;
    var geom = placing.geometry_type;
    if (geom === 'point') return;
    var coords = (placing.vertices || []).map(function (v) { return [v.lat, v.lon]; });
    while (coords.length > 1 && coords[coords.length - 1][0] === coords[coords.length - 2][0] &&
           coords[coords.length - 1][1] === coords[coords.length - 2][1]) coords.pop();
    var min = geom === 'polygon' ? 3 : 2;
    if (coords.length < min) {
      setManualStatus((geom === 'polygon' ? 'Add at least 3 corners to draw an area' : 'Add at least 2 points to draw a line') +
        ' (' + coords.length + ' added so far).', 'error');
      return;
    }
    if (geom === 'polygon' && polygonAreaM2(coords) < 1) {
      setManualStatus('The area is too thin — add corners that enclose some space.', 'error');
      return;
    }
    completeDrawing(makeDraftGeometry(geom, coords));
  }

  function undoPlacingVertex() {
    var placing = state.placing;
    if (!placing || placing.geometry_type === 'point' || placing.mode === 'move') return;
    if (!placing.vertices || !placing.vertices.length) return;
    placing.vertices.pop();
    placing.lastClick = null;
    renderPlacingOverlay();
    renderManualPanel();
    setManualStatus('', '');
  }

  function onMapClick(ev) {
    var placing = state.placing;
    if (!placing || state.manualSaving) return;
    var reg = R.getMap('infraMap');
    var lat = Number(Number(ev.latlng.lat).toFixed(6));
    var lon = Number(Number(ev.latlng.lng).toFixed(6));
    if (placing.mode === 'move') {
      var pinId = placing.pinId;
      state.placing = null;
      if (reg) reg.map.closePopup();
      renderManualPinsOnMap();
      renderManualPanel();
      moveManualPin(pinId, lat, lon, { fromDrag: false, openPopup: true });
      return;
    }
    var geom = placing.geometry_type;
    if (geom === 'point') {
      completeDrawing(makeDraftGeometry('point', [[lat, lon]]));
      return;
    }
    var verts = placing.vertices;
    var last = verts[verts.length - 1];
    if (last && last.lat === lat && last.lon === lon) return; // ignore exact duplicate click
    // The second click of a double-click arrives as another map click just
    // before the dblclick event.  Treat two rapid clicks at the same spot as
    // "finish drawing" so the double-clicked point is not added twice.
    var now = Date.now();
    var lc = placing.lastClick;
    if (lc && (now - lc.t) < 380) {
      var a = reg.map.latLngToContainerPoint([lc.lat, lc.lon]);
      var b = reg.map.latLngToContainerPoint([lat, lon]);
      if (a.distanceTo(b) <= 10) {
        placing.lastClick = null;
        finishPlacing();
        return;
      }
    }
    placing.lastClick = { t: now, lat: lat, lon: lon };
    verts.push({ lat: lat, lon: lon });
    renderPlacingOverlay(reg);
    renderManualPanel();
    setManualStatus('', '');
  }

  function onMapDblClick(ev) {
    var placing = state.placing;
    if (!placing || placing.mode === 'move' || placing.geometry_type === 'point') return;
    if (ev && ev.originalEvent && ev.originalEvent.preventDefault) ev.originalEvent.preventDefault();
    finishPlacing();
  }

  function onMapMove(ev) {
    var placing = state.placing;
    if (!placing || placing.geometry_type === 'point' || placing.mode === 'move') return;
    if (!state.rubberLine) return;
    placing.cursor = { lat: ev.latlng.lat, lon: ev.latlng.lng };
    var pts = placing.vertices || [];
    if (!pts.length) return;
    var last = [pts[pts.length - 1].lat, pts[pts.length - 1].lon];
    state.rubberLine.setLatLngs([last, [ev.latlng.lat, ev.latlng.lng]]);
  }

  function beginRedraw() {
    if (state.manualSaving || !state.formMode) return;
    var c = currentFormGeometry();
    if (!c) return;
    var pinId = state.formMode === 'edit' ? state.editingId : null;
    var stash = { formMode: state.formMode, pinId: pinId, values: readFormValues(), draft: state.draft,
      draftRedrawn: !!state.draftRedrawn };
    beginPlacing('redraw', pinId, { geometry_type: c.geometry_type, stash: stash });
  }

  function moveManualPin(id, lat, lon, opts) {
    opts = opts || {};
    var pin = findPin(id);
    if (!pin || state.manualSaving) return;
    var prev = { lat: pin.lat, lon: pin.lon, updated_at: pin.updated_at };
    pin.lat = Number(Number(lat).toFixed(6));
    pin.lon = Number(Number(lon).toFixed(6));
    state.manualSaving = true;
    state.confirmDeleteId = null;
    if (!opts.fromDrag) { renderManualPinsOnMap(); renderManualPanel(); }
    requestJson('/api/research/manual-infrastructure/' + encodeURIComponent(id), 'PATCH', { lat: pin.lat, lon: pin.lon })
      .then(function (data) {
        state.manualSaving = false;
        replacePin(data.pin);
        renderManualPinsOnMap();
        renderManualPanel();
        if (state.formMode === 'edit') { updateManualCoordsText(); updateManualGeometryInfo(); }
        setManualStatus('Moved manual pin "' + data.pin.name + '".', 'ok');
        if (opts.openPopup) openManualPinPopup(id);
      }).catch(function (err) {
        state.manualSaving = false;
        pin.lat = prev.lat;
        pin.lon = prev.lon;
        pin.updated_at = prev.updated_at;
        renderManualPinsOnMap();
        renderManualPanel();
        if (state.formMode === 'edit') { updateManualCoordsText(); updateManualGeometryInfo(); }
        setManualStatus('Could not move manual pin: ' + errMessage(err), 'error');
      });
  }

  function onManualSubmit(ev) {
    ev.preventDefault();
    if (state.manualSaving) return;
    var typeSel = el('manualPinType'), nameInput = el('manualPinName'), notesInput = el('manualPinNotes');
    var msg = el('manualPinFormMsg');
    var type = typeSel ? typeSel.value : '';
    var name = nameInput ? String(nameInput.value || '').replace(/\s+/g, ' ').trim() : '';
    var notes = notesInput ? String(notesInput.value || '').replace(/\s+/g, ' ').trim() : '';
    function formError(text) {
      if (msg) { msg.textContent = text; msg.hidden = false; }
      if (nameInput) { nameInput.classList.add('is-invalid'); nameInput.focus(); }
    }
    if (!type || !typeMeta(type)) { formError('Choose an infrastructure type.'); return; }
    if (!name) { formError('Enter a name for this infrastructure.'); return; }
    if (name.length > 120) { formError('Name must be 120 characters or fewer.'); return; }
    if (notes.length > 500) { formError('Notes must be 500 characters or fewer.'); return; }
    if (nameInput) nameInput.classList.remove('is-invalid');
    if (msg) { msg.hidden = true; msg.textContent = ''; }
    var editing = state.formMode === 'edit' ? findPin(state.editingId) : null;
    if (!editing && !state.draft) { formError('Place or draw the feature on the map first.'); return; }
    var geom = editing && !state.draft ? { geometry_type: geometryTypeOf(editing), coords: pinCoords(editing) } : state.draft;
    var url = '/api/research/manual-infrastructure' + (editing ? '/' + encodeURIComponent(editing.id) : '');
    var body;
    if (editing) {
      body = { type: type, name: name, notes: notes };
      if (state.draft) { body.geometry_type = geom.geometry_type; body.coords = geom.coords; }
    } else {
      body = { type: type, name: name, notes: notes, geometry_type: geom.geometry_type, coords: geom.coords };
      if (geom.geometry_type === 'point') { body.lat = geom.lat; body.lon = geom.lon; }
    }
    state.manualSaving = true;
    var saveBtn = el('manualPinSave');
    var saveLabel = saveBtn ? saveBtn.textContent : '';
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = editing ? 'Updating…' : 'Saving…'; }
    requestJson(url, editing ? 'PATCH' : 'POST', body).then(function (data) {
      state.manualSaving = false;
      replacePin(data.pin);
      var savedName = data.pin.name;
      state.formMode = null;
      state.editingId = null;
      state.draft = null;
      state.draftRedrawn = false;
      state.confirmDeleteId = null;
      var form = el('manualPinForm');
      if (form) form.hidden = true;
      if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = 'Save pin'; }
      var msgEl = el('manualPinFormMsg');
      if (msgEl) { msgEl.hidden = true; msgEl.textContent = ''; }
      renderManualPinsOnMap();
      renderManualPanel();
      setManualStatus((editing ? 'Updated manual pin "' : 'Saved manual pin "') + savedName +
        '". Stored separately — not included in OSM counts or statistics.', 'ok');
      openManualPinPopup(data.pin.id);
    }).catch(function (err) {
      state.manualSaving = false;
      if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = saveLabel || 'Save pin'; }
      if (msg) { msg.textContent = errMessage(err); msg.hidden = false; }
    });
  }

  function openManualPinPopup(id, pan) {
    var reg = R.getMap('infraMap');
    var pin = findPin(id);
    if (!reg || !pin) return;
    if (!state.manualShow) {
      state.manualShow = true;
      if (el('manualPinShow')) el('manualPinShow').checked = true;
      renderManualPinsOnMap();
    }
    var layer = state.manualMarkers[id];
    if (!layer) return;
    var g = geometryTypeOf(pin);
    if (pan) {
      if (g === 'point') {
        var z = Math.max(reg.map.getZoom() || 8, 13);
        reg.map.setView([pin.lat, pin.lon], z, { animate: false });
      } else {
        try { reg.map.fitBounds(pinCoords(pin), { padding: [46, 46], maxZoom: 17, animate: false }); }
        catch (e) { reg.map.setView([pin.lat, pin.lon], Math.max(reg.map.getZoom() || 8, 14), { animate: false }); }
      }
    }
    if (g === 'point') layer.openPopup();
    else layer.openPopup(L.latLng(pin.lat, pin.lon));
  }

  function refreshManualPopup(id) {
    var layer = state.manualMarkers[id];
    if (layer && layer.isPopupOpen()) {
      layer.closePopup();
      layer.openPopup();
    }
  }

  function deleteManualPin(id) {
    if (state.manualSaving) return;
    var pin = findPin(id);
    state.manualSaving = true;
    requestJson('/api/research/manual-infrastructure/' + encodeURIComponent(id), 'DELETE')
      .then(function () {
        state.manualSaving = false;
        state.confirmDeleteId = null;
        var layer = state.manualMarkers[id];
        if (layer && layer.isPopupOpen()) layer.closePopup();
        state.manualPins = state.manualPins.filter(function (p) { return p.id !== id; });
        if (state.editingId === id) {
          state.formMode = null;
          state.editingId = null;
          state.draft = null;
          var form = el('manualPinForm');
          if (form) form.hidden = true;
        }
        if (state.placing && state.placing.pinId === id) state.placing = null;
        renderManualPinsOnMap();
        renderManualPanel();
        setManualStatus('Deleted manual pin "' + (pin ? pin.name : id) + '".', 'ok');
      }).catch(function (err) {
        state.manualSaving = false;
        state.confirmDeleteId = null;
        renderManualPanel();
        refreshManualPopup(id);
        setManualStatus('Could not delete manual pin: ' + errMessage(err), 'error');
      });
  }

  function handleManualAction(action, id) {
    if (action === 'focus') {
      state.confirmDeleteId = null;
      renderManualList();
      openManualPinPopup(id, true);
      return;
    }
    if (action === 'edit') {
      var pin = findPin(id);
      if (!pin) return;
      state.placing = null;
      state.draft = null;
      if (!state.manualShow) {
        state.manualShow = true;
        if (el('manualPinShow')) el('manualPinShow').checked = true;
      }
      openManualForm('edit', pin);
      return;
    }
    if (action === 'move') {
      beginPlacing('move', id);
      return;
    }
    if (action === 'delete') {
      if (state.confirmDeleteId !== id) {
        state.confirmDeleteId = id;
        renderManualList();
        refreshManualPopup(id);
        return;
      }
      deleteManualPin(id);
    }
  }

  function loadManualPins() {
    return R.api('/api/research/manual-infrastructure').then(function (data) {
      state.manualPins = Array.isArray(data && data.pins) ? data.pins : [];
      state.manualLoaded = true;
      state.manualError = '';
      renderManualPanel();
      if (state.data && state.data.available) renderManualPinsOnMap();
    }).catch(function (err) {
      state.manualLoaded = true;
      state.manualError = errMessage(err);
      state.manualPins = [];
      renderManualPanel();
      if (state.data && state.data.available) renderManualPinsOnMap();
    });
  }

  function bindManual() {
    var addBtn = el('manualPinAdd');
    if (addBtn) addBtn.addEventListener('click', function () {
      if (state.placing) { cancelPlacing(); return; }
      var geomSel = el('manualPinGeom');
      if (geomSel) state.drawGeom = geomSel.value || 'point';
      beginPlacing('new', null, { geometry_type: state.drawGeom });
    });
    var geomSel = el('manualPinGeom');
    if (geomSel) geomSel.addEventListener('change', function () {
      state.drawGeom = geomSel.value || 'point';
      renderManualPanel();
      if (!state.placing && !state.formMode) {
        if (state.drawGeom === 'line') {
          setManualStatus('Line selected — click “＋ Draw line on map”, then click points along the line on the map.', 'info');
        } else if (state.drawGeom === 'polygon') {
          setManualStatus('Area selected — click “＋ Draw area on map”, then click corners around the boundary on the map.', 'info');
        } else {
          setManualStatus('', '');
        }
      }
    });
    var cancelPlace = el('manualPinCancelPlace');
    if (cancelPlace) cancelPlace.addEventListener('click', cancelPlacing);
    var undoBtn = el('manualPinUndoPoint');
    if (undoBtn) undoBtn.addEventListener('click', undoPlacingVertex);
    var finishBtn = el('manualPinFinishDraw');
    if (finishBtn) finishBtn.addEventListener('click', finishPlacing);
    var redrawBtn = el('manualPinRedraw');
    if (redrawBtn) redrawBtn.addEventListener('click', beginRedraw);
    var showBox = el('manualPinShow');
    if (showBox) showBox.addEventListener('change', function () {
      state.manualShow = !!showBox.checked;
      var reg = R.getMap('infraMap');
      if (!state.manualShow && reg) reg.map.closePopup();
      renderManualPinsOnMap();
    });
    var form = el('manualPinForm');
    if (form) form.addEventListener('submit', onManualSubmit);
    var formCancel = el('manualPinFormCancel');
    if (formCancel) formCancel.addEventListener('click', closeManualForm);
    var typeSel = el('manualPinType');
    if (typeSel) typeSel.addEventListener('change', function () {
      if (state.draft && !state.placing) {
        var reg = ensureManualMapBinding();
        renderDraftOverlay(reg);
        updateManualGeometryInfo();
      }
    });
    var nameInput = el('manualPinName');
    if (nameInput) nameInput.addEventListener('input', function () { nameInput.classList.remove('is-invalid'); });
    document.addEventListener('click', function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-manual-action]') : null;
      if (!btn) return;
      ev.preventDefault();
      handleManualAction(btn.getAttribute('data-manual-action'), btn.getAttribute('data-pin-id') || btn.getAttribute('data-pin'));
    });
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') {
        if (state.placing) cancelPlacing();
        else if (state.formMode) closeManualForm();
        return;
      }
      var t = ev.target || {};
      var tag = String(t.tagName || '').toUpperCase();
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || t.isContentEditable) return;
      if (!state.placing || state.placing.mode === 'move' || state.placing.geometry_type === 'point') return;
      if (ev.key === 'Enter') { ev.preventDefault(); finishPlacing(); }
      else if (ev.key === 'Backspace') { ev.preventDefault(); undoPlacingVertex(); }
    });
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
      var snapRaw = (p.headline || {}).infra_snapshot || {};
      var snapMeta = R.normalizeInfraSnapshot(snapRaw);
      var snapKindText = snapMeta.kind === 'year_specific'
        ? 'year-specific snapshot for ' + (snapMeta.requested_year || snapMeta.snapshot_year)
        : (snapMeta.kind === 'fallback'
          ? 'explicit fallback to the current ' + snapMeta.snapshot_year + ' snapshot (no ' + (snapMeta.requested_year || 'selected') + ' snapshot exists)'
          : 'current snapshot for the all-built-years/default view (not year-specific here)');
      items.push('OSM snapshot for this view: ' + snapMeta.snapshot_label + ' — ' + snapKindText + '.');
      var dd = snapRaw.dedupe || {};
      var ts = (snapRaw.osm_base_timestamps || [])[0] || ((snapRaw.pbf || {}).header_timestamp) || null;
      items.push('OSM snapshot: ' + (snapRaw.source || 'OpenStreetMap') + ' · ' + (snapRaw.license || 'ODbL') +
        (ts ? ' · OSM data timestamp ' + ts : '') + ' · fetched ' + R.fmtDate(snapRaw.fetched_at) + ' · ' +
        R.fmtNum(snapRaw.feature_count) + ' physical features within ' + R.fmtNum(snapRaw.near_road_km, 1) + ' km of the N1 corridor' +
        (snapRaw.raw_feature_count !== undefined && snapRaw.raw_feature_count !== null
          ? ' (assembled from ' + R.fmtNum(snapRaw.raw_feature_count) + ' raw OSM elements; ' + R.fmtNum(dd.removed_total) + ' duplicate/yard elements merged or excluded)'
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
    renderManualPanel();
    renderCharts(p);
    renderInfraTable(p);
    renderByCategory(p);
    renderGeography(p);
    renderNotes(p);
  }

  function load() {
    var seq = ++state.seq;
    var pf = params();
    var sig = JSON.stringify([pf.district, pf.category, pf.hotspot, pf.infra, pf.threshold]);
    if (state.viewSig !== sig) {
      state.viewSig = sig;
      state.pendingRefit = true;
    }
    var loading = el('infraLoading');
    var errEl = el('infraError');
    var content = el('infraContent');
    show(errEl, false);
    if (!state.data) show(loading, true);
    R.api('/api/research/infrastructure', params()).then(function (data) {
      if (seq !== state.seq) return;
      initFilters(data);
      // Filters now hold their initial values; record that signature so only
      // real non-year filter changes (not the first load) mark a pending refit.
      var cur = params();
      state.viewSig = JSON.stringify([cur.district, cur.category, cur.hotspot, cur.infra, cur.threshold]);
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
    bindManual();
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

  document.addEventListener('DOMContentLoaded', function () { bind(); load(); loadManualPins(); });
})();
