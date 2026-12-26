/* N1 Hotspot Lab — Research module 3: year-by-year hotspot change & ranking */
(function () {
  'use strict';

  var R = window.N1Research;
  var state = {
    data: null, seq: 0, ready: false, layerOn: {}, infraGroups: [], infraGroupMap: {}, mapOrderLayers: [],
    viewSig: null, pendingRefit: true
  };
  var YEARS = [];
  for (var y0 = 2015; y0 <= 2026; y0 += 1) YEARS.push(y0);

  var AXIS = {
    grid: { color: 'rgba(225,218,203,.7)' },
    ticks: { color: '#6f7a74', font: { family: 'Inter', size: 10 } },
    border: { color: '#d2c8b4' }
  };

  function el(id) { return document.getElementById(id); }
  function show(node, on) { if (node) node.hidden = !on; }
  function find(list, fn) { for (var i = 0; i < (list || []).length; i += 1) if (fn(list[i])) return list[i]; return null; }
  function siteById(id) { return state.data ? find(state.data.sites, function (s) { return s.id === id; }) : null; }
  function siteLabel(s) { return R.hotspotLatestLabel(s && s.name, s); }
  function statusInfo(p, key) {
    return find((p.options || {}).statuses, function (s) { return s.key === key; }) ||
      { key: key, label: (find((p.options || {}).statuses, function () { return false; }) || {}).label || R.titleCase(key), color: '#7c8580', definition: '' };
  }

  function params() {
    return {
      year: el('tYear') ? el('tYear').value : '',
      status: el('tStatus') ? el('tStatus').value : 'all',
      district: el('tDistrict') ? el('tDistrict').value : 'all',
      section: el('tSection') ? el('tSection').value : 'all',
      only: el('tOnly') ? el('tOnly').value : 'all'
    };
  }

  function initFilters(p) {
    if (state.ready) return;
    state.ready = true;
    var o = p.options || {};
    var f = p.filters || {};
    var yearOpts = (o.years || []).map(function (c) {
      return { value: String(c.year), label: c.year + (c.available ? ' · ' + c.hotspots + ' hotspots, ' + c.crashes + ' crashes' : ' · no data') };
    });
    R.setOptions(el('tYear'), yearOpts, f.year !== undefined && f.year !== null ? String(f.year) : '');
    R.setOptions(el('tStatus'), [{ value: 'all', label: 'All statuses' }].concat(
      (o.statuses || []).map(function (s) { return { value: s.key, label: s.label }; })), f.status || 'all');
    R.setOptions(el('tDistrict'), [{ value: 'all', label: 'All districts' }].concat(
      (o.districts || []).map(function (d) { return { value: d.value, label: d.label + ' · ' + d.count + ' site' + (d.count === 1 ? '' : 's') }; })), f.district || 'all');
    R.setOptions(el('tSection'), [{ value: 'all', label: 'All highway sections' }].concat(
      (o.sections || []).map(function (s) { return { value: s.key, label: s.label }; })), f.section || 'all');
    R.setOptions(el('tOnly'), (o.only || []).map(function (o2) { return { value: o2.value, label: o2.label }; }), f.only || 'all');
    state.defaults = {
      year: f.year !== undefined && f.year !== null ? String(f.year) : '',
      status: f.status || 'all', district: f.district || 'all', section: f.section || 'all', only: f.only || 'all'
    };
  }

  /* ---------------------------------------------------------- KPIs */
  function renderKpis(p) {
    var h = p.headline || {};
    var fs = h.status_counts_filtered || {};
    var focus = p.focus_year || {};
    var tracked = focus.tracked_in_view || {};
    var fy = h.focus_year;
    R.kpis(el('trendsKpis'), [
      { label: 'Tracked sites in view', value: R.fmtNum(h.sites_in_view), note: 'of ' + R.fmtNum(h.sites_total) + ' tracked sites (1 km match)' },
      { label: 'Hotspots in ' + (fy === null || fy === undefined ? 'focus year' : fy), value: R.fmtNum(h.hotspots_in_focus_year),
        note: h.focus_year_available
          ? (h.prev_year ? R.fmtNum((h.new_site_ids || []).length) + ' new · ' + R.fmtNum((h.dropped_site_ids || []).length) + ' dropped vs ' + h.prev_year : 'No earlier built year to compare')
          : 'No built dataset for this year' },
      { label: 'Crashes in tracked area', value: h.focus_year_available ? R.fmtNum(tracked.crashes) : '—',
        note: h.focus_year_available ? R.fmtNum(tracked.deaths) + ' deaths · ' + R.fmtNum(tracked.injuries) + ' injuries' : 'Focus year has no data' },
      { label: 'Share of geocoded N1 crashes', value: h.focus_year_available ? R.fmtPct(h.area_share_of_n1_focus_pct) : '—',
        note: h.focus_year_available
          ? R.fmtNum(tracked.crashes) + ' of ' + R.fmtNum(focus.n1_spatial_crashes) + ' trusted geocoded crashes within ' + R.fmtNum(h.area_radius_km, 1) + ' km' +
            (Number(focus.n1_untrusted || 0) > 0 ? ' · ' + R.fmtNum(focus.n1_untrusted) + ' untrusted excluded' : '')
          : 'Focus year has no data', tone: 'accent' },
      { label: 'Emerging / declining', value: R.fmtNum(fs.emerging) + ' / ' + R.fmtNum(fs.declining),
        note: 'Emerging: in latest top list only · status at ' + R.esc(h.latest_year) },
      { label: 'Hotspot now vs gone from top list', value: R.fmtNum(fs.persistent) + ' / ' + R.fmtNum(fs.disappeared),
        note: R.fmtNum(fs.persistent) + ' persistent · ' + R.fmtNum(fs.disappeared) + ' disappeared from top list' }
    ]);
  }

  /* --------------------------------------------------------- alerts */
  function renderAlerts(p) {
    var h = p.headline || {};
    var html = '';
    var fy = h.focus_year;
    if (h.focus_year !== null && h.focus_year !== undefined && !h.focus_year_available) {
      html += R.notice('warn', '<strong>No built crash dataset covers ' + R.esc(fy) + '.</strong> The yearly ranking for ' +
        R.esc(fy) + ' is empty. Site status still refers to the latest available year (' + R.esc(h.latest_year) + ').');
    }
    if (h.sites_total && !h.sites_in_view) {
      html += R.notice('info', 'No tracked sites match the current filters' + (p.filters.only === 'hotspots' ? ' (try “All tracked sites”)' : '') + '.');
    }
    if (h.prev_year) {
      var newIds = h.new_site_ids || [], dropIds = h.dropped_site_ids || [];
      var bits = [];
      if (newIds.length) bits.push('<strong>New in ' + escNum(fy) + ' vs ' + escNum(h.prev_year) + ':</strong> ' + newIds.map(escHtml).join(', '));
      if (dropIds.length) bits.push('<strong>Dropped from the top list vs ' + escNum(h.prev_year) + ':</strong> ' + dropIds.map(escHtml).join(', '));
      if (bits.length) html += R.notice('info', bits.join(' &nbsp;·&nbsp; ') + '. Dropping out of the exported top list is not proof of safety — see the area crash counts.');
    }
    el('trendsAlerts').innerHTML = html;
    var note = el('trendsFilterNote');
    if (note) {
      note.textContent = 'Year selects the focus year for the ranking and the share-of-N1 figures. Status is always judged at the latest available year (' +
        (h.latest_year || '—') + '). Trend charts ignore the focus-year filter.';
    }
  }

  function escHtml(s) { return R.esc(s); }
  function escNum(n) { return R.esc(n === null || n === undefined ? '—' : n); }

  /* -------------------------------------------------- focus ranking */
  function renderFocus(p) {
    var f = p.focus_year || {};
    var h = p.headline || {};
    var fy = h.focus_year;
    el('focusTitle').textContent = f.available ? 'Hotspots in ' + fy + ' — exported ranking' : 'No built data for ' + (fy === null || fy === undefined ? 'this year' : fy);
    var aside = '';
    if (f.available) {
      var tr = f.tracked_in_view || {};
      var untrusted = Number(f.n1_untrusted || 0);
      aside = R.fmtNum(f.count) + ' exported hotspots · ' + R.fmtNum(f.n1_crashes) + ' N1 crashes' +
        ' (' + R.fmtNum(f.n1_spatial_crashes) + ' trusted geocoded' +
        (untrusted > 0 ? '; ' + R.fmtNum(untrusted) + ' untrusted excluded' : '') + ')' +
        ' · tracked area in view ' + R.fmtNum(tr.crashes) + ' crashes (' +
        R.fmtPct(h.area_share_of_n1_focus_pct) + ' of geocoded)';
    } else {
      aside = 'Choose a year with built data to see its exported hotspot ranking.';
    }
    el('focusAside').textContent = aside;
    var wrap = el('focusRankingWrap');
    if (!f.available) {
      wrap.innerHTML = '<div class="empty-panel compact"><h3>No ranking exists for ' + R.esc(fy) + '</h3>' +
        '<p>Only years with an uploaded and built crash dataset have exported hotspots. Nothing is interpolated for missing years.</p></div>';
      return;
    }
    var rows = f.hotspots || [];
    if (!rows.length) {
      wrap.innerHTML = '<div class="empty-panel compact"><h3>No hotspots exported for ' + R.esc(fy) + '</h3><p>The build for this year produced no hotspot rows.</p></div>';
      return;
    }
    var body = rows.map(function (r) {
      var s = r.site_id ? siteById(r.site_id) : null;
      var baseName = r.main_place || r.name || (s && s.name) || '—';
      var name = R.hotspotLabel(baseName, fy);
      var nameHtml = s ? '<button type="button" class="link-btn site-open-btn" data-site="' + R.esc(s.id) + '">' + R.esc(name) + '</button>' : R.esc(name);
      return '<tr>' +
        '<td><span class="rank-badge">' + R.esc(r.rank) + '</span></td>' +
        '<td>' + nameHtml + '<div class="cell-sub">' + R.esc((r.district || '') + (r.name && r.name !== baseName ? ' · ' + r.name : '')) + '</div></td>' +
        '<td class="num" data-sort-value="' + r.crashes + '"><strong>' + R.fmtNum(r.crashes) + '</strong></td>' +
        '<td class="num">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(r.injuries) + '</td>' +
        '<td class="num">' + R.fmtNum(r.severity, 1) + '</td>' +
        '<td class="num">' + (r.radius_m !== null && r.radius_m !== undefined ? R.fmtM(r.radius_m) : '—') + '</td>' +
        '<td class="num">' + (r.area_crashes === null || r.area_crashes === undefined ? '—' : R.fmtNum(r.area_crashes)) + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<div class="table-card"><div class="table-scroll"><table class="data-table research-table"><thead><tr>' +
      '<th scope="col">Rank</th><th scope="col">Hotspot site</th><th scope="col" class="num">Hotspot crashes</th>' +
      '<th scope="col" class="num">Deaths</th><th scope="col" class="num">Injuries</th><th scope="col" class="num">Severity score</th>' +
      '<th scope="col" class="num">Radius</th><th scope="col" class="num">Area crashes (1 km)</th></tr></thead><tbody>' + body + '</tbody></table></div></div>';
  }

  /* ------------------------------------------------------------- map */
  function teardownTrendInfra(reg) {
    if (!reg) return;
    (state.infraGroups || []).forEach(function (g) {
      if (reg.map.hasLayer(g)) reg.map.removeLayer(g);
    });
    state.infraGroups = [];
    state.infraGroupMap = {};
  }

  function restackTrendMap(reg) {
    if (!reg || !reg.map) return;
    R.restackVectorLayers(reg, (state.infraGroups || []).concat(state.mapOrderLayers || []));
  }

  function renderMap(p) {
    var reg = R.getMap('trendsMap');
    var m = p.map || {};
    var imagery = m.imagery || m.default_imagery || null;
    var im = R.normalizeImagery(imagery);
    var infraSnap = R.normalizeInfraSnapshot(m.infra_snapshot);
    var focusYear = (p.headline || {}).focus_year;
    var snapText = infraSnap.kind === 'year_specific'
      ? 'OSM infrastructure: ' + infraSnap.snapshot_label + ' (year-specific)'
      : infraSnap.kind === 'fallback'
        ? 'OSM infrastructure: current ' + (infraSnap.snapshot_year === null ? 2026 : infraSnap.snapshot_year) +
          ' snapshot (explicit fallback' + (focusYear !== null && focusYear !== undefined ? ' for ' + focusYear : '') + ')'
        : 'OSM infrastructure: ' + infraSnap.snapshot_label + ' (current)';
    if (reg) {
      R.ensureInfraPane(reg.map);
      teardownTrendInfra(reg);
      var layersData = m.infra_layers || [];
      var overlay = R.buildInfraOverlay(reg, layersData, state.layerOn);
      state.infraGroups = overlay.groups;
      state.infraGroupMap = overlay.groupMap;
      var renderer = overlay.renderer;

      var sites = p.sites || [];
      var latest = (p.headline || {}).latest_year;
      var markers = L.layerGroup();
      var circles = L.layerGroup();
      sites.forEach(function (s) {
        var radius = 6 + Math.min(7, Math.sqrt(Number(s.peak_hotspot_crashes || 1)) * 1.6);
        var mk = L.circleMarker([s.lat, s.lon], {
          renderer: renderer, radius: radius, color: '#ffffff', weight: 2,
          fillColor: s.status_color || '#7c8580', fillOpacity: .95
        });
        mk.bindTooltip(R.esc(s.id + ' · ' + siteLabel(s) + ' — ' + (s.status_label || s.status || '')), { direction: 'top' });
        mk.on('click', function () { openSite(s.id); });
        markers.addLayer(mk);
        var members = s.members || {};
        var mem = members[String(s.landcover_year)] || members[String(latest)] || members[String(s.last_year)];
        if (mem && mem.radius_m) {
          var circle = L.circle([s.lat, s.lon], {
            renderer: renderer, radius: Number(mem.radius_m), color: s.status_color || '#7c8580',
            weight: 1.5, fillColor: s.status_color || '#7c8580', fillOpacity: .07, interactive: false
          });
          circles.addLayer(circle);
        }
      });
      var layers = { 'Tracked sites': markers, 'Hotspot radius circles': circles };
      R.applyMapImagery(reg, imagery, m.infra_snapshot);
      R.setMapLayers(reg, layers, ['Tracked sites', 'Hotspot radius circles']);
      state.mapOrderLayers = [circles, markers];
      restackTrendMap(reg);

      var legendWrap = el('trendsMapLegend');
      if (legendWrap) {
        R.renderInfraLegend({
          wrap: legendWrap,
          layers: layersData,
          layerOn: state.layerOn,
          prefix: 'trendsInfraLayer_',
          note: 'All 12 mapped OSM infrastructure types are drawn with real point/line/polygon geometry for the selected focus year. Tick to show/hide a type; click any mapped feature for its name and OSM details. Snapshot: ' + infraSnap.snapshot_label + '.',
          footerHtml: '<span class="legend-item"><i style="background:#7c8580;border-radius:50%"></i>Tracked site (colour = status)</span>' +
            '<span class="legend-item"><i style="background:transparent;border:1.5px solid #7c8580;border-radius:50%"></i>Latest hotspot radius circle</span>' +
            '<span class="legend-item muted">Base imagery: ' + R.esc(im.label) + '</span>' +
            '<span class="legend-item muted">' + R.esc(snapText) + '</span>',
          onToggle: function (key, on) {
            var grp = state.infraGroupMap[key];
            if (!grp) return;
            if (on) { reg.map.addLayer(grp); }
            else if (reg.map.hasLayer(grp)) reg.map.removeLayer(grp);
            restackTrendMap(reg);
          }
        });
      }

      // Only fit on first render or when a non-year filter changes. Changing
      // the focus year keeps the user's current zoom and centre.
      if (state.pendingRefit) {
        var coords = sites.map(function (s) { return [s.lat, s.lon]; });
        if (coords.length) R.fitBounds(reg, coords, { padding: [30, 30], maxZoom: 12 });
        else if (overlay.fitPts.length) R.fitBounds(reg, overlay.fitPts, { padding: [26, 26], maxZoom: 12 });
        else reg.map.setView([23.4, 90.9], 8);
        state.pendingRefit = false;
      }
    }

    var imageryNoteEl = el('trendsMapImageryNote');
    if (imageryNoteEl) {
      var h = p.headline || {};
      var fy = h.focus_year;
      var focusAvailable = !!h.focus_year_available;
      var text = '';
      if (fy !== null && fy !== undefined && !focusAvailable) {
        text = 'Focus year ' + fy + ' has no built dataset. ' + R.imageryNote(imagery, m.infra_snapshot);
      } else if (fy !== null && fy !== undefined) {
        text = 'Focus year ' + fy + ' · ' + R.imageryNote(imagery, m.infra_snapshot) +
          ' Tracked sites and radius circles keep their latest-available-year status.';
      } else {
        text = R.imageryNote(imagery, m.infra_snapshot);
      }
      imageryNoteEl.textContent = text + ' ' + R.ZOOM_VIEW_HINT;
    }

    // side list — order by status, then latest area crashes, then id
    var order = { persistent: 0, emerging: 1, declining: 2, disappeared: 3, no_data: 4 };
    var list = (p.sites || []).slice().sort(function (a, b) {
      var oa = order[a.status] === undefined ? 9 : order[a.status];
      var ob = order[b.status] === undefined ? 9 : order[b.status];
      if (oa !== ob) return oa - ob;
      var ca = Number(a.area_latest_crashes || 0), cb = Number(b.area_latest_crashes || 0);
      if (ca !== cb) return cb - ca;
      return String(a.id).localeCompare(String(b.id));
    });
    if (el('statusListTitle')) el('statusListTitle').textContent = list.length + ' tracked site' + (list.length === 1 ? '' : 's');
    el('statusList').innerHTML = list.length ? list.map(function (s) {
      return '<li><button type="button" class="site-item" data-site="' + R.esc(s.id) + '">' +
        '<span class="site-dot" style="background:' + R.esc(s.status_color || '#7c8580') + '"></span>' +
        '<span class="site-copy"><strong>' + R.esc(s.id + ' · ' + siteLabel(s)) + '</strong>' +
        '<span>' + R.esc((s.district || '') + ' · ' + R.titleCase(s.section) + ' · ' + R.titleCase(s.setting) + ' proxy') + '</span>' +
        '<em>' + R.esc(s.status_label || s.status) + ' · ' + R.fmtNum(s.area_latest_crashes) + ' crashes within 1 km in ' + R.esc((p.headline || {}).latest_year || '—') + '</em></span>' +
        '<span class="pair-arrow" aria-hidden="true">→</span></button></li>';
    }).join('') : '<li class="muted small">No tracked sites in this view.</li>';
  }

  /* ---------------------------------------------------------- charts */
  function renderCharts(p) {
    var tt = p.tracked_trend || {};
    var n1 = p.n1_by_year || [];
    var labels = tt.labels || [];
    var byYear = tt.by_year || [];

    R.mountChart('chartTrackedVsN1', function () {
      return {
        type: 'bar',
        data: {
          labels: labels,
          datasets: [
            { label: 'All N1 crashes', data: n1.map(function (r) { return r.crashes; }), backgroundColor: '#cfc6b5', borderRadius: 3, barPercentage: .7, categoryPercentage: .76, order: 2 },
            { label: 'Crashes in tracked area (1 km)', data: byYear.map(function (r) { return r.crashes; }), type: 'line',
              borderColor: '#e2542c', backgroundColor: '#e2542c', borderWidth: 2.4, pointRadius: 3.5, pointHoverRadius: 5,
              pointBackgroundColor: '#fff', pointBorderWidth: 2, tension: .28, spanGaps: false, order: 1 }
          ]
        },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { position: 'top', align: 'end', labels: { boxWidth: 9, boxHeight: 9, font: { family: 'Inter', size: 10.5 } } },
            tooltip: Object.assign(R.tooltipStyle(), {
              mode: 'index', intersect: false,
              callbacks: {
                title: function (items) { var i = items.length ? items[0].dataIndex : 0; return labels[i] + (byYear[i] && byYear[i].available ? '' : ' · No data'); },
                label: function (ctx) { return ctx.raw === null || ctx.raw === undefined ? null : ' ' + ctx.dataset.label + ': ' + R.fmtNum(ctx.raw); }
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

    var statusDefs = (p.options || {}).statuses || [];
    var counts = (p.headline || {}).status_counts_filtered || {};
    R.mountChart('chartStatusMix', function () {
      return {
        type: 'doughnut',
        data: {
          labels: statusDefs.map(function (s) { return s.label; }),
          datasets: [{
            data: statusDefs.map(function (s) { return Number(counts[s.key] || 0); }),
            backgroundColor: statusDefs.map(function (s) { return s.color; }),
            borderColor: '#fffdf8', borderWidth: 2, hoverOffset: 6
          }]
        },
        options: {
          responsive: true, maintainAspectRatio: false, cutout: '56%',
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 10, font: { family: 'Inter', size: 10.5 }, color: '#35443f' } },
            tooltip: Object.assign(R.tooltipStyle(), {
              callbacks: { label: function (ctx) { return ' ' + ctx.label + ': ' + R.fmtNum(ctx.raw) + ' site(s)'; } }
            })
          }
        }
      };
    });

    R.mountChart('chartTrackedCats', function () {
      return {
        type: 'bar',
        data: {
          labels: labels,
          datasets: (tt.series || []).map(function (s) {
            return { label: s.label, data: s.counts, backgroundColor: s.color, stack: 'cats', borderRadius: 2, barPercentage: .76, categoryPercentage: .82 };
          })
        },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 8, font: { family: 'Inter', size: 9.5 } } },
            tooltip: Object.assign(R.tooltipStyle(), {
              mode: 'index', intersect: false,
              callbacks: {
                title: function (items) {
                  var i = items.length ? items[0].dataIndex : 0;
                  var row = byYear[i];
                  return labels[i] + (row && row.available ? ' · ' + R.fmtNum(row.crashes) + ' crashes in tracked area' : ' · No data');
                },
                label: function (ctx) {
                  if (ctx.raw === null || ctx.raw === undefined || !ctx.raw) return null;
                  return ' ' + ctx.dataset.label + ': ' + R.fmtNum(ctx.raw);
                }
              }
            })
          },
          scales: {
            x: Object.assign({}, AXIS, { stacked: true, grid: { display: false } }),
            y: Object.assign({}, AXIS, { stacked: true, beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) })
          }
        }
      };
    });
  }

  /* --------------------------------------------------------- matrix */
  function renderMatrix(p) {
    var sites = p.sites || [];
    var wrap = el('matrixWrap');
    if (!sites.length) {
      wrap.innerHTML = '<p class="muted table-empty">No tracked sites match the current filters.</p>';
      if (el('matrixLegend')) el('matrixLegend').innerHTML = '';
      return;
    }
    var colMax = {};
    sites.forEach(function (s) {
      (s.yearly || []).forEach(function (row) {
        if (row.available && row.is_hotspot) {
          colMax[row.year] = Math.max(colMax[row.year] || 0, Number(row.hotspot_crashes || 0));
        }
      });
    });
    var head = '<thead><tr><th scope="col" class="mx-site-col">Site</th><th scope="col" class="mx-status-col">Status</th>' +
      YEARS.map(function (y) { return '<th scope="col" class="num mx-year">' + y + '</th>'; }).join('') + '</tr></thead>';
    var body = '<tbody>' + sites.map(function (s) {
      var byY = {};
      (s.yearly || []).forEach(function (r) { byY[r.year] = r; });
      var cells = YEARS.map(function (y) {
        var r = byY[y];
        if (!r || !r.available) {
          return '<td class="mx-cell mx-missing" title="' + y + ': no built dataset">·</td>';
        }
        if (!r.is_hotspot) {
          return '<td class="mx-cell mx-none" title="' + y + ': not in exported top list · area within 1 km: ' + R.fmtNum(r.area_crashes) + ' crashes, ' + R.fmtNum(r.area_deaths) + ' deaths" data-sort-value="0">–</td>';
        }
        var mx = colMax[y] || 1;
        var ratio = Number(r.hotspot_crashes || 0) / mx;
        var cls = ratio >= 0.67 ? ' mx-hot-strong' : ratio >= 0.34 ? ' mx-hot-mid' : '';
        var tip = y + ': #' + r.rank + ' hotspot · ' + r.hotspot_crashes + ' crashes, ' + r.hotspot_deaths + ' deaths, ' + r.hotspot_injuries + ' injuries · area within 1 km: ' + R.fmtNum(r.area_crashes) + ' crashes, ' + R.fmtNum(r.area_deaths) + ' deaths';
        return '<td class="mx-cell mx-hot' + cls + '" title="' + R.esc(tip) + '" data-sort-value="' + r.hotspot_crashes + '">' +
          '<b>' + R.fmtNum(r.hotspot_crashes) + '</b><small>#' + R.esc(r.rank) + '</small></td>';
      }).join('');
      return '<tr>' +
        '<th scope="row" class="mx-site-col"><button type="button" class="link-btn site-open-btn mx-site-btn" data-site="' + R.esc(s.id) + '">' + R.esc(s.id) + '</button>' +
        '<span class="mx-site-name">' + R.esc(siteLabel(s)) + '</span><div class="cell-sub">' + R.esc(s.district + ' · ' + R.titleCase(s.section)) + '</div></th>' +
        '<td class="mx-status-col">' + R.statusBadge(s) + '</td>' + cells + '</tr>';
    }).join('') + '</tbody>';
    wrap.innerHTML = '<table class="data-table research-table matrix-table" id="matrixTable">' + head + body + '</table>';
    if (el('matrixLegend')) {
      el('matrixLegend').innerHTML = R.legend([
        { color: '#f3b7a3', label: 'Lower hotspot crash count in that year' },
        { color: '#e2542c', label: 'Higher hotspot crash count (darker = closer to the column maximum)' },
        { color: '#e8e2d5', label: '“–” not in exported top list that year' },
        { color: '#cfc8ba', label: '“·” no built dataset for that year' }
      ]) + '<p class="muted small">Hover any cell for rank, deaths, injuries and the site’s actual 1 km area crash count that year. Leaving the top list is not proof of safety.</p>';
    }
  }

  /* ---------------------------------------------- yearly rankings */
  function renderYearlyRankings(p) {
    var wrap = el('yearlyRankingsWrap');
    wrap.innerHTML = (p.yearly_rankings || []).map(function (r) {
      if (!r.available) {
        return '<article class="year-rank-card is-missing" style="--swatch:#b9b3a6">' +
          '<h3>' + r.year + ' <span>No data</span></h3>' +
          '<p class="muted small">No built crash dataset for ' + r.year + '. No ranking exists and nothing is estimated.</p></article>';
      }
      var items = (r.hotspots || []).map(function (h) {
        var site = h.site_id ? siteById(h.site_id) : null;
        var label = R.hotspotLabel(h.main_place || h.name || '—', r.year);
        var nm = site ? '<button type="button" class="link-btn site-open-btn" data-site="' + R.esc(site.id) + '">' + R.esc(label) + '</button>' : R.esc(label);
        return '<li><span class="yr-rank">#' + R.esc(h.rank) + '</span><span class="yr-name">' + nm +
          '<small>' + R.esc((h.district || '') + ' · ' + R.fmtNum(h.crashes) + ' crashes · ' + R.fmtNum(h.deaths) + ' deaths') + '</small></span>' +
          '<span class="yr-crash">' + R.fmtNum(h.crashes) + '</span></li>';
      }).join('');
      var tr = r.tracked || {};
      return '<article class="year-rank-card" style="--swatch:#e2542c">' +
        '<h3>' + r.year + ' <span>' + R.fmtNum(r.count) + ' hotspot' + (r.count === 1 ? '' : 's') + '</span></h3>' +
        '<ul class="year-rank-list">' + (items || '<li class="muted small">No hotspots exported.</li>') + '</ul>' +
        '<p class="muted small yr-foot">N1 total: ' + R.fmtNum(r.n1_crashes) + ' crashes (' + R.fmtNum(r.n1_spatial_crashes) + ' geocoded) · tracked area (all sites): ' + (tr.crashes !== undefined ? R.fmtNum(tr.crashes) : '—') + '</p></article>';
    }).join('');
  }

  function renderStatusDefs(p) {
    var defs = p.status_definitions || [];
    var counts = (p.headline || {}).status_counts_filtered || {}, allCounts = (p.headline || {}).status_counts_all || {};
    el('statusDefsWrap').innerHTML = defs.map(function (d) {
      return '<article class="status-def-card" style="--status-color:' + R.esc(d.color) + '">' +
        '<div class="status-def-head"><span class="status-pill" style="--status-color:' + R.esc(d.color) + '"><i></i>' + R.esc(d.label) + '</span>' +
        '<strong>' + R.fmtNum(counts[d.key] || 0) + '</strong></div>' +
        '<p>' + R.esc(d.definition) + '</p>' +
        '<small class="muted">' + R.fmtNum(allCounts[d.key] || 0) + ' site(s) overall · ' + R.fmtNum(counts[d.key] || 0) + ' in current filter</small></article>';
    }).join('');
  }

  /* -------------------------------------------------------- drawer */
  function openSite(id) {
    var p = state.data;
    var s = siteById(id);
    if (!p || !s) return;
    var prof = s.profile || {};
    var types = (p.options || {}).infra_types || [];
    var inf = prof.infra || {};
    var rg = prof.road_geometry || {};
    var sd = prof.setting_detail || {};
    var cats = prof.area_totals && prof.area_totals.categories ? prof.area_totals.categories : {};
    var catDefs = (p.options || {}).categories || [];
    var catChips = catDefs.filter(function (c) { return Number(cats[c.key] || 0) > 0; }).map(function (c) {
      return '<span class="infra-chip"><i class="cat-dot" style="background:' + R.esc(c.color) + '"></i>' + R.esc(c.label) + ' <b>' + R.fmtNum(cats[c.key]) + '</b></span>';
    }).join('') || '<span class="muted small">No area crashes recorded.</span>';

    var latestYear = R.latestSeenYear(s);
    // yearly table
    var ybody = (s.yearly || []).map(function (r) {
      if (!r.available) return '<tr class="row-missing"><td>' + r.year + '</td><td colspan="6" class="muted">No built dataset</td></tr>';
      var hot = r.is_hotspot ? '#' + r.rank + ' · ' + R.fmtNum(r.hotspot_crashes) + ' crashes' : '<span class="muted">Not in top list</span>';
      return '<tr' + (r.is_hotspot ? ' class="row-hot"' : '') + '><td><strong>' + r.year + '</strong></td><td>' + hot + '</td>' +
        '<td class="num">' + R.fmtNum(r.area_crashes) + '</td><td class="num">' + R.fmtNum(r.area_deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(r.area_injuries) + '</td><td class="num">' + R.fmtNum(r.area_fatal_crashes) + '</td>' +
        '<td class="num">' + (r.radius_m ? R.fmtM(r.radius_m) : '—') + '</td></tr>';
    }).join('');

    var html =
      '<div class="research-alert is-info">' + R.esc(s.status_note || '') + '</div>' +
      '<dl class="fact-list">' +
      R.popupRow('Site', R.esc(s.id + ' · ' + s.district + ' · ' + s.section_label)) +
      R.popupRow('Setting proxy', R.esc(R.titleCase(s.setting) + ' · ' + R.fmtNum(sd.poi_500, 0) + ' mapped POI within 500 m')) +
      R.popupRow('Coordinates', R.esc(Number(s.lat).toFixed(5) + ', ' + Number(s.lon).toFixed(5))) +
      R.popupRow('Years seen as hotspot', R.esc((s.years_seen || []).join(', ') || '—') + ' (' + R.fmtNum(s.years_seen_count) + ')') +
      R.popupRow('Peak hotspot', s.peak_hotspot_crashes ? R.fmtNum(s.peak_hotspot_crashes) + ' crashes in ' + R.esc(s.peak_hotspot_year) : '—') +
      R.popupRow('Latest hotspot' + (latestYear ? ' (' + latestYear + ')' : ''), s.latest_hotspot_crashes ? R.fmtNum(s.latest_hotspot_crashes) + ' crashes at #' + R.esc(s.latest_hotspot_rank) : 'Not in latest top list') +
      R.popupRow('All hotspot-ranked crashes', R.fmtNum(s.all_hotspot_crashes) + ' crashes · ' + R.fmtNum(s.all_hotspot_deaths) + ' deaths · ' + R.fmtNum(s.all_hotspot_injuries) + ' injuries') +
      R.popupRow('Area totals (all years, 1 km)', R.fmtNum((prof.area_totals || {}).crashes) + ' crashes · ' + R.fmtNum((prof.area_totals || {}).deaths) + ' deaths · ' + R.fmtNum((prof.area_totals || {}).injuries) + ' injuries') +
      R.popupRow('Area peak', (s.area_peak_year ? R.fmtNum(s.area_peak_crashes) + ' crashes in ' + R.esc(s.area_peak_year) : '—')) +
      (s.control_site_id ? R.popupRow('Matched control site', '<a class="text-link" href="/research/hotspots-vs-controls">' + R.esc(s.control_site_id) + ' (module 2)</a>') : '') +
      '</dl>' +
      '<div class="drawer-sub"><h5>Area crashes by year vs hotspot crashes</h5>' +
      '<div class="drawer-chart-wrap"><canvas id="drawerChart"></canvas></div>' +
      '<p class="muted small">Area crashes: all trusted crashes within 1 km of the site centroid. Hotspot crashes: crashes counted in the exported hotspot circle when ranked.</p></div>' +
      '<div class="drawer-sub"><h5>Year-by-year 2015–2026</h5>' +
      '<div class="table-scroll"><table class="data-table research-table compact-table"><thead><tr><th>Year</th><th>Hotspot rank</th>' +
      '<th class="num">Area crashes</th><th class="num">Deaths</th><th class="num">Injuries</th><th class="num">Fatal</th><th class="num">Radius</th></tr></thead>' +
      '<tbody>' + ybody + '</tbody></table></div></div>' +
      '<div class="drawer-sub"><h5>Mapped infrastructure</h5>' +
      '<p class="drawer-label">Within 250 m</p>' + R.infraListHtml(inf, 250, types) +
      '<p class="drawer-label">Within 500 m</p>' + R.infraListHtml(inf, 500, types) +
      '<p class="drawer-label">Within 1 km</p>' + R.infraListHtml(inf, 1000, types) + '</div>' +
      '<div class="drawer-sub"><h5>Road geometry (2 km buffer)</h5><dl class="fact-list">' +
      (rg.status === 'ok'
        ? R.popupRow('Curvature', R.fmtNum(rg.curvature_deg_per_km, 1) + '° per km') +
          R.popupRow('Sharp turns (≥30°)', R.fmtNum(rg.sharp_turns_ge_30deg)) +
          R.popupRow('N1 mapped length', R.fmtKm(rg.n1_length_km, 1))
        : R.popupRow('Road geometry', R.esc(rg.reason || 'unavailable'))) +
      '</dl><p class="muted small">Road width and median width are not measured in the available data.</p></div>' +
      '<div class="drawer-sub"><h5>Land cover (circle, latest segmentation)</h5>' + R.sharesHtml(prof.landcover) + '</div>' +
      '<div class="drawer-sub"><h5>Area crash categories (all years within 1 km)</h5><div class="infra-chip-row">' + catChips + '</div></div>';

    R.openDrawer({
      kicker: 'Site profile · ' + (s.status_label || s.status),
      title: s.id + ' · ' + siteLabel(s),
      subtitle: s.district + ' · ' + R.titleCase(s.section) + ' · ' + R.titleCase(s.setting),
      html: html,
      onOpen: function () {
        var labels = (s.yearly || []).map(function (r) { return String(r.year); });
        var area = (s.yearly || []).map(function (r) { return r.available ? r.area_crashes : null; });
        var hot = (s.yearly || []).map(function (r) { return r.available && r.is_hotspot ? r.hotspot_crashes : null; });
        R.mountChart('drawerChart', function () {
          return {
            type: 'bar',
            data: {
              labels: labels,
              datasets: [
                { label: 'Area crashes (1 km)', data: area, backgroundColor: '#e2542c', borderRadius: 3, barPercentage: .68, categoryPercentage: .76, order: 2 },
                { label: 'Hotspot crashes', data: hot, type: 'line', borderColor: '#12211e', backgroundColor: '#12211e', borderWidth: 2, pointRadius: 3, pointBackgroundColor: '#fff', pointBorderWidth: 1.5, spanGaps: false, tension: .25, order: 1 }
              ]
            },
            options: {
              responsive: true, maintainAspectRatio: false,
              plugins: {
                legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, font: { family: 'Inter', size: 10 } } },
                tooltip: Object.assign(R.tooltipStyle(), { mode: 'index', intersect: false })
              },
              scales: {
                x: Object.assign({}, AXIS, { grid: { display: false } }),
                y: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) })
              }
            }
          };
        });
      }
    });
  }

  /* --------------------------------------------------------- render */
  function renderNotes(p) {
    el('trendsNotes').innerHTML = (p.notes || []).map(function (n) {
      return '<div class="research-note"><span class="note-dot"></span><p>' + R.esc(n) + '</p></div>';
    }).join('');
  }

  function render(p) {
    state.data = p;
    renderAlerts(p);
    renderKpis(p);
    renderFocus(p);
    renderMap(p);
    renderCharts(p);
    renderMatrix(p);
    renderYearlyRankings(p);
    renderStatusDefs(p);
    renderNotes(p);
  }

  function load() {
    var seq = ++state.seq;
    var pf = params();
    var sig = JSON.stringify([pf.status, pf.district, pf.section, pf.only]);
    if (state.viewSig !== sig) {
      state.viewSig = sig;
      state.pendingRefit = true;
    }
    var loading = el('trendsLoading');
    var errEl = el('trendsError');
    var content = el('trendsContent');
    show(errEl, false);
    if (!state.data) show(loading, true);
    R.api('/api/research/hotspot-trends', params()).then(function (data) {
      if (seq !== state.seq) return;
      initFilters(data);
      // Filters now hold their initial values; record that signature so only
      // real non-year filter changes (not the first load) mark a pending refit.
      var cur = params();
      state.viewSig = JSON.stringify([cur.status, cur.district, cur.section, cur.only]);
      show(loading, false);
      show(content, true);
      render(data);
      R.invalidate('trendsMap');
    }).catch(function (err) {
      if (seq !== state.seq) return;
      show(loading, false);
      if (!state.data) show(content, false);
      errEl.innerHTML = '<strong>Could not load hotspot change analysis.</strong> ' + R.esc(err && err.message ? err.message : err);
      show(errEl, true);
    });
  }

  function bind() {
    ['tYear', 'tStatus', 'tDistrict', 'tSection', 'tOnly'].forEach(function (id) {
      var node = el(id);
      if (node) node.addEventListener('change', load);
    });
    var reset = el('tReset');
    if (reset) reset.addEventListener('click', function () {
      var d = state.defaults || { year: '', status: 'all', district: 'all', section: 'all', only: 'all' };
      var map = { tYear: d.year, tStatus: d.status, tDistrict: d.district, tSection: d.section, tOnly: d.only };
      Object.keys(map).forEach(function (id) { if (el(id)) el(id).value = map[id]; });
      load();
    });
    document.addEventListener('click', function (ev) {
      var b = ev.target.closest ? ev.target.closest('.site-open-btn, .site-item') : null;
      if (!b) return;
      var id = b.dataset.site;
      if (id) openSite(id);
    });
  }

  document.addEventListener('DOMContentLoaded', function () { bind(); load(); });
})();
