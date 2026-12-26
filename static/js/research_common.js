/* N1 Hotspot Lab — shared helpers for the four research modules */
window.N1Research = (function () {
  'use strict';

  var N = window.N1;
  var charts = {};
  var maps = {};

  function esc(value) { return N.escapeHtml(value); }

  function fmtNum(value, digits) {
    if (value === null || value === undefined || value === '' || Number.isNaN(Number(value))) return '—';
    var d = digits === undefined ? 0 : digits;
    return Number(value).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtPct(value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    return fmtNum(value, digits === undefined ? 1 : digits) + '%';
  }

  function fmtKm(value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    return fmtNum(value, digits === undefined ? 2 : digits) + ' km';
  }

  function fmtM(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    return fmtNum(value, 0) + ' m';
  }

  function fmtDate(value) {
    if (!value) return '—';
    return N.fmtDate(String(value).slice(0, 10));
  }

  function titleCase(value) {
    return String(value || '').replace(/_/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); });
  }

  function qs(params) {
    var parts = [];
    Object.keys(params || {}).forEach(function (key) {
      var v = params[key];
      if (v === null || v === undefined || v === '') return;
      parts.push(encodeURIComponent(key) + '=' + encodeURIComponent(v));
    });
    return parts.length ? '?' + parts.join('&') : '';
  }

  function api(url, params) {
    return N.request(url + qs(params));
  }

  function setOptions(select, options, value) {
    if (!select) return;
    select.innerHTML = (options || []).map(function (o) {
      return '<option value="' + esc(o.value) + '">' + esc(o.label) + '</option>';
    }).join('');
    if (value !== undefined && value !== null) select.value = String(value);
  }

  function yearOptions(catalog, allLabel) {
    var opts = [{ value: 'all', label: allLabel || 'All built years' }];
    (catalog || []).forEach(function (c) {
      opts.push({
        value: String(c.year),
        label: c.year + (c.available ? ' · ' + fmtNum(c.crashes) + ' crashes, ' + c.hotspots + ' hotspots' : ' · no data')
      });
    });
    return opts;
  }

  function kpis(el, items) {
    if (!el) return;
    el.innerHTML = (items || []).map(function (it) {
      return '<div class="research-stat' + (it.tone ? ' is-' + it.tone : '') + '">' +
        '<span class="research-stat-label">' + esc(it.label) + '</span>' +
        '<strong>' + (it.html !== undefined ? it.html : esc(it.value)) + '</strong>' +
        (it.note ? '<span class="research-stat-note">' + esc(it.note) + '</span>' : '') +
        '</div>';
    }).join('');
  }

  function notice(kind, html) {
    return '<div class="research-alert is-' + (kind || 'info') + '">' + html + '</div>';
  }

  function yearPill(year, available) {
    return '<span class="year-chip ' + (available ? 'is-built' : 'is-missing') + '">' + esc(year) +
      (available ? '' : ' · no data') + '</span>';
  }

  function coverageStrip(meta, extra) {
    var built = (meta && meta.available_years) || [];
    var missing = (meta && meta.missing_years) || [];
    var years = [];
    for (var y = 2015; y <= 2026; y += 1) years.push(yearPill(y, built.indexOf(y) >= 0));
    var html = '<div class="coverage-strip">' +
      '<div class="coverage-strip-head"><strong>Dataset coverage ' + esc((meta && meta.period_start) || 2015) + '–' + esc((meta && meta.period_end) || 2026) + '</strong>' +
      '<span>Built: ' + (built.length ? esc(built[0]) + '–' + esc(built[built.length - 1]) : 'none') +
      ' · Missing: ' + (missing.length ? esc(missing.join(', ')) : 'none') + '</span></div>' +
      '<div class="year-chip-row">' + years.join('') + '</div>' +
      (extra || '') + '</div>';
    return html;
  }

  function legend(items) {
    return '<div class="chart-legend-row">' + (items || []).map(function (it) {
      return '<span class="legend-item"><i style="background:' + esc(it.color || '#999') + '"></i>' +
        esc(it.label) + (it.muted ? ' <em>' + esc(it.muted) + '</em>' : '') + '</span>';
    }).join('') + '</div>';
  }

  function statusBadge(site) {
    var color = site.status_color || '#7c8580';
    return '<span class="status-pill" style="--status-color:' + esc(color) + '">' +
      '<i></i>' + esc(site.status_label || site.status || '') + '</span>';
  }

  function availBadge(level) {
    var map = {
      measured: ['is-measured', 'Measured'],
      partial: ['is-partial', 'Partial'],
      unavailable: ['is-unavailable', 'Unavailable'],
      no_data: ['is-unavailable', 'No data']
    };
    var info = map[level] || ['is-unavailable', titleCase(level || 'unavailable')];
    return '<span class="data-pill ' + info[0] + '">' + info[1] + '</span>';
  }

  function pctCell(value, digits) {
    return '<span class="num-strong">' + fmtPct(value, digits) + '</span>';
  }

  /* ------------------------------------------------------------- charts */
  function tooltipStyle() {
    return {
      backgroundColor: 'rgba(18,33,30,.94)', titleFont: { family: 'Inter', size: 11, weight: '600' },
      bodyFont: { family: 'Inter', size: 11 }, padding: 10, cornerRadius: 8, boxPadding: 4,
      displayColors: true
    };
  }

  function destroyChart(id) {
    if (charts[id]) {
      try { charts[id].destroy(); } catch (e) { /* ignore */ }
      delete charts[id];
    }
    var canvas = document.getElementById(id);
    if (canvas) {
      canvas.hidden = false;
      if (window.Chart && !Chart.getChart(canvas)) {
        var stale = canvas.getContext('2d');
        stale.clearRect(0, 0, canvas.width, canvas.height);
      }
      var fb = canvas.parentElement && canvas.parentElement.querySelector('.chart-fallback');
      if (fb) fb.remove();
    }
  }

  function mountChart(id, factory) {
    destroyChart(id);
    var canvas = document.getElementById(id);
    if (!canvas) return null;
    var wrap = canvas.parentElement;
    if (!window.Chart) {
      canvas.hidden = true;
      var fb = document.createElement('div');
      fb.className = 'chart-fallback';
      fb.innerHTML = 'Charts need Chart.js from the internet once.<br>Tables and maps still work.';
      wrap.appendChild(fb);
      return null;
    }
    var cfg;
    try { cfg = factory(canvas); } catch (err) { console.error('Chart config failed for ' + id, err); return null; }
    if (!cfg) return null;
    try {
      var chart = new Chart(canvas.getContext('2d'), cfg);
      charts[id] = chart;
      return chart;
    } catch (err) {
      console.error('Chart failed for ' + id, err);
      var msg = document.createElement('div');
      msg.className = 'chart-fallback';
      msg.textContent = 'This chart could not be drawn.';
      wrap.appendChild(msg);
      return null;
    }
  }

  /* --------------------------------------------------------------- tables */
  function sortValue(cell) {
    if (!cell) return '';
    if (cell.dataset.sortValue !== undefined) return cell.dataset.sortValue;
    return (cell.textContent || '').trim();
  }

  function enableSorting(table) {
    if (!table || table._sortBound) return;
    table._sortBound = true;
    table.addEventListener('click', function (ev) {
      var th = ev.target.closest ? ev.target.closest('th.sortable') : null;
      if (!th || !table.contains(th)) return;
      var thead = table.tHead;
      if (!thead) return;
      var ths = Array.prototype.slice.call(th.parentNode.children);
      var idx = ths.indexOf(th);
      var dir = th.dataset.dir === 'desc' ? 'asc' : 'desc';
      ths.forEach(function (h) { h.removeAttribute('data-dir'); });
      th.dataset.dir = dir;
      var tbody = table.tBodies[0];
      if (!tbody) return;
      var rows = Array.prototype.slice.call(tbody.rows).filter(function (r) {
        return !r.classList.contains('no-sort');
      });
      var numeric = th.dataset.sort === 'num';
      rows.sort(function (a, b) {
        var av = sortValue(a.cells[idx]);
        var bv = sortValue(b.cells[idx]);
        if (numeric) {
          var an = parseFloat(av);
          var bn = parseFloat(bv);
          if (isNaN(an)) an = -Infinity;
          if (isNaN(bn)) bn = -Infinity;
          if (an === bn) return 0;
          return dir === 'asc' ? an - bn : bn - an;
        }
        return dir === 'asc' ? String(av).localeCompare(String(bv)) : String(bv).localeCompare(String(av));
      });
      rows.forEach(function (r) { tbody.appendChild(r); });
    });
  }

  function sortableHead(label, type, extraClass) {
    return '<th class="sortable ' + (extraClass || '') + '" data-sort="' + (type || 'text') + '" scope="col">' +
      esc(label) + '<span class="sort-arrow" aria-hidden="true"></span></th>';
  }

  /* ----------------------------------------------------------------- maps */
  var CURRENT_TILE_URL = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
  var ZOOM_VIEW_HINT = 'Your zoom and centre are kept when you switch year or base imagery; Esri Wayback reuses unchanged tiles, so nearby years can look identical at low zoom — zoom in for the latest detail each dated release actually has.';

  /* OSM infrastructure snapshots follow the selected map year. Every year
     2015–2026 has its own dated OSM snapshot (2026 is the base/current
     snapshot); the all-built-years/default view uses the base 2026 snapshot.
     A year whose snapshot file is missing falls back explicitly with
     snapshot_kind = 'fallback'. */
  function normalizeInfraSnapshot(snap) {
    var s = snap || {};
    var kind = String(s.snapshot_kind || '').toLowerCase();
    if (kind !== 'year_specific' && kind !== 'fallback') kind = 'current';
    var year = s.snapshot_year !== undefined && s.snapshot_year !== null && s.snapshot_year !== '' && isFinite(Number(s.snapshot_year))
      ? Number(s.snapshot_year) : null;
    var reqYear = s.requested_year !== undefined && s.requested_year !== null && s.requested_year !== '' && isFinite(Number(s.requested_year))
      ? Number(s.requested_year) : null;
    var label = s.snapshot_label || (year
      ? (kind === 'year_specific' && year < 2020
        ? 'OSM ' + year + ' snapshot · Geofabrik extract'
        : (kind === 'year_specific' ? 'OSM ' + year + ' snapshot' : 'Current OSM snapshot (' + year + ')'))
      : 'OSM infrastructure snapshot');
    return {
      kind: kind,
      is_year_specific: s.is_year_specific !== undefined ? !!s.is_year_specific : kind === 'year_specific',
      requested_year: reqYear,
      snapshot_year: year,
      snapshot_file: s.snapshot_file || null,
      snapshot_label: label,
      snapshot_fallback_reason: s.snapshot_fallback_reason || null,
      feature_count: s.feature_count,
      raw_feature_count: s.raw_feature_count
    };
  }

  function infraSnapshotTag(snap) {
    var s = normalizeInfraSnapshot(snap);
    if (s.kind === 'year_specific') return s.snapshot_year + ' snapshot (year-specific)';
    if (s.kind === 'fallback') return 'current ' + (s.snapshot_year === null ? '' : s.snapshot_year) + ' snapshot (fallback)';
    return 'current ' + (s.snapshot_year === null ? '' : s.snapshot_year) + ' snapshot';
  }

  function infraSnapshotNote(snap) {
    var s = normalizeInfraSnapshot(snap);
    if (s.kind === 'year_specific') {
      if (s.snapshot_year === 2026) {
        return 'OSM infrastructure layers use the ' + s.snapshot_label + ' for this selected year ' +
          '(year-specific base 2026 snapshot).';
      }
      return 'OSM infrastructure layers use the ' + s.snapshot_label + ' for this selected year ' +
        '(year-specific OSM snapshot, not the current 2026 snapshot).';
    }
    if (s.kind === 'fallback') {
      var sy = s.snapshot_year === null ? 2026 : s.snapshot_year;
      var reason = s.snapshot_fallback_reason || ('The current ' + sy + ' OSM snapshot is shown.');
      return 'OSM infrastructure layers use the current ' + sy + ' OSM snapshot as an explicit fallback. ' + reason;
    }
    return 'OSM infrastructure layers use the ' + s.snapshot_label +
      ' — current snapshot, not year-specific in the all-built-years/default view.';
  }

  /* Base-map imagery descriptors come from each built dataset's build.json
     imagery block (Esri Wayback release/date/tile URL). The all-built-years view
     and years with no built dataset use current Esri World Imagery instead. */
  function normalizeImagery(imagery) {
    var im = imagery || {};
    var kind = String(im.kind || 'current').toLowerCase() === 'historical' ? 'historical' : 'current';
    var year = im.year !== undefined && im.year !== null && im.year !== '' && isFinite(Number(im.year))
      ? Number(im.year) : null;
    var release = im.release !== undefined && im.release !== null && im.release !== '' ? String(im.release) : null;
    var date = im.date || null;
    var available = im.available !== undefined ? !!im.available : true;
    var status = im.status || (kind === 'historical' ? 'ok' : 'current');
    var tileUrl = (kind === 'historical' && im.tile_url) ? im.tile_url : (im.tile_url || CURRENT_TILE_URL);
    var maxZoom = Number(im.max_zoom || 17);
    if (!isFinite(maxZoom) || maxZoom < 1) maxZoom = 17;
    var label = im.label || (kind === 'historical'
      ? ((year || 'Built') + ' imagery · Wayback ' + (date || release || ''))
      : (year && !available ? 'Current Esri imagery (no built dataset for ' + year + ')'
        : (year ? 'Current Esri imagery' : 'Current Esri imagery · all built years')));
    var attribution = im.attribution || ('Imagery &copy; Esri' +
      (kind === 'historical' && date ? ' · Wayback ' + date : ''));
    var note = im.note || '';
    if (!note) {
      if (kind === 'historical') {
        note = 'Dated Esri Wayback release' + (release ? ' ' + release : '') + (date ? ' (' + date + ')' : '') +
          ' from this year’s build.';
      } else if (status === 'all_built_years' || !year) {
        note = 'All built years are shown together, so current Esri imagery is used. Pick a built year for that year’s dated Wayback imagery.';
      } else if (status === 'no_built_dataset' || !available) {
        note = 'No built dataset exists for ' + (year || 'this year') + ', so no historical map is assigned; current Esri imagery is shown.';
      } else {
        note = 'Current Esri imagery is used because this build recorded no historical imagery metadata.';
      }
    }
    return {
      kind: kind,
      status: status,
      available: available,
      is_year_specific: im.is_year_specific !== undefined ? !!im.is_year_specific : (kind === 'historical'),
      year: year,
      release: release,
      date: date,
      label: label,
      note: note,
      source: im.source || (kind === 'historical' ? 'Esri World Imagery Wayback' : 'Esri World Imagery'),
      tile_url: tileUrl,
      max_zoom: maxZoom,
      attribution: attribution
    };
  }

  function imageryBaseName(imagery) {
    var im = normalizeImagery(imagery);
    if (im.kind === 'historical') {
      return 'Satellite · ' + (im.year ? im.year + ' imagery' : 'Wayback imagery');
    }
    if (im.year && !im.available) return 'Satellite · current (no ' + im.year + ' build)';
    if (im.year) return 'Satellite · current';
    return 'Satellite · current (all built years)';
  }

  function imageryNote(imagery, infraMeta) {
    var im = normalizeImagery(imagery);
    var text;
    if (im.kind === 'historical') {
      text = 'Base imagery: ' + im.label + ' (dated Esri Wayback tiles' +
        (im.release ? ', release ' + im.release : '') + ', from the ' + (im.year || 'built') + ' build).';
    } else if (im.year && !im.available) {
      text = 'Base imagery: current Esri World Imagery — no built dataset exists for ' + im.year +
        ', so no ' + im.year + ' historical map is assigned.';
    } else if (im.year) {
      text = 'Base imagery: current Esri World Imagery (no historical imagery metadata was recorded for ' + im.year + ').';
    } else {
      text = 'Base imagery: current Esri World Imagery (all built years are shown together). Pick a built year for that year’s dated Esri Wayback imagery.';
    }
    if (infraMeta) text += ' ' + infraSnapshotNote(infraMeta);
    return text;
  }

  function ensureImageryBadge(reg) {
    if (reg.imageryBadge) return reg.imageryBadge;
    var Badge = L.Control.extend({
      options: { position: 'bottomleft' },
      onAdd: function () {
        var div = L.DomUtil.create('div', 'map-imagery-badge leaflet-control');
        div.setAttribute('role', 'status');
        div.setAttribute('aria-live', 'polite');
        L.DomEvent.disableClickPropagation(div);
        L.DomEvent.disableScrollPropagation(div);
        reg.imageryBadgeEl = div;
        return div;
      }
    });
    reg.imageryBadge = new Badge();
    reg.imageryBadge.addTo(reg.map);
    return reg.imageryBadge;
  }

  function updateImageryBadge(reg, imagery, infraMeta) {
    ensureImageryBadge(reg);
    var badgeEl = reg.imageryBadgeEl;
    if (!badgeEl) return;
    var im = normalizeImagery(imagery);
    var snap = infraMeta ? normalizeInfraSnapshot(infraMeta) : null;
    var stateClass = im.kind === 'historical' ? 'is-historical' : (im.available ? 'is-current' : 'is-missing');
    badgeEl.className = 'map-imagery-badge leaflet-control ' + stateClass;
    badgeEl.setAttribute('data-imagery-status', im.status);
    badgeEl.setAttribute('data-imagery-kind', im.kind);
    badgeEl.setAttribute('data-imagery-year', im.year === null ? '' : String(im.year));
    badgeEl.setAttribute('data-imagery-release', im.release || '');
    badgeEl.setAttribute('data-tile-url', im.tile_url);
    if (snap) {
      badgeEl.setAttribute('data-infra-kind', snap.kind);
      badgeEl.setAttribute('data-infra-year', snap.snapshot_year === null ? '' : String(snap.snapshot_year));
      badgeEl.setAttribute('data-infra-file', snap.snapshot_file || '');
      badgeEl.setAttribute('data-infra-label', snap.snapshot_label);
    }
    var osmLine = snap
      ? '<span class="map-imagery-osm">OSM markers: ' + esc(infraSnapshotTag(snap)) + '</span>'
      : '';
    badgeEl.innerHTML = '<span class="map-imagery-kicker">Base imagery</span>' +
      '<strong class="map-imagery-label">' + esc(im.label) + '</strong>' +
      '<span class="map-imagery-note">' + esc(im.note) + '</span>' + osmLine;
  }

  function mapLayerControl(reg) {
    var base = {};
    base[reg.baseSatName || 'Satellite'] = reg.base.sat;
    base['Streets'] = reg.base.streets;
    var allOverlays = { 'Place names': reg.base.labels };
    Object.keys(reg.layers || {}).forEach(function (k) { allOverlays[k] = reg.layers[k]; });
    return L.control.layers(base, allOverlays, { collapsed: true });
  }

  function applyMapImagery(reg, imagery, infraMeta) {
    if (!reg || !reg.map) return null;
    var im = normalizeImagery(imagery);
    var map = reg.map;
    var current = reg.imagery || null;
    var changed = !current || current.tile_url !== im.tile_url ||
      current.max_zoom !== im.max_zoom || current.attribution !== im.attribution;
    if (changed) {
      var old = reg.base.sat;
      var layer = L.tileLayer(im.tile_url, {
        maxNativeZoom: im.max_zoom, maxZoom: 19, attribution: im.attribution, zIndex: 1
      });
      layer.addTo(map);
      if (old && old !== layer && map.hasLayer(old)) map.removeLayer(old);
      reg.base.sat = layer;
    }
    reg.imagery = im;
    reg.infraSnapshot = infraMeta ? normalizeInfraSnapshot(infraMeta) : null;
    reg.baseSatName = imageryBaseName(im);
    updateImageryBadge(reg, im, infraMeta);
    if (reg.control && reg.layers) {
      reg.control.remove();
      reg.control = mapLayerControl(reg);
      reg.control.addTo(map);
    }
    return im;
  }

  function getMap(elId) {
    var el = document.getElementById(elId);
    if (!el) return null;
    if (!window.L) {
      el.innerHTML = '<div class="map-fallback">The map needs Leaflet from the internet.<br>The tables still work.</div>';
      return null;
    }
    if (maps[elId]) return maps[elId];
    var map = L.map(el, { preferCanvas: true, scrollWheelZoom: true, zoomControl: true }).setView([23.4, 90.9], 8);
    var sat = L.tileLayer(CURRENT_TILE_URL, {
      maxNativeZoom: 17, maxZoom: 19, attribution: 'Imagery &copy; Esri', zIndex: 1
    });
    var streets = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', {
      maxNativeZoom: 17, maxZoom: 19, attribution: 'Tiles &copy; Esri', zIndex: 1
    });
    var labels = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}', {
      maxNativeZoom: 17, maxZoom: 19, zIndex: 2
    });
    sat.addTo(map);
    labels.addTo(map);
    var reg = {
      map: map, base: { sat: sat, streets: streets, labels: labels },
      baseSatName: 'Satellite · current', imagery: null,
      layers: {}, overlayDefaultOn: undefined, control: null, elId: elId
    };
    maps[elId] = reg;
    setTimeout(function () { map.invalidateSize(); }, 160);
    return reg;
  }

  function setMapLayers(reg, overlays, defaultOn) {
    if (!reg) return;
    var map = reg.map;
    if (reg.control) { reg.control.remove(); reg.control = null; }
    Object.keys(reg.layers).forEach(function (k) { map.removeLayer(reg.layers[k]); });
    if (map.hasLayer(reg.base.labels)) map.removeLayer(reg.base.labels);
    reg.layers = overlays;
    reg.overlayDefaultOn = defaultOn;
    map.addLayer(reg.base.labels);
    Object.keys(overlays).forEach(function (k) {
      if (defaultOn === undefined || defaultOn.indexOf(k) >= 0) overlays[k].addTo(map);
    });
    reg.control = mapLayerControl(reg);
    reg.control.addTo(map);
  }

  function fitBounds(reg, coords, opts) {
    if (!reg || !coords || !coords.length) { if (reg) reg.map.setView([23.4, 90.9], 8); return; }
    try { reg.map.fitBounds(coords, opts || { padding: [34, 34], maxZoom: 13 }); } catch (e) { /* ignore */ }
  }

  /* Fit only on the first render. Later re-renders (switching the dated map
     year or base imagery) must keep the user's current zoom and centre. */
  function fitBoundsOnce(reg, coords, opts) {
    if (!reg || !reg.map) return false;
    if (reg.viewInitialized) return false;
    fitBounds(reg, coords, opts);
    reg.viewInitialized = true;
    return true;
  }

  function resetView(reg) {
    if (reg) reg.viewInitialized = false;
  }

  function invalidate(elId) {
    var reg = maps[elId];
    if (reg) setTimeout(function () { reg.map.invalidateSize(); }, 120);
  }

  function popupRow(label, value) {
    return '<div class="popup-row"><span>' + esc(label) + '</span><strong>' + value + '</strong></div>';
  }

  /* --------------------------------------------------------------- drawer */
  var drawerEls = null;
  var drawerOnClose = null;

  function ensureDrawer() {
    if (drawerEls) return drawerEls;
    var back = document.createElement('div');
    back.className = 'research-drawer-backdrop';
    back.id = 'researchDrawerBackdrop';
    back.addEventListener('click', closeDrawer);
    var panel = document.createElement('aside');
    panel.className = 'research-drawer';
    panel.id = 'researchDrawer';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'researchDrawerTitle');
    panel.innerHTML = '<div class="research-drawer-head">' +
      '<div><div class="eyebrow" id="researchDrawerKicker"></div><h2 id="researchDrawerTitle"></h2><p id="researchDrawerSub"></p></div>' +
      '<button type="button" class="drawer-close" id="researchDrawerClose" aria-label="Close panel">×</button></div>' +
      '<div class="research-drawer-body" id="researchDrawerBody"></div>';
    document.body.appendChild(back);
    document.body.appendChild(panel);
    panel.querySelector('#researchDrawerClose').addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && panel.classList.contains('is-open')) closeDrawer();
    });
    drawerEls = { back: back, panel: panel, body: panel.querySelector('#researchDrawerBody'),
      kicker: panel.querySelector('#researchDrawerKicker'), title: panel.querySelector('#researchDrawerTitle'),
      sub: panel.querySelector('#researchDrawerSub') };
    return drawerEls;
  }

  function openDrawer(opts) {
    var d = ensureDrawer();
    d.kicker.textContent = opts.kicker || 'Site profile';
    d.title.textContent = opts.title || '';
    d.sub.innerHTML = opts.subtitle || '';
    d.body.innerHTML = opts.html || '';
    d.body.scrollTop = 0;
    d.back.classList.add('is-open');
    d.panel.classList.add('is-open');
    document.body.classList.add('drawer-open');
    drawerOnClose = opts.onClose || null;
    if (opts.onOpen) opts.onOpen(d.body);
  }

  function closeDrawer() {
    if (!drawerEls) return;
    drawerEls.back.classList.remove('is-open');
    drawerEls.panel.classList.remove('is-open');
    document.body.classList.remove('drawer-open');
    destroyChart('drawerChart');
    if (drawerOnClose) { try { drawerOnClose(); } catch (e) { /* ignore */ } }
    drawerOnClose = null;
  }

  function sharesHtml(landcover, colors) {
    if (!landcover || landcover.status !== 'ok') {
      return '<p class="muted small">' + esc((landcover && landcover.reason) || 'Land cover unavailable.') + '</p>';
    }
    var palette = colors || {
      building: '#e2542c', built_up_proxy: '#b43e1b', tree: '#3b7a3f', vegetation_proxy: '#5c8f4b',
      grass: '#8fb35a', water: '#3f6d9e', cropland: '#d9a441', road: '#5f6663', paved_other: '#a89f8f', bare_land: '#cbb994'
    };
    var labels = {
      building: 'Building', tree: 'Tree', water: 'Water', cropland: 'Cropland', grass: 'Grass / open',
      road: 'Road', paved_other: 'Other paved', bare_land: 'Bare land'
    };
    var shares = landcover.shares || {};
    var rows = Object.keys(shares).map(function (key) {
      if (shares[key] === null || shares[key] === undefined) return '';
      return '<div class="share-row"><span class="share-label">' + esc(labels[key] || titleCase(key)) + '</span>' +
        '<span class="share-track"><i style="width:' + Math.max(0, Math.min(100, Number(shares[key]))) + '%;background:' + (palette[key] || '#888') + '"></i></span>' +
        '<span class="share-val">' + fmtPct(shares[key], 1) + '</span></div>';
    }).join('');
    return '<div class="share-list">' + rows + '</div>' +
      '<p class="muted small">Circle radius ' + fmtM(landcover.radius_m) + ' · imagery ' + esc(landcover.imagery_year || '—') +
      (landcover.imagery_date ? ' (' + esc(landcover.imagery_date) + ')' : '') + ' · ' + esc(landcover.model || 'segmentation model') + '</p>';
  }

  function infraListHtml(infra, catchment, types) {
    if (!infra || !infra[String(catchment)]) return '<p class="muted small">Infrastructure counts unavailable.</p>';
    var block = infra[String(catchment)];
    var rows = (types || []).map(function (t) {
      var n = block[t.key || t] || 0;
      return '<span class="infra-chip' + (n ? '' : ' is-zero') + '">' + esc(t.short || t.label || titleCase(t.key || t)) + ' <b>' + fmtNum(n) + '</b></span>';
    }).join('');
    return '<div class="infra-chip-row">' + rows + '</div>';
  }

  function sourcesHtml(sources) {
    if (!sources) return '';
    return '<dl class="fact-list">' +
      '<div><dt>Crash events</dt><dd>' + esc(sources.events || '—') + '</dd></div>' +
      '<div><dt>Hotspots</dt><dd>' + esc(sources.hotspots || '—') + '</dd></div>' +
      '<div><dt>Land cover</dt><dd>' + esc(sources.segmentation || '—') + '</dd></div>' +
      '</dl>';
  }

  /* ------------------------------------------------ shared OSM infra map overlay
     Every research map (F2 / F3 / F4) draws 12 mapped OSM infrastructure layers
     from the snapshot selected for the map year, with real point / line / polygon
     geometry, clickable popups, shared canvas hit tolerance and a 12-item legend. */
  function ensureInfraPane(map) {
    if (!map) return;
    if (!map.getPane('infraVectorPane')) {
      var pane = map.createPane('infraVectorPane');
      pane.style.zIndex = '430';
    }
  }

  function infraRenderer(map) {
    if (!map) return null;
    ensureInfraPane(map);
    if (!map._n1InfraRenderer) {
      map._n1InfraRenderer = L.canvas({ pane: 'infraVectorPane', padding: 0.1, tolerance: 5 });
    }
    return map._n1InfraRenderer;
  }

  function featureGeometryParts(f) {
    if (f && f.parts && f.parts.length) return f.parts;
    if (f && f.coords && f.coords.length) return [{ type: f.geometry_type || 'point', coords: f.coords }];
    return [{ type: 'point', coords: [[f.lat, f.lon]] }];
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
    var typeName = (meta && (meta.short || meta.label)) || titleCase((f && f.subtype) || 'mapped feature');
    return 'Unnamed ' + typeLower(typeName);
  }

  function featureGeometryLabel(f) {
    var type = String((f && f.geometry_type) || 'point').toLowerCase();
    var base = type === 'polygon' ? 'Polygon' : type === 'line' ? 'Line' : 'Point';
    var parts = featureGeometryParts(f);
    return parts.length > 1 ? base + ' · ' + parts.length + ' geometry parts' : base;
  }

  function featureLabel(f, meta) {
    var typeName = (meta && (meta.short || meta.label)) || titleCase(f.subtype || 'Mapped feature');
    return esc(typeName + ': ' + featureDisplayName(f, meta) +
      (f.osm_id ? ' · OSM ' + (f.osm_type || 'element') + '/' + f.osm_id : '') +
      (f.n_members && f.n_members > 1 ? ' · ' + f.n_members + ' merged OSM members' : ''));
  }

  function featurePopupHtml(f, meta, isSelected) {
    var name = String(f.name || '').trim();
    var typeName = (meta && (meta.short || meta.label)) || titleCase(f.subtype || 'mapped feature');
    var color = (meta && meta.color) || '#146b5e';
    var title = featureDisplayName(f, meta);
    var html = '<div class="research-popup infra-popup" data-osm-feature="1">' +
      '<div class="infra-popup-kicker"><span class="infra-popup-swatch" style="background:' + esc(color) + '"></span>' +
      esc(typeName) + ' <span class="muted">· OSM mapped' + (isSelected ? ' · selected type' : '') + '</span></div>' +
      '<div class="infra-popup-title' + (name ? '' : ' is-unnamed') + '">' + esc(title) + '</div>';
    if (!name) {
      html += '<p class="infra-popup-note">No name is recorded in OpenStreetMap for this ' + esc(typeLower(typeName)) +
        '. The snapshot leaves the name empty rather than guessing one.</p>';
    }
    var variants = f.name_variants || [];
    if (variants.length) {
      html += '<div class="popup-row is-stack"><span>Also named in OSM</span><strong>' +
        variants.map(function (v) { return esc(v); }).join(' · ') + '</strong></div>';
    }
    html += popupRow('OSM category', esc(f.subtype || typeName));
    if (f.osm_type || f.osm_id) {
      html += popupRow('OSM element', esc((f.osm_type || 'element') + '/' +
        (f.osm_id === null || f.osm_id === undefined ? '—' : f.osm_id)));
    }
    html += popupRow('Geometry', esc(featureGeometryLabel(f)));
    if (f.n_members && f.n_members > 1) html += popupRow('Merged OSM members', fmtNum(f.n_members));
    var tags = f.tags || {};
    var tagKeys = Object.keys(tags);
    if (tagKeys.length) {
      html += '<div class="popup-row is-stack"><span>OSM tags</span><strong>' +
        tagKeys.map(function (k) { return esc(k + '=' + tags[k]); }).join(' · ') + '</strong></div>';
    }
    html += popupRow('Location', fmtLatLon(f.lat, f.lon));
    html += '<p class="infra-popup-foot">From the year’s OSM snapshot — mapped, not field-verified. Counts are physical mapped features.</p></div>';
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
      latlngs.forEach(function (ll) { if (fitPts) fitPts.push(ll); });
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

  function buildInfraOverlay(reg, layersData, layerOn) {
    var out = { groups: [], groupMap: {}, metaMap: {}, fitPts: [], renderer: null };
    if (!reg || !reg.map) return out;
    layerOn = layerOn || {};
    var renderer = infraRenderer(reg.map);
    out.renderer = renderer;
    (layersData || []).forEach(function (layerMeta) {
      var grp = L.featureGroup();
      (layerMeta.features || []).forEach(function (f) {
        addMappedFeature(grp, f, layerMeta, false, out.fitPts, renderer);
      });
      out.groups.push(grp);
      out.groupMap[layerMeta.key] = grp;
      out.metaMap[layerMeta.key] = layerMeta;
      if (layerOn[layerMeta.key] !== false) grp.addTo(reg.map);
    });
    return out;
  }

  function restackVectorLayers(reg, layers) {
    if (!reg || !reg.map) return;
    (layers || []).forEach(function (layer) {
      if (!layer || !reg.map.hasLayer(layer)) return;
      if (layer.bringToFront) {
        layer.bringToFront();
      } else if (layer.eachLayer) {
        // Plain L.layerGroup has no bringToFront(); raise each child in order so
        // tracked layers sit above the shared infrastructure overlay.
        var kids = [];
        layer.eachLayer(function (child) { kids.push(child); });
        kids.forEach(function (child) {
          if (child && reg.map.hasLayer(child) && child.bringToFront) child.bringToFront();
        });
      }
    });
  }

  function renderInfraLegend(opts) {
    opts = opts || {};
    var wrap = opts.wrap || opts.el;
    if (!wrap) return;
    var layersData = opts.layers || [];
    var layerOn = opts.layerOn || {};
    var prefix = opts.prefix || 'infraLayer_';
    var selKey = opts.selectedKey || '';
    var items = layersData.map(function (layerMeta) {
      var key = layerMeta.key;
      var on = layerOn[key] !== false;
      var shape = layerShape(layerMeta.features);
      var color = layerMeta.color || '#146b5e';
      var isSel = selKey && key === selKey;
      var label = layerMeta.short || layerMeta.label || key;
      var title = (layerMeta.label || label) + ' · ' + fmtNum(layerMeta.mapped_count) + ' mapped physical features' +
        (layerMeta.low_coverage ? ' · low OSM coverage' : '');
      var inputId = prefix + key;
      return '<div class="infra-legend-item' + (isSel ? ' is-selected' : '') + '" title="' + esc(title) + '">' +
        '<input type="checkbox" id="' + esc(inputId) + '" data-layer="' + esc(key) + '"' + (on ? ' checked' : '') +
        ' aria-label="Show ' + esc(label) + ' on the map">' +
        '<label for="' + esc(inputId) + '"><span class="infra-swatch ' + shape + '" style="--swatch:' + esc(color) + '"></span>' +
        '<span class="infra-legend-name">' + esc(label) + (layerMeta.low_coverage ? ' <span class="infra-legend-dagger" title="Low OSM coverage">†</span>' : '') + '</span></label>' +
        '<button type="button" class="infra-legend-count" data-layer-toggle="' + esc(key) + '" title="Show/hide ' + esc(label.toLowerCase()) +
        ' layer">' + fmtNum(layerMeta.mapped_count) + '</button></div>';
    }).join('');
    var note = opts.note || 'All 12 mapped infrastructure types are drawn with real point/line/polygon geometry from the selected year’s OSM snapshot. Tick to show/hide a layer; click any mapped feature for its name and OSM details.';
    wrap.innerHTML = '<div class="infra-legend-head"><span class="eyebrow">Map layers &amp; legend</span>' +
      '<span class="muted small">' + esc(note) + '</span></div>' +
      '<div class="infra-legend-grid">' + items + '</div>' +
      (opts.footerHtml ? '<div class="infra-legend-crashes">' + opts.footerHtml + '</div>' : '');
    function setLayer(key, on) {
      layerOn[key] = !!on;
      var box = wrap.querySelector('input[data-layer="' + key + '"]');
      if (box) box.checked = !!on;
      if (opts.onToggle) opts.onToggle(key, !!on);
    }
    Array.prototype.forEach.call(wrap.querySelectorAll('input[data-layer]'), function (box) {
      box.addEventListener('change', function () {
        setLayer(box.getAttribute('data-layer'), box.checked);
      });
    });
    Array.prototype.forEach.call(wrap.querySelectorAll('button[data-layer-toggle]'), function (btn) {
      btn.addEventListener('click', function () {
        var key = btn.getAttribute('data-layer-toggle');
        setLayer(key, layerOn[key] === false);
      });
    });
  }

  /* Compact label of built years from a year catalog or list of years, e.g.
     "2015–2019, 2026" when 2020–2025 are missing, or "2015–2026" when all
     years are built. Accepts catalog rows ({year, available}) or plain years. */
  function builtYearsLabel(years) {
    var nums = [];
    (years || []).forEach(function (c) {
      var obj = c && typeof c === 'object';
      if (obj && c.available === false) return;
      var n = Number(obj ? c.year : c);
      if (isFinite(n) && nums.indexOf(n) < 0) nums.push(n);
    });
    nums.sort(function (a, b) { return a - b; });
    if (!nums.length) return '';
    var parts = [], start = nums[0], prev = nums[0];
    for (var i = 1; i <= nums.length; i += 1) {
      if (i < nums.length && nums[i] === prev + 1) { prev = nums[i]; continue; }
      if (start === prev) parts.push(String(start));
      else if (prev === start + 1) parts.push(start + ', ' + prev);
      else parts.push(start + '–' + prev);
      if (i < nums.length) { start = nums[i]; prev = nums[i]; }
    }
    return parts.join(', ');
  }

  /* Year-qualified hotspot names: "Chandina Bus Stand (2018)".
     All-years site views pass {latest: true} so a site name carries its
     latest ranked year instead of pretending to belong to one year:
     "Hasanpur, Gouripur (latest 2026)". */
  function hotspotLabel(name, year, opts) {
    var n = String(name === null || name === undefined ? '' : name).trim();
    var y = String(year === null || year === undefined ? '' : year).trim();
    if (!n) return '';
    if (!y) return n;
    var plain = '(' + y + ')';
    var latest = '(latest ' + y + ')';
    if (n.slice(-plain.length) === plain || n.slice(-latest.length) === latest) return n;
    return n + ' (' + ((opts && opts.latest) ? 'latest ' : '') + y + ')';
  }

  /* Latest calendar year available for a site-like payload object (years_seen,
     last_year or latest_year), or null when no year is recorded. */
  function latestSeenYear(item) {
    if (!item) return null;
    var best = null;
    (item.years_seen || []).forEach(function (y) {
      var n = Number(y);
      if (isFinite(n) && (best === null || n > best)) best = n;
    });
    if (best === null) {
      [item.last_year, item.latest_year].forEach(function (y) {
        if (y === null || y === undefined || y === '') return;
        var n = Number(y);
        if (isFinite(n) && (best === null || n > best)) best = n;
      });
    }
    return best;
  }

  function hotspotLatestLabel(name, item) {
    return hotspotLabel(name, latestSeenYear(item), { latest: true });
  }

  function mapYearBar(bar, opts) {
    if (!bar) return;
    opts = opts || {};
    var includeAll = !!opts.includeAll;
    var active = opts.active === null || opts.active === undefined || opts.active === ''
      ? (includeAll ? 'all' : '') : String(opts.active);
    var html = '';
    if (includeAll) {
      var allOn = active === 'all';
      html += '<button type="button" class="map-year-chip is-all' + (allOn ? ' is-active' : '') +
        '" data-year="all" aria-pressed="' + allOn + '">' + esc(opts.allLabel || 'All built years') + '</button>';
    }
    (opts.years || []).forEach(function (c) {
      var y = (c && typeof c === 'object') ? c.year : c;
      var available = (c && typeof c === 'object' && 'available' in c) ? !!c.available : true;
      var on = active === String(y);
      html += '<button type="button" class="map-year-chip ' + (available ? 'is-built' : 'is-missing') +
        (on ? ' is-active' : '') + '" data-year="' + esc(y) + '" aria-pressed="' + on +
        '" title="' + esc(available ? 'Built dataset' : 'No built dataset') + '">' + esc(y) + '</button>';
    });
    bar.innerHTML = html;
    bar.onclick = function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('.map-year-chip') : null;
      if (!btn || !bar.contains(btn)) return;
      if (opts.onPick) opts.onPick(btn.getAttribute('data-year'));
    };
  }

  return {
    esc: esc, fmtNum: fmtNum, fmtPct: fmtPct, fmtKm: fmtKm, fmtM: fmtM, fmtDate: fmtDate,
    titleCase: titleCase, qs: qs, api: api, setOptions: setOptions, yearOptions: yearOptions,
    kpis: kpis, notice: notice, yearPill: yearPill, coverageStrip: coverageStrip, legend: legend,
    statusBadge: statusBadge, availBadge: availBadge, pctCell: pctCell,
    tooltipStyle: tooltipStyle, destroyChart: destroyChart, mountChart: mountChart,
    enableSorting: enableSorting, sortableHead: sortableHead,
    getMap: getMap, setMapLayers: setMapLayers, fitBounds: fitBounds,
    fitBoundsOnce: fitBoundsOnce, resetView: resetView, invalidate: invalidate,
    CURRENT_TILE_URL: CURRENT_TILE_URL, ZOOM_VIEW_HINT: ZOOM_VIEW_HINT, normalizeImagery: normalizeImagery,
    imageryBaseName: imageryBaseName, imageryNote: imageryNote, applyMapImagery: applyMapImagery,
    normalizeInfraSnapshot: normalizeInfraSnapshot, infraSnapshotTag: infraSnapshotTag,
    infraSnapshotNote: infraSnapshotNote,
    popupRow: popupRow, openDrawer: openDrawer, closeDrawer: closeDrawer,
    sharesHtml: sharesHtml, infraListHtml: infraListHtml, sourcesHtml: sourcesHtml,
    ensureInfraPane: ensureInfraPane, infraRenderer: infraRenderer,
    featureGeometryParts: featureGeometryParts, typeLower: typeLower, fmtLatLon: fmtLatLon,
    featureDisplayName: featureDisplayName, featureGeometryLabel: featureGeometryLabel,
    featureLabel: featureLabel, featurePopupHtml: featurePopupHtml,
    addMappedFeature: addMappedFeature, layerShape: layerShape,
    buildInfraOverlay: buildInfraOverlay, renderInfraLegend: renderInfraLegend,
    restackVectorLayers: restackVectorLayers, builtYearsLabel: builtYearsLabel, mapYearBar: mapYearBar,
    hotspotLabel: hotspotLabel, latestSeenYear: latestSeenYear, hotspotLatestLabel: hotspotLatestLabel
  };
})();
