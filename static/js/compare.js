/* N1 Hotspot Lab — year comparison */
(function () {
  'use strict';

  var N = window.N1;
  var R = window.N1Research;
  var opts = null;
  var state = {
    matchKm: 2, recurringOnly: true, data: null,
    imageryDatasetId: null, viewInitialized: false, lastBounds: []
  };
  var chart = null;
  var mapReg = null;
  var map = null;
  var mapLayers = {};
  var mapReady = false;
  var requestSeq = 0;

  function init(options) {
    opts = options;
    var toggles = document.getElementById('yearToggles');
    if (!toggles) return;
    toggles.addEventListener('change', function (ev) {
      if (ev.target && ev.target.type === 'checkbox') fetchData();
    });

    document.getElementById('matchKm').addEventListener('change', function (ev) {
      state.matchKm = Number(ev.target.value);
      fetchData();
    });
    document.getElementById('selectAll').addEventListener('click', function () {
      toggles.querySelectorAll('input[type="checkbox"]').forEach(function (cb) { cb.checked = true; });
      fetchData();
    });
    document.getElementById('recurringOnly').addEventListener('change', function (ev) {
      state.recurringOnly = ev.target.checked;
      if (state.data) renderGroupTable(state.data);
    });
    var fitBtn = document.getElementById('compareFitView');
    if (fitBtn) fitBtn.addEventListener('click', fitView);

    fetchData();
  }

  function selectedIds() {
    return Array.prototype.slice.call(
      document.querySelectorAll('#yearToggles input[type="checkbox"]:checked')
    ).map(function (cb) { return cb.value; });
  }

  async function fetchData() {
    var ids = selectedIds();
    updateExport(ids, state.matchKm);
    updateURL(ids);
    var empty = document.getElementById('compareEmpty');
    if (!ids.length) {
      if (empty) empty.hidden = false;
      state.data = null;
      clearAll();
      updateStats(null);
      return;
    }
    if (empty) empty.hidden = true;

    var seq = ++requestSeq;
    setTableLoading();
    try {
      var data = await N.request('/api/compare?ids=' + encodeURIComponent(ids.join(',')) + '&match_km=' + encodeURIComponent(state.matchKm));
      if (seq !== requestSeq) return;
      if (data.error || !data.datasets.length) {
        throw new Error(data.error || 'No built datasets in the selection.');
      }
      state.data = data;
      renderChart(data);
      renderMap(data);
      renderGroupTable(data);
      renderYearRankings(data);
      updateStats(data);
    } catch (err) {
      if (seq !== requestSeq) return;
      var head = document.getElementById('groupTableHead');
      var body = document.getElementById('groupTableBody');
      if (head) head.innerHTML = '';
      if (body) body.innerHTML = '<tr><td class="table-empty">' + N.escapeHtml(err.message) + '</td></tr>';
      N.toast(err.message, 'error');
    }
  }

  function updateURL(ids) {
    try {
      var url = new URL(window.location.href);
      if (ids.length) url.searchParams.set('ids', ids.join(','));
      else url.searchParams.delete('ids');
      history.replaceState(null, '', url.toString());
    } catch (e) { /* noop */ }
  }

  function updateExport(ids, matchKm) {
    var link = document.getElementById('exportCompare');
    if (!link) return;
    if (ids.length) {
      link.href = '/api/compare/export?ids=' + encodeURIComponent(ids.join(',')) +
        '&match_km=' + encodeURIComponent(matchKm || 2);
      link.classList.remove('is-disabled');
    } else {
      link.href = '#';
      link.classList.add('is-disabled');
    }
  }

  function clearAll() {
    if (chart) { chart.destroy(); chart = null; }
    var head = document.getElementById('groupTableHead');
    var body = document.getElementById('groupTableBody');
    if (head) head.innerHTML = '';
    if (body) body.innerHTML = '<tr><td class="table-empty">Select a year to see matching hotspots.</td></tr>';
    var count = document.getElementById('groupCount');
    if (count) count.textContent = 'No years selected';
    var ranks = document.getElementById('yearRankings');
    if (ranks) ranks.innerHTML = '';
    var legend = document.getElementById('mapLegend');
    if (legend) legend.innerHTML = '';
    var bar = document.getElementById('compareImageryBar');
    if (bar) bar.innerHTML = '';
    var inote = document.getElementById('compareImageryNote');
    if (inote) inote.textContent = 'Select at least one year to load its dated Esri Wayback base imagery.';
    Object.keys(mapLayers).forEach(function (id) {
      if (mapLayers[id] && map) map.removeLayer(mapLayers[id]);
    });
    mapLayers = {};
    state.imageryDatasetId = null;
    state.viewInitialized = false;
    state.lastBounds = [];
  }

  /* ------------------------------------------------------------------ stats */
  function updateStats(data) {
    var cells = document.querySelectorAll('#compareStats .stat-cell');
    if (!cells.length) return;
    if (!data) {
      cells.forEach(function (c, i) {
        var strong = c.querySelector('strong');
        var note = c.querySelector('.stat-note');
        if (strong) strong.textContent = '—';
        if (note && i === 4) note.textContent = 'same place, multiple years';
      });
      return;
    }
    var crashes = data.datasets.reduce(function (sum, d) { return sum + (d.metrics.crashes || 0); }, 0);
    var deaths = data.datasets.reduce(function (sum, d) { return sum + (d.metrics.deaths || 0); }, 0);
    var topRepeat = data.groups.filter(function (g) { return g.years_seen >= 2; })
      .sort(function (a, b) { return b.total_severity - a.total_severity; })[0];

    var repeatNote = 'no repeating hotspot';
    if (topRepeat) {
      var labels = data.datasets.filter(function (ds) {
        return !!topRepeat.members[ds.id];
      }).map(function (ds) { return String(ds.label); });
      repeatNote = R.hotspotLabel(topRepeat.name, compactYearLabels(labels));
    }

    setCell(cells[0], data.datasets.length, 'ready builds');
    setCell(cells[1], data.recurring, 'seen in 2+ years');
    setCell(cells[2], crashes, 'after dedupe, summed');
    setCell(cells[3], deaths, 'summed across the selection');
    setCell(cells[4], topRepeat ? topRepeat.total_severity : '—', repeatNote);
  }

  /* Calendar years seen by a recurring group, compressed as "2018–2020"
     when every label starts with a year; unusual labels are listed as-is. */
  function compactYearLabels(labels) {
    if (!labels || !labels.length) return '';
    var nums = [];
    var allNumeric = true;
    labels.forEach(function (label) {
      var m = String(label).match(/^(\d{4})(?:\D|$)/);
      if (!m) { allNumeric = false; return; }
      var n = Number(m[1]);
      if (nums.indexOf(n) < 0) nums.push(n);
    });
    return allNumeric ? R.builtYearsLabel(nums) : labels.join(', ');
  }

  function setCell(cell, value, note) {
    var strong = cell.querySelector('strong');
    var noteEl = cell.querySelector('.stat-note');
    if (strong) strong.textContent = typeof value === 'number' ? N.num(value) : value;
    if (noteEl) noteEl.textContent = note;
  }

  /* ------------------------------------------------------------------ chart */
  function renderChart(data) {
    var canvas = document.getElementById('compareChart');
    if (!canvas) return;
    if (chart) { chart.destroy(); chart = null; }
    if (!data.datasets.length) return;
    if (!N.chartAvailable(canvas)) return;

    var ch = data.chart;
    var options = N.baseChartOptions(true);
    options.plugins.tooltip.callbacks = {
      label: function (item) { return item.dataset.label + ': ' + N.num(item.raw); }
    };
    options.scales.x.ticks.maxRotation = data.datasets.length > 8 ? 35 : 0;
    chart = new Chart(canvas.getContext('2d'), {
      type: 'bar',
      data: {
        labels: ch.labels,
        datasets: [
          {
            label: 'Crashes', data: ch.crashes, backgroundColor: N.colors.accent,
            borderRadius: 5, borderSkipped: false, barPercentage: .56, order: 2, yAxisID: 'y'
          },
          {
            label: 'Deaths', data: ch.deaths, type: 'line', borderColor: N.colors.teal,
            backgroundColor: N.colors.teal, borderWidth: 2.2, pointRadius: 3.5,
            pointBackgroundColor: '#fff', pointBorderWidth: 2, tension: .3, order: 0, yAxisID: 'y1'
          },
          {
            label: 'Injuries', data: ch.injuries, type: 'line', borderColor: N.colors.gold,
            backgroundColor: N.colors.gold, borderWidth: 1.8, borderDash: [4, 4],
            pointRadius: 2.5, pointBackgroundColor: '#fff', pointBorderWidth: 1.5,
            tension: .3, order: 1, yAxisID: 'y1'
          }
        ]
      },
      options: options
    });
  }

  /* ------------------------------------------------------------------ map */
  function initMap() {
    if (mapReady) return true;
    var el = document.getElementById('compareMap');
    if (!el) return false;
    if (!R || !window.L) {
      el.innerHTML = '<div class="map-fallback">The map needs Leaflet from the internet.<br>The tables still work.</div>';
      return false;
    }
    mapReg = R.getMap('compareMap');
    if (!mapReg) return false;
    map = mapReg.map;
    L.control.scale({ imperial: false }).addTo(map);
    R.setMapLayers(mapReg, {}, []);
    mapReady = true;
    setTimeout(function () { map.invalidateSize(); }, 150);
    return true;
  }

  function datasetById(id) {
    if (!state.data || !state.data.datasets) return null;
    for (var i = 0; i < state.data.datasets.length; i += 1) {
      if (state.data.datasets[i].id === id) return state.data.datasets[i];
    }
    return null;
  }

  function latestDatasetId(datasets) {
    if (!datasets || !datasets.length) return null;
    var best = datasets[0];
    datasets.forEach(function (ds) {
      var ye = (ds.year_end === null || ds.year_end === undefined) ? -Infinity : Number(ds.year_end);
      var be = (best.year_end === null || best.year_end === undefined) ? -Infinity : Number(best.year_end);
      if (ye > be) best = ds;
    });
    return best.id;
  }

  /* Base imagery chips: one per selected dataset, driven by the dated Esri
     Wayback release recorded in that dataset's build.json. Switching only
     swaps the base tile layer — hotspot overlays and the user's view stay. */
  function renderImageryBar(datasets) {
    var bar = document.getElementById('compareImageryBar');
    if (!bar) return;
    bar.innerHTML = datasets.map(function (ds) {
      var im = R.normalizeImagery(ds.imagery);
      var label = im.year !== null ? String(im.year) : ds.label;
      var on = ds.id === state.imageryDatasetId;
      var title = im.label + (im.release ? ' · release ' + im.release : '') +
        (im.date ? ' (' + im.date + ')' : '') +
        ' — switch the base map; hotspots, overlays and zoom stay fixed';
      return '<button type="button" class="map-year-chip compare-imagery-chip ' +
        (im.kind === 'historical' ? 'is-built' : 'is-missing') + (on ? ' is-active' : '') +
        '" data-dataset-id="' + N.escapeHtml(ds.id) +
        '" data-imagery-year="' + N.escapeHtml(im.year === null ? '' : String(im.year)) +
        '" data-imagery-release="' + N.escapeHtml(im.release || '') +
        '" aria-pressed="' + (on ? 'true' : 'false') +
        '" title="' + N.escapeHtml(title) + '">' + N.escapeHtml(label) + '</button>';
    }).join('');
    bar.onclick = function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-dataset-id]') : null;
      if (!btn || !bar.contains(btn)) return;
      selectImagery(btn.getAttribute('data-dataset-id'));
    };
  }

  function updateImageryChips() {
    var bar = document.getElementById('compareImageryBar');
    if (!bar) return;
    bar.querySelectorAll('[data-dataset-id]').forEach(function (btn) {
      var on = btn.getAttribute('data-dataset-id') === state.imageryDatasetId;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function selectImagery(datasetId) {
    var ds = datasetById(datasetId);
    if (!ds || !mapReg) return;
    state.imageryDatasetId = ds.id;
    var im = R.applyMapImagery(mapReg, ds.imagery);
    updateImageryChips();
    renderImageryNote(ds, im);
    renderLegendImagery(ds, im);
  }

  function renderImageryNote(ds, im) {
    var note = document.getElementById('compareImageryNote');
    if (!note || !ds) return;
    var n = R.normalizeImagery(im || ds.imagery);
    var text = 'Base map now showing: ' + n.label;
    if (n.kind === 'historical') {
      text += ' — dated Esri Wayback release ' + (n.release || '—') +
        (n.date ? ' (' + n.date + ')' : '') + ' recorded for ' + ds.label +
        '. Hotspot circles, numbers and year overlays stay fixed. ';
    } else {
      text += ' — this build recorded no dated historical release, so current Esri imagery is shown. ' +
        'Hotspot circles, numbers and year overlays stay fixed. ';
    }
    note.textContent = text + R.ZOOM_VIEW_HINT;
  }

  function renderLegendImagery(ds, im) {
    var foot = document.getElementById('compareLegendImagery');
    if (!foot || !ds) return;
    var n = R.normalizeImagery(im || ds.imagery);
    var text = 'Base imagery: ' + n.label;
    if (n.kind === 'historical') {
      text += ' · dated Esri Wayback release ' + (n.release || '—') + (n.date ? ' (' + n.date + ')' : '');
    } else {
      text += ' · current Esri imagery';
    }
    foot.textContent = text;
  }

  function fitView() {
    if (!map) return;
    if (state.lastBounds && state.lastBounds.length) {
      map.fitBounds(state.lastBounds, { padding: [36, 36], maxZoom: 13 });
    } else {
      map.setView([23.4, 90.9], 8);
    }
    state.viewInitialized = true;
    setTimeout(function () { map.invalidateSize(); }, 80);
  }

  function renderMap(data) {
    if (!initMap()) return;
    Object.keys(mapLayers).forEach(function (id) {
      if (mapLayers[id] && map && map.hasLayer(mapLayers[id])) map.removeLayer(mapLayers[id]);
    });
    mapLayers = {};
    var bounds = [];

    data.datasets.forEach(function (ds) {
      var group = L.layerGroup();
      (ds.hotspots || []).forEach(function (h) {
        var color = ds.color;
        L.circle([h.lat, h.lon], {
          radius: h.radius_m, color: color, weight: 2.2,
          fillColor: color, fillOpacity: .16
        }).bindPopup(popupHtml(ds, h)).addTo(group);
        var html = '<div class="cmp-marker' + (h.rank > 9 ? ' is-small' : '') + '" style="background:' + color + '">' + h.rank + '</div>';
        L.marker([h.lat, h.lon], {
          icon: L.divIcon({ className: '', html: html, iconSize: [24, 24], iconAnchor: [12, 12] }),
          title: R.hotspotLabel(h.main_place, ds.label) + ' · #' + h.rank
        }).bindPopup(popupHtml(ds, h)).addTo(group);
        bounds.push([h.lat, h.lon]);
      });
      group.addTo(map);
      mapLayers[ds.id] = group;
    });
    state.lastBounds = bounds;

    // Default base imagery is the latest selected dataset's dated release.
    // Keep an explicit chip choice only while that dataset is still selected.
    if (!datasetById(state.imageryDatasetId)) {
      state.imageryDatasetId = latestDatasetId(data.datasets);
    }
    renderMapLegend(data);
    renderImageryBar(data.datasets);
    var activeDs = datasetById(state.imageryDatasetId) || data.datasets[data.datasets.length - 1];
    if (activeDs) selectImagery(activeDs.id);

    // Fit once on first render; later fetches (match radius, extra years) keep
    // the user's current centre and zoom. "Fit view" refits on demand.
    if (!state.viewInitialized) {
      R.fitBounds(mapReg, bounds, { padding: [36, 36], maxZoom: 13 });
      state.viewInitialized = true;
    }
    setTimeout(function () { map.invalidateSize(); }, 100);
  }

  function popupHtml(ds, h) {
    var night = (h.night_share === null || h.night_share === undefined) ? 'unknown' : Math.round(h.night_share * 100) + '%';
    return '<div style="min-width:190px">' +
      '<strong style="font-size:12px">' + N.escapeHtml(R.hotspotLabel(h.main_place, ds.label)) + '</strong><br>' +
      '<span style="color:#6f7a74">' + N.escapeHtml(ds.label) + ' · hotspot #' + h.rank + '</span><br>' +
      N.num(h.crashes) + ' crashes · ' + N.num(h.deaths) + ' deaths · ' + N.num(h.injuries) + ' injured<br>' +
      'Severity ' + N.num(h.severity) + ' · night ' + night + '<br>' +
      '<a href="https://www.google.com/maps?q=' + h.lat + ',' + h.lon + '" target="_blank" rel="noopener" style="color:#b43e1b">Open in Google Maps ↗</a>' +
      '</div>';
  }

  function renderMapLegend(data) {
    var legend = document.getElementById('mapLegend');
    if (!legend) return;
    legend.innerHTML = '<div class="map-legend-title">Years on this map</div>' + data.datasets.map(function (ds) {
      return '<label><input type="checkbox" checked value="' + N.escapeHtml(ds.id) + '"><span class="swatch" style="background:' + ds.color + '"></span>' + N.escapeHtml(ds.label) + '</label>';
    }).join('') + '<div class="map-legend-foot" id="compareLegendImagery"></div>';
    legend.querySelectorAll('input[type="checkbox"]').forEach(function (cb) {
      cb.addEventListener('change', function () {
        var layer = mapLayers[cb.value];
        if (!layer) return;
        if (cb.checked) layer.addTo(map);
        else map.removeLayer(layer);
      });
    });
  }

  /* ------------------------------------------------------------------ groups */
  function setTableLoading() {
    var head = document.getElementById('groupTableHead');
    var body = document.getElementById('groupTableBody');
    if (head) head.innerHTML = '<tr><th>Stretch</th><th>Seen</th><th>Crashes</th><th>Deaths</th></tr>';
    if (body) body.innerHTML = '<tr><td class="table-empty"><span class="spinner"></span> Matching hotspots across years…</td></tr>';
    var count = document.getElementById('groupCount');
    if (count) count.textContent = 'Matching…';
  }

  function renderGroupTable(data) {
    var head = document.getElementById('groupTableHead');
    var body = document.getElementById('groupTableBody');
    var count = document.getElementById('groupCount');
    if (!head || !body) return;

    head.innerHTML = '<tr><th>Stretch</th><th>Seen</th><th class="num">Crashes</th><th class="num">Deaths</th>' +
      data.datasets.map(function (ds) {
        return '<th><span style="display:inline-flex;align-items:center;gap:5px"><i style="width:7px;height:7px;border-radius:2px;background:' + ds.color + ';display:inline-block"></i>' + N.escapeHtml(ds.label) + '</span></th>';
      }).join('') + '</tr>';

    var groups = data.groups;
    if (state.recurringOnly) groups = groups.filter(function (g) { return g.years_seen >= 2; });

    if (!groups.length) {
      body.innerHTML = '<tr><td class="table-empty" colspan="' + (4 + data.datasets.length) + '">' +
        (state.recurringOnly
          ? 'No hotspot is shared by two or more of the selected years at this match radius. Uncheck “Only stretches seen in 2+ years” to see every matched row.'
          : 'No hotspots in the selected years.') +
        '</td></tr>';
      count.textContent = '0 stretches shown';
      return;
    }

    body.innerHTML = groups.map(function (g) {
      var dots = data.datasets.map(function (ds) {
        return '<i style="background:' + ds.color + ';opacity:' + (g.members[ds.id] ? 1 : .15) + '"></i>';
      }).join('');
      var cells = data.datasets.map(function (ds) {
        var m = g.members[ds.id];
        if (!m) return '<td class="muted">—</td>';
        var cellName = R.hotspotLabel(m.main_place || g.name, ds.label);
        return '<td><div class="year-cell">' +
          '<span class="yc-name" title="' + N.escapeHtml(cellName) + '">' + N.escapeHtml(cellName) + '</span>' +
          '<span class="yc-top"><span class="yc-rank">#' + m.rank + '</span><span>' + N.num(m.crashes) + ' cr</span></span>' +
          '<span class="yc-meta">' + N.num(m.deaths) + ' dead · sev ' + N.num(m.severity) + '</span>' +
          '</div></td>';
      }).join('');
      return '<tr>' +
        '<td><div class="compare-loc"><strong>' + N.escapeHtml(g.name) + '</strong><span>' + N.escapeHtml(g.district) + '</span></div></td>' +
        '<td><span class="year-seen">' + dots + '</span> <span class="muted" style="font-size:10px;margin-left:4px">' + g.years_seen + ' / ' + data.datasets.length + '</span></td>' +
        '<td class="num">' + N.num(g.total_crashes) + '</td>' +
        '<td class="num">' + N.num(g.total_deaths) + '</td>' +
        cells +
        '</tr>';
    }).join('');

    count.textContent = N.num(groups.length) + ' stretches shown · ' + N.num(data.recurring) + ' recurring across the full selection';
  }

  function renderYearRankings(data) {
    var wrap = document.getElementById('yearRankings');
    if (!wrap) return;
    wrap.innerHTML = data.datasets.map(function (ds) {
      var rows = (ds.hotspots || []).slice().sort(function (a, b) { return a.rank - b.rank; }).slice(0, 5);
      return '<article class="year-rank-card" style="--swatch:' + ds.color + '">' +
        '<h3><a href="/year/' + N.escapeHtml(ds.id) + '">' + N.escapeHtml(ds.label) + ' →</a>' +
        '<span>' + N.num(ds.metrics.crashes) + ' crashes</span></h3>' +
        (rows.length
          ? '<ol class="year-rank-list">' + rows.map(function (h) {
              var label = R.hotspotLabel(h.main_place, ds.label);
              return '<li><span class="n">#' + h.rank + '</span><span class="p" title="' + N.escapeHtml(label) + '">' + N.escapeHtml(label) + '</span><span class="s">' + N.num(h.deaths) + ' dead</span></li>';
            }).join('') + '</ol>'
          : '<p class="muted" style="font-size:11px;margin-top:10px">No ranked hotspots.</p>') +
        '</article>';
    }).join('');
  }

  window.N1Compare = { init: init };
})();
