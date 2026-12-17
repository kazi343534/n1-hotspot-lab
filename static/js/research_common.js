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
  function getMap(elId) {
    var el = document.getElementById(elId);
    if (!el) return null;
    if (!window.L) {
      el.innerHTML = '<div class="map-fallback">The map needs Leaflet from the internet.<br>The tables still work.</div>';
      return null;
    }
    if (maps[elId]) return maps[elId];
    var map = L.map(el, { preferCanvas: true, scrollWheelZoom: true, zoomControl: true }).setView([23.4, 90.9], 8);
    var sat = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      maxNativeZoom: 17, maxZoom: 19, attribution: 'Imagery &copy; Esri'
    });
    var streets = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', {
      maxNativeZoom: 17, maxZoom: 19, attribution: 'Tiles &copy; Esri'
    });
    var labels = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}', {
      maxNativeZoom: 17, maxZoom: 19
    });
    sat.addTo(map);
    labels.addTo(map);
    var reg = { map: map, base: { sat: sat, streets: streets, labels: labels }, layers: {}, control: null, elId: elId };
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
    map.addLayer(reg.base.labels);
    Object.keys(overlays).forEach(function (k) {
      if (defaultOn === undefined || defaultOn.indexOf(k) >= 0) overlays[k].addTo(map);
    });
    var allOverlays = { 'Place names': reg.base.labels };
    Object.keys(overlays).forEach(function (k) { allOverlays[k] = overlays[k]; });
    reg.control = L.control.layers({ 'Satellite': reg.base.sat, 'Streets': reg.base.streets }, allOverlays, { collapsed: true }).addTo(map);
  }

  function fitBounds(reg, coords, opts) {
    if (!reg || !coords || !coords.length) { if (reg) reg.map.setView([23.4, 90.9], 8); return; }
    try { reg.map.fitBounds(coords, opts || { padding: [34, 34], maxZoom: 13 }); } catch (e) { /* ignore */ }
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

  return {
    esc: esc, fmtNum: fmtNum, fmtPct: fmtPct, fmtKm: fmtKm, fmtM: fmtM, fmtDate: fmtDate,
    titleCase: titleCase, qs: qs, api: api, setOptions: setOptions, yearOptions: yearOptions,
    kpis: kpis, notice: notice, yearPill: yearPill, coverageStrip: coverageStrip, legend: legend,
    statusBadge: statusBadge, availBadge: availBadge, pctCell: pctCell,
    tooltipStyle: tooltipStyle, destroyChart: destroyChart, mountChart: mountChart,
    enableSorting: enableSorting, sortableHead: sortableHead,
    getMap: getMap, setMapLayers: setMapLayers, fitBounds: fitBounds, invalidate: invalidate,
    popupRow: popupRow, openDrawer: openDrawer, closeDrawer: closeDrawer,
    sharesHtml: sharesHtml, infraListHtml: infraListHtml, sourcesHtml: sourcesHtml
  };
})();
