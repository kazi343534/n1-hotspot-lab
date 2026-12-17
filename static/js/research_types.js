/* N1 Hotspot Lab — Research module 1: accident-type classification */
(function () {
  'use strict';

  var R = window.N1Research;
  var state = { data: null, seq: 0, ready: false };
  var rawSearch = '', rawOnlyRule = false;

  var AXIS = {
    grid: { color: 'rgba(225,218,203,.7)' },
    ticks: { color: '#6f7a74', font: { family: 'Inter', size: 10 } },
    border: { color: '#d2c8b4' }
  };

  function show(el, on) { if (el) el.hidden = !on; }

  function el(id) { return document.getElementById(id); }

  function params() {
    return {
      year: el('fYear') ? el('fYear').value : 'all',
      district: el('fDistrict') ? el('fDistrict').value : 'all',
      category: el('fCategory') ? el('fCategory').value : 'all',
      hotspot: el('fHotspot') ? el('fHotspot').value : 'all'
    };
  }

  function initFilters(p) {
    if (state.ready) return;
    state.ready = true;
    var o = p.options || {};
    R.setOptions(el('fYear'), R.yearOptions(o.years), 'all');
    R.setOptions(el('fDistrict'), [{ value: 'all', label: 'All districts' }].concat(
      (o.districts || []).map(function (d) {
        return { value: d.value, label: d.label + (d.crashes !== undefined ? ' · ' + d.crashes + ' crashes' : '') };
      })), 'all');
    R.setOptions(el('fCategory'), [{ value: 'all', label: 'All categories' }].concat(
      (o.categories || []).map(function (c) { return { value: c.key, label: c.label }; })), 'all');
    R.setOptions(el('fHotspot'), (o.hotspot || []).map(function (h) { return { value: h.value, label: h.label }; }), 'all');
  }

  /* ------------------------------------------------------------ KPIs */
  function renderKpis(p) {
    var h = p.headline || {};
    var top = h.top_category;
    R.kpis(el('typesKpis'), [
      { label: 'Crashes analysed', value: R.fmtNum(h.total_crashes), note: R.esc(h.coverage_note || '') },
      { label: 'Rule-classified', value: R.fmtNum(h.rule_classified), note: R.fmtPct(h.rule_classified_pct) + ' of crashes have a clear mechanism cue', tone: 'accent' },
      { label: 'Other / mixed / unspecified', value: R.fmtNum(h.other_crashes),
        note: R.fmtNum(h.mixed) + ' mixed · ' + R.fmtNum(h.unspecified) + ' unspecified · ' + R.fmtNum(h.empty) + ' empty' },
      { label: 'Deaths', value: R.fmtNum(h.deaths), note: R.fmtNum(h.total_crashes ? 100 * h.deaths / h.total_crashes : 0, 1) + ' deaths per 100 crashes' },
      { label: 'Injuries', value: R.fmtNum(h.injuries), note: 'Injured people recorded on these crashes' },
      { label: 'Top category', value: top ? R.esc(top.label) : '—', note: top ? R.fmtNum(top.crashes) + ' crashes · ' + R.fmtPct(top.share_pct) : 'No crashes in view' }
    ]);
  }

  /* ----------------------------------------------------------- charts */
  function renderCharts(p) {
    var rows = p.category_table || [];
    var trend = p.trend || {};

    R.mountChart('chartTypeMix', function () {
      return {
        type: 'doughnut',
        data: {
          labels: rows.map(function (r) { return r.label; }),
          datasets: [{
            data: rows.map(function (r) { return r.crashes; }),
            backgroundColor: rows.map(function (r) { return r.color; }),
            borderColor: '#fffdf8', borderWidth: 2, hoverOffset: 6
          }]
        },
        options: {
          responsive: true, maintainAspectRatio: false, cutout: '56%',
          plugins: {
            legend: { position: 'bottom', labels: { boxWidth: 9, boxHeight: 9, padding: 11, font: { family: 'Inter', size: 10.5 }, color: '#35443f' } },
            tooltip: Object.assign(R.tooltipStyle(), {
              callbacks: {
                label: function (ctx) {
                  var r = rows[ctx.dataIndex] || {};
                  return ' ' + r.label + ': ' + R.fmtNum(r.crashes) + ' (' + R.fmtPct(r.share_pct) + ')';
                }
              }
            })
          }
        }
      };
    });

    R.mountChart('chartTypeSeverity', function () {
      return {
        type: 'bar',
        data: {
          labels: rows.map(function (r) { return r.label.replace('Loss of control / overturning', 'Loss of control'); }),
          datasets: [
            { label: 'Deaths', data: rows.map(function (r) { return r.deaths; }), backgroundColor: '#e2542c', borderRadius: 4, barPercentage: .72, categoryPercentage: .66 },
            { label: 'Injuries', data: rows.map(function (r) { return r.injuries; }), backgroundColor: '#146b5e', borderRadius: 4, barPercentage: .72, categoryPercentage: .66 }
          ]
        },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: {
            legend: { position: 'top', align: 'end', labels: { boxWidth: 9, boxHeight: 9, font: { family: 'Inter', size: 10.5 } } },
            tooltip: Object.assign(R.tooltipStyle(), { mode: 'index', intersect: false })
          },
          scales: {
            x: Object.assign({}, AXIS, { grid: { display: false }, ticks: Object.assign({}, AXIS.ticks, { maxRotation: 32, minRotation: 0 }) }),
            y: Object.assign({}, AXIS, { beginAtZero: true, ticks: Object.assign({}, AXIS.ticks, { precision: 0 }) })
          }
        }
      };
    });

    R.mountChart('chartTypeTrend', function () {
      var series = (trend.series || []);
      return {
        type: 'bar',
        data: {
          labels: trend.labels || [],
          datasets: series.map(function (s) {
            return { label: s.label, data: s.counts, backgroundColor: s.color, borderRadius: 2, stack: 'cats', barPercentage: .78, categoryPercentage: .82 };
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
                  var b = (trend.by_year || [])[i];
                  return (trend.labels || [])[i] + (b && b.available ? ' · ' + R.fmtNum(b.total) + ' crashes' : ' · No data');
                },
                label: function (ctx) {
                  if (ctx.raw === null || ctx.raw === undefined) return null;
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

    R.mountChart('chartDistrictMix', function () {
      var dists = (p.by_district || []).slice(0, 14);
      var cats = (p.options && p.options.categories) || [];
      return {
        type: 'bar',
        data: {
          labels: dists.map(function (d) { return d.district + ' (' + d.crashes + ')'; }),
          datasets: cats.map(function (c) {
            return {
              label: c.label, backgroundColor: c.color, stack: 'mix', barPercentage: .74, categoryPercentage: .78,
              data: dists.map(function (d) { return (d.shares || {})[c.key] || 0; })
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
                  return ' ' + ctx.dataset.label + ': ' + R.fmtPct(ctx.raw);
                }
              }
            })
          },
          scales: {
            x: Object.assign({}, AXIS, { stacked: true, min: 0, max: 100, ticks: Object.assign({}, AXIS.ticks, { callback: function (v) { return v + '%'; } }) }),
            y: Object.assign({}, AXIS, { stacked: true, grid: { display: false }, ticks: Object.assign({}, AXIS.ticks, { font: { family: 'Inter', size: 10 } }) })
          }
        }
      };
    });
  }

  /* ----------------------------------------------------------- tables */
  function renderCategoryTable(p) {
    var rows = p.category_table || [];
    var total = (p.headline || {}).total_crashes || 0;
    var head = '<thead><tr>' +
      '<th scope="col">Category</th>' +
      R.sortableHead('Crashes', 'num') + R.sortableHead('Share', 'num') +
      R.sortableHead('Deaths', 'num') + R.sortableHead('Injuries', 'num') +
      R.sortableHead('Fatal crashes', 'num') + R.sortableHead('Deaths / 100', 'num') +
      R.sortableHead('Mean severity', 'num') + R.sortableHead('In hotspot', 'num') +
      R.sortableHead('Rule basis', 'num') +
      '</tr></thead>';
    var body = '<tbody>' + rows.map(function (r) {
      return '<tr>' +
        '<td><span class="cat-dot" style="background:' + R.esc(r.color) + '"></span>' +
        '<button type="button" class="link-btn cat-filter-btn" data-cat="' + R.esc(r.key) + '" title="' + R.esc(r.description) + '">' + R.esc(r.label) + '</button>' +
        '<div class="cell-sub">' + R.esc(r.description) + '</div></td>' +
        '<td class="num" data-sort-value="' + r.crashes + '"><strong>' + R.fmtNum(r.crashes) + '</strong></td>' +
        '<td class="num" data-sort-value="' + r.share_pct + '">' + R.fmtPct(r.share_pct) + '</td>' +
        '<td class="num" data-sort-value="' + r.deaths + '">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num" data-sort-value="' + r.injuries + '">' + R.fmtNum(r.injuries) + '</td>' +
        '<td class="num" data-sort-value="' + r.fatal_crashes + '">' + R.fmtNum(r.fatal_crashes) + '</td>' +
        '<td class="num" data-sort-value="' + r.deaths_per_100_crashes + '">' + R.fmtNum(r.deaths_per_100_crashes, 1) + '</td>' +
        '<td class="num" data-sort-value="' + r.mean_severity + '">' + R.fmtNum(r.mean_severity, 2) + '</td>' +
        '<td class="num" data-sort-value="' + r.in_hotspot + '">' + R.fmtNum(r.in_hotspot) + ' <span class="muted">(' + R.fmtPct(r.in_hotspot_share_pct) + ')</span></td>' +
        '<td class="num" data-sort-value="' + r.basis_rule + '">' + R.fmtNum(r.basis_rule) + ' <span class="muted">/ ' + R.fmtNum(r.crashes) + '</span></td>' +
        '</tr>';
    }).join('') +
      '<tr class="row-total"><td><strong>Total</strong></td><td class="num"><strong>' + R.fmtNum(total) + '</strong></td>' +
      '<td class="num">100.0%</td><td class="num">' + R.fmtNum((p.headline || {}).deaths) + '</td>' +
      '<td class="num">' + R.fmtNum((p.headline || {}).injuries) + '</td><td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">—</td><td class="num">' +
      R.fmtNum((p.headline || {}).rule_classified) + '</td></tr>' +
      '</tbody>';
    var wrap = el('categoryTableWrap');
    wrap.innerHTML = '<table class="data-table research-table" id="categoryTable">' + head + body + '</table>';
    R.enableSorting(el('categoryTable'));
    Array.prototype.forEach.call(wrap.querySelectorAll('.cat-filter-btn'), function (btn) {
      btn.addEventListener('click', function () {
        if (!el('fCategory')) return;
        el('fCategory').value = btn.dataset.cat;
        load();
      });
    });
  }

  function renderHotspotCompare(p) {
    var wrap = el('hotspotCompareWrap');
    var rows = p.by_hotspot || [];
    var body = rows.map(function (r) {
      return '<tr>' +
        '<td>' + (r.key === 'in' ? '<span class="cat-dot" style="background:#e2542c"></span>' : '<span class="cat-dot" style="background:#7c8580"></span>') + R.esc(r.label) + '</td>' +
        '<td class="num">' + R.fmtNum(r.crashes) + ' <span class="muted">(' + R.fmtPct(r.share_pct) + ')</span></td>' +
        '<td class="num">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(r.injuries) + '</td>' +
        '<td class="num">' + R.fmtNum(r.deaths_per_100_crashes, 1) + '</td>' +
        '<td class="num">' + R.fmtNum(r.injuries_per_100_crashes, 1) + '</td>' +
        '<td class="num">' + R.fmtPct(r.fatal_share_pct) + '</td>' +
        '<td class="num">' + R.fmtNum(r.mean_severity, 2) + '</td></tr>';
    }).join('');
    if (!body) body = '<tr><td colspan="8" class="muted">No crashes outside/inside exported hotspots in view.</td></tr>';
    wrap.innerHTML = '<div class="table-card-head"><h3>Inside vs outside exported hotspots</h3><p class="muted small">Hotspot-status filter is not applied to this table.</p></div>' +
      '<div class="table-scroll"><table class="data-table research-table"><thead><tr>' +
      '<th scope="col">Group</th><th scope="col" class="num">Crashes</th><th scope="col" class="num">Deaths</th>' +
      '<th scope="col" class="num">Injuries</th><th scope="col" class="num">Deaths / 100</th><th scope="col" class="num">Injuries / 100</th>' +
      '<th scope="col" class="num">Fatal share</th><th scope="col" class="num">Mean severity</th></tr></thead><tbody>' + body + '</tbody></table></div>';
  }

  function renderDistrictTable(p) {
    var wrap = el('districtTableWrap');
    var rows = p.by_district || [];
    var total = rows.reduce(function (a, r) { return a + Number(r.crashes || 0); }, 0);
    var body = rows.map(function (r) {
      return '<tr>' +
        '<td><strong>' + R.esc(r.district) + '</strong></td>' +
        '<td class="num">' + R.fmtNum(r.crashes) + '</td>' +
        '<td class="num">' + R.fmtPct(total ? 100 * r.crashes / total : 0) + '</td>' +
        '<td class="num">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num">' + R.fmtNum(r.injuries) + '</td>' +
        '<td class="num">' + R.fmtNum(r.deaths_per_100_crashes, 1) + '</td>' +
        '<td><span class="status-pill" style="--status-color:' + R.esc(catColor(p, r.top_category)) + '"><i></i>' + R.esc(r.top_category_label || '—') + '</span></td>' +
        '<td class="num">' + R.fmtNum(r.in_hotspot) + '</td></tr>';
    }).join('');
    if (!body) body = '<tr><td colspan="8" class="muted">No crashes in this view.</td></tr>';
    wrap.innerHTML = '<div class="table-card-head"><h3>By district</h3><p class="muted small">District filter is not applied to this table.</p></div>' +
      '<div class="table-scroll"><table class="data-table research-table"><thead><tr>' +
      '<th scope="col">District</th><th scope="col" class="num">Crashes</th><th scope="col" class="num">Share</th>' +
      '<th scope="col" class="num">Deaths</th><th scope="col" class="num">Injuries</th><th scope="col" class="num">Deaths / 100</th>' +
      '<th scope="col">Top category</th><th scope="col" class="num">In hotspot</th></tr></thead><tbody>' + body + '</tbody></table></div>';
  }

  function catColor(p, key) {
    var cats = (p.options || {}).categories || [];
    for (var i = 0; i < cats.length; i += 1) if (cats[i].key === key) return cats[i].color;
    return '#7c8580';
  }

  var BASIS_LABELS = { rule: ['Rule', '#146b5e'], mixed: ['Mixed', '#d9a441'], unspecified: ['Unspecified', '#7c8580'], empty: ['Empty', '#a53228'] };

  function renderRawTable() {
    var p = state.data;
    var wrap = el('rawTableWrap');
    if (!p || !wrap) return;
    var rows = (p.raw_table || []).slice();
    var q = rawSearch.trim().toLowerCase();
    if (rawOnlyRule) rows = rows.filter(function (r) { return r.basis === 'rule'; });
    if (q) {
      rows = rows.filter(function (r) {
        return (r.raw_display || '').toLowerCase().indexOf(q) >= 0 ||
          (r.category_label || '').toLowerCase().indexOf(q) >= 0 ||
          (r.cues || []).join(' ').toLowerCase().indexOf(q) >= 0;
      });
    }
    if (el('rawCount')) el('rawCount').textContent = 'Showing ' + rows.length + ' of ' + (p.raw_table || []).length + ' distinct raw values';
    if (!rows.length) {
      wrap.innerHTML = '<p class="muted table-empty">No raw accident_type values match the current selection.</p>';
      return;
    }
    var body = rows.map(function (r) {
      var binfo = BASIS_LABELS[r.basis] || [R.titleCase(r.basis || ''), '#7c8580'];
      var cue = (r.cues || []).length ? r.cues.join(', ') : (r.reason || '—');
      return '<tr>' +
        '<td class="raw-cell">' + R.esc(r.raw_display) + '</td>' +
        '<td class="num" data-sort-value="' + r.crashes + '"><strong>' + R.fmtNum(r.crashes) + '</strong></td>' +
        '<td class="num" data-sort-value="' + r.share_pct + '">' + R.fmtPct(r.share_pct) + '</td>' +
        '<td class="num" data-sort-value="' + r.deaths + '">' + R.fmtNum(r.deaths) + '</td>' +
        '<td class="num" data-sort-value="' + r.injuries + '">' + R.fmtNum(r.injuries) + '</td>' +
        '<td class="small">' + R.esc((r.years || []).join(', ')) + '</td>' +
        '<td><span class="status-pill" style="--status-color:' + R.esc(catColor(p, r.category)) + '"><i></i>' + R.esc(r.category_label) + '</span></td>' +
        '<td><span class="data-pill ' + (r.basis === 'rule' ? 'is-measured' : r.basis === 'mixed' ? 'is-partial' : 'is-unavailable') + '">' + R.esc(binfo[0]) + '</span></td>' +
        '<td class="small muted">' + R.esc(cue) + '</td></tr>';
    }).join('');
    wrap.innerHTML = '<table class="data-table research-table" id="rawTable"><thead><tr>' +
      '<th scope="col">Raw accident_type wording</th>' + R.sortableHead('Crashes', 'num') + R.sortableHead('Share', 'num') +
      R.sortableHead('Deaths', 'num') + R.sortableHead('Injuries', 'num') + '<th scope="col">Years</th>' +
      '<th scope="col">Classification</th><th scope="col">Basis</th><th scope="col">Rule cue / reason</th></tr></thead>' +
      '<tbody>' + body + '</tbody></table>';
    R.enableSorting(el('rawTable'));
  }

  function renderAlerts(p) {
    var h = p.headline || {};
    var html = '';
    if (h.selected_year_missing) {
      html += R.notice('warn', '<strong>No built crash dataset covers ' + R.esc(p.filters.year) + '.</strong> The view is empty until that year is uploaded and built. Other years remain available in the year selector.');
    }
    if (!h.total_crashes && !h.selected_year_missing) {
      html += R.notice('info', 'No crashes match the current filters.');
    }
    if (h.total_crashes && p.trend && (p.trend.available || []).some(function (a) { return !a; })) {
      var missing = [];
      (p.trend.labels || []).forEach(function (y, i) { if (!p.trend.available[i]) missing.push(y); });
      html += R.notice('info', 'Trend charts cover 2015–2026. Years without a built dataset (' + R.esc(missing.join(', ')) + ') are left as gaps and never estimated.');
    }
    el('typesAlerts').innerHTML = html;
    var note = el('typesFilterNote');
    if (note) {
      note.innerHTML = R.esc(h.coverage_note || '') +
        ' · Year filter applies to totals, tables and category charts; the yearly trend and district mix ignore it. Click a category name in the table to filter by it.';
    }
  }

  function renderNotes(p) {
    el('typesNotes').innerHTML = (p.notes || []).map(function (n) {
      return '<div class="research-note"><span class="note-dot"></span><p>' + R.esc(n) + '</p></div>';
    }).join('');
  }

  function render(p) {
    state.data = p;
    renderAlerts(p);
    renderKpis(p);
    renderNotes(p);
    renderCategoryTable(p);
    renderHotspotCompare(p);
    renderDistrictTable(p);
    renderRawTable();
    renderCharts(p);
  }

  function load() {
    var seq = ++state.seq;
    var loading = el('typesLoading');
    var errEl = el('typesError');
    var content = el('typesContent');
    show(errEl, false);
    if (!state.data) show(loading, true);
    var p = params();
    R.api('/api/research/accident-types', p).then(function (data) {
      if (seq !== state.seq) return;
      initFilters(data);
      show(loading, false);
      show(content, true);
      render(data);
    }).catch(function (err) {
      if (seq !== state.seq) return;
      show(loading, false);
      if (!state.data) show(content, false);
      errEl.innerHTML = '<strong>Could not load accident-type analysis.</strong> ' + R.esc(err && err.message ? err.message : err);
      show(errEl, true);
    });
  }

  function bind() {
    ['fYear', 'fDistrict', 'fCategory', 'fHotspot'].forEach(function (id) {
      var node = el(id);
      if (node) node.addEventListener('change', load);
    });
    var reset = el('fReset');
    if (reset) reset.addEventListener('click', function () {
      ['fYear', 'fDistrict', 'fCategory', 'fHotspot'].forEach(function (id) {
        var node = el(id);
        if (node) node.value = 'all';
      });
      load();
    });
    var search = el('rawSearch');
    if (search) search.addEventListener('input', function () { rawSearch = search.value; renderRawTable(); });
    var only = el('rawOnlyRule');
    if (only) only.addEventListener('change', function () { rawOnlyRule = only.checked; renderRawTable(); });
  }

  document.addEventListener('DOMContentLoaded', function () { bind(); load(); });
})();
