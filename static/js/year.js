/* N1 Hotspot Lab — year detail page */
(function () {
  'use strict';

  var N = window.N1;
  var state = {
    q: '', hotspot: '', reliable: '', sort: 'date_desc', page: 1, perPage: 25,
    pages: 0, total: 0, loaded: false, loading: false
  };
  var opts = null;
  var buildData = null;
  var trendsDone = false;
  var monthlyChart = null;
  var hourlyChart = null;

  function init(options) {
    opts = options;
    var dataEl = document.getElementById('year-data');
    if (dataEl) {
      try { buildData = JSON.parse(dataEl.textContent); } catch (e) { buildData = null; }
    }

    initTabs();
    initCrashes();
    initRebuild();
    initDelete();
    initMediaSwitches();

    if (opts.building) {
      var attempts = 0;
      var timer = setInterval(async function () {
        attempts += 1;
        try {
          var ds = await N.request('/api/datasets/' + encodeURIComponent(opts.datasetId));
          if (ds.status !== 'building') {
            clearInterval(timer);
            window.location.reload();
          }
        } catch (e) { /* keep waiting */ }
        if (attempts > 200) clearInterval(timer);
      }, 2500);
    }
  }

  /* --------------------------------------------------------- image switches */
  function initMediaSwitches() {
    document.querySelectorAll('.media-switch').forEach(function (sw) {
      var media = sw.closest('.hotspot-card-media');
      if (!media) return;
      var photo = media.querySelector('[data-media-photo]');
      var segmentation = media.querySelector('[data-media-seg]');
      if (!photo || !segmentation) return;
      sw.querySelectorAll('button').forEach(function (button) {
        button.addEventListener('click', function () {
          var showSegmentation = button.getAttribute('data-media-view') === 'seg';
          photo.hidden = showSegmentation;
          segmentation.hidden = !showSegmentation;
          sw.querySelectorAll('button').forEach(function (other) {
            var active = other === button;
            other.classList.toggle('is-active', active);
            other.setAttribute('aria-pressed', active ? 'true' : 'false');
          });
        });
      });
    });
  }

  /* ------------------------------------------------------------------ tabs */
  function initTabs() {
    var buttons = Array.prototype.slice.call(document.querySelectorAll('.tab-btn'));
    var panels = Array.prototype.slice.call(document.querySelectorAll('.tab-panel'));
    if (!buttons.length) return;

    function activate(name, updateHash) {
      buttons.forEach(function (btn) {
        var on = btn.getAttribute('data-tab') === name;
        btn.classList.toggle('is-active', on);
        btn.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      panels.forEach(function (panel) {
        var on = panel.getAttribute('data-panel') === name;
        panel.hidden = !on;
        panel.classList.toggle('is-active', on);
      });
      if (name === 'crashes') {
        if (!state.loaded) loadCrashes();
        else if (state.tableScroll) { /* keep position */ }
      }
      if (name === 'trends') initTrends();
      if (updateHash !== false) {
        try { history.replaceState(null, '', '#' + name); } catch (e) { /* noop */ }
      }
    }

    buttons.forEach(function (btn) {
      btn.addEventListener('click', function () { activate(btn.getAttribute('data-tab')); });
    });

    var initial = (window.location.hash || '').replace('#', '');
    var valid = buttons.some(function (b) { return b.getAttribute('data-tab') === initial; });
    activate(valid ? initial : 'map', false);
  }

  /* ------------------------------------------------------------------ trends */
  function formatMonth(ym) {
    var m = /^(\d{4})-(\d{2})$/.exec(String(ym));
    if (!m) return ym;
    var months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return months[Number(m[2]) - 1] + " '" + m[1].slice(2);
  }

  function initTrends() {
    if (trendsDone || !buildData || !buildData.analytics) return;
    trendsDone = true;
    var analytics = buildData.analytics;

    var monthlyCanvas = document.getElementById('monthlyChart');
    if (monthlyCanvas) {
      if (!analytics.monthly || !analytics.monthly.length) {
        replaceCanvasMessage(monthlyCanvas, 'No readable dates in this file, so there is no monthly series.');
      } else if (N.chartAvailable(monthlyCanvas)) {
        var labels = analytics.monthly.map(function (m) { return formatMonth(m.month); });
        var options = N.baseChartOptions(true);
        options.plugins.tooltip.callbacks = {
          label: function (item) { return item.dataset.label + ': ' + N.num(item.raw); }
        };
        monthlyChart = new Chart(monthlyCanvas.getContext('2d'), {
          type: 'bar',
          data: {
            labels: labels,
            datasets: [
              {
                label: 'Crashes', data: analytics.monthly.map(function (m) { return m.crashes; }),
                backgroundColor: 'rgba(226,84,44,.78)', borderRadius: 3, barPercentage: .72,
                yAxisID: 'y', order: 2
              },
              {
                label: 'Deaths', data: analytics.monthly.map(function (m) { return m.deaths; }),
                type: 'line', borderColor: N.colors.teal, backgroundColor: N.colors.teal,
                borderWidth: 2, pointRadius: 2.2, tension: .3, yAxisID: 'y1', order: 0
              }
            ]
          },
          options: options
        });
      }
    }

    var hourlyCanvas = document.getElementById('hourlyChart');
    if (hourlyCanvas) {
      if (!analytics.hourly || !analytics.hourly.length) {
        replaceCanvasMessage(hourlyCanvas, 'No readable times in this file.');
      } else if (N.chartAvailable(hourlyCanvas)) {
        var hOptions = N.baseChartOptions(false);
        hOptions.plugins.tooltip.callbacks = {
          title: function (items) { return (String(items[0].label).padStart(2, '0') + ':00 – ' + String(items[0].label).padStart(2, '0') + ':59'); },
          label: function (item) { return 'Crashes: ' + N.num(item.raw); }
        };
        hourlyChart = new Chart(hourlyCanvas.getContext('2d'), {
          type: 'bar',
          data: {
            labels: analytics.hourly.map(function (h) { return String(h.hour).padStart(2, '0'); }),
            datasets: [{
              data: analytics.hourly.map(function (h) { return h.crashes; }),
              backgroundColor: analytics.hourly.map(function (h) {
                return (h.hour >= 18 || h.hour < 6) ? 'rgba(20,107,94,.82)' : 'rgba(217,164,65,.55)';
              }),
              borderRadius: 3,
              barPercentage: .82
            }]
          },
          options: hOptions
        });
      }
    }
  }

  function replaceCanvasMessage(canvas, message) {
    var wrap = canvas.parentElement;
    if (wrap) wrap.innerHTML = '<p class="muted" style="display:grid;place-items:center;height:100%;font-size:12px;text-align:center;padding:20px">' + N.escapeHtml(message) + '</p>';
  }

  /* ------------------------------------------------------------------ crash table */
  function initCrashes() {
    if (!document.getElementById('crashTable')) return;
    var search = document.getElementById('crashSearch');
    var hotspot = document.getElementById('hotspotFilter');
    var reliable = document.getElementById('reliableFilter');
    var sort = document.getElementById('sortFilter');
    var debounce = null;

    if (search) {
      search.addEventListener('input', function () {
        clearTimeout(debounce);
        debounce = setTimeout(function () {
          state.q = search.value.trim();
          state.page = 1;
          loadCrashes();
        }, 300);
      });
    }
    if (hotspot) hotspot.addEventListener('change', function () { state.hotspot = hotspot.value; state.page = 1; loadCrashes(); });
    if (reliable) reliable.addEventListener('change', function () { state.reliable = reliable.value; state.page = 1; loadCrashes(); });
    if (sort) sort.addEventListener('change', function () { state.sort = sort.value; state.page = 1; loadCrashes(); });

    document.getElementById('prevPage').addEventListener('click', function () {
      if (state.page > 1) { state.page -= 1; loadCrashes(); }
    });
    document.getElementById('nextPage').addEventListener('click', function () {
      if (state.page < state.pages) { state.page += 1; loadCrashes(); }
    });

    // clicking a hotspot badge inside the table filters to that hotspot
    document.getElementById('crashTable').addEventListener('click', function (ev) {
      var btn = ev.target.closest('[data-hs]');
      if (!btn) return;
      if (hotspot) {
        hotspot.value = btn.getAttribute('data-hs');
        state.hotspot = hotspot.value;
        state.page = 1;
        loadCrashes();
      }
    });
  }

  async function loadCrashes() {
    if (!opts || state.loading) return;
    state.loading = true;
    var tbody = document.querySelector('#crashTable tbody');
    var countEl = document.getElementById('crashCount');
    var pageLabel = document.getElementById('pageLabel');
    var prev = document.getElementById('prevPage');
    var next = document.getElementById('nextPage');
    if (tbody) tbody.innerHTML = '<tr><td colspan="9" class="table-empty"><span class="spinner"></span> Loading crash log…</td></tr>';
    if (countEl) countEl.textContent = 'Loading…';

    var params = new URLSearchParams({
      q: state.q, hotspot: state.hotspot, reliable: state.reliable,
      sort: state.sort, page: String(state.page), per_page: String(state.perPage)
    });

    try {
      var data = await N.request('/api/datasets/' + encodeURIComponent(opts.datasetId) + '/events?' + params.toString());
      state.total = data.total;
      state.pages = data.pages;
      state.page = data.page || 1;
      state.loaded = true;

      if (!data.rows.length) {
        tbody.innerHTML = '<tr><td colspan="9" class="table-empty">No crashes match those filters.</td></tr>';
      } else {
        tbody.innerHTML = data.rows.map(renderCrashRow).join('');
      }

      var from = state.total ? ((state.page - 1) * data.per_page + 1) : 0;
      var to = Math.min(state.page * data.per_page, state.total);
      countEl.textContent = 'Showing ' + N.num(from) + '–' + N.num(to) + ' of ' + N.num(state.total) + ' crashes';
      pageLabel.textContent = 'Page ' + state.page + ' / ' + (state.pages || 1);
      prev.disabled = state.page <= 1;
      next.disabled = state.page >= (state.pages || 1);
    } catch (err) {
      tbody.innerHTML = '<tr><td colspan="9" class="table-empty">Could not load crashes: ' + N.escapeHtml(err.message) + '</td></tr>';
      countEl.textContent = 'Could not load';
      N.toast(err.message, 'error');
    } finally {
      state.loading = false;
    }
  }

  function renderCrashRow(row) {
    var hotspot = row.hotspot_rank
      ? '<button type="button" class="hotspot-ref" data-hs="' + row.hotspot_rank + '" title="Filter to this hotspot">#' + row.hotspot_rank + '</button>'
      : '<span class="hotspot-ref is-none">—</span>';
    var trust = row.trusted ? '' : '<span class="tag-soft" title="Snapped far from the road">check location</span>';
    var source = /^https?:\/\//i.test(row.source_url || '')
      ? '<a class="src-link" href="' + N.escapeHtml(row.source_url) + '" target="_blank" rel="noopener">Article ↗</a>'
      : '<span class="muted">—</span>';
    return '<tr>' +
      '<td style="white-space:nowrap">' + N.fmtDate(row.date) + '</td>' +
      '<td class="place-cell"><strong>' + N.escapeHtml(row.place) + '</strong><span>' + N.escapeHtml(row.accident_type || '') + ' ' + trust + '</span></td>' +
      '<td>' + N.escapeHtml(row.district) + '</td>' +
      '<td class="num">' + N.num(row.deaths) + '</td>' +
      '<td class="num">' + N.num(row.injuries) + '</td>' +
      '<td class="num">' + N.num(row.severity) + '</td>' +
      '<td>' + hotspot + '</td>' +
      '<td style="max-width:180px"><span class="tag-soft">' + N.escapeHtml(row.vehicle) + '</span></td>' +
      '<td>' + source + '</td>' +
      '</tr>';
  }

  /* ------------------------------------------------------------------ rebuild */
  function initRebuild() {
    var modal = document.getElementById('rebuildModal');
    var form = document.getElementById('rebuildForm');
    var overlay = document.getElementById('buildOverlay');
    var overlayBar = document.getElementById('buildOverlayBar');
    var overlayMsg = document.getElementById('buildOverlayMsg');

    document.querySelectorAll('[data-open-rebuild]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (!modal) {
          N.toast('Rebuild settings are not available for this dataset. Upload it again from the Upload page.', 'error');
          return;
        }
        modal.hidden = false;
        document.body.style.overflow = 'hidden';
        var first = modal.querySelector('input, select, button');
        if (first) first.focus();
      });
    });

    document.querySelectorAll('[data-close-rebuild]').forEach(function (btn) {
      btn.addEventListener('click', close);
    });
    if (modal) {
      modal.addEventListener('click', function (ev) { if (ev.target === modal) close(); });
    }
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') close();
    });

    function close() {
      if (modal) modal.hidden = true;
      if (overlay) overlay.hidden = true;
      document.body.style.overflow = '';
    }

    if (!form) return;
    form.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      var fd = new FormData(form);
      var payload = {
        method: fd.get('method') || 'auto',
        top: Number(fd.get('top') || 7),
        min_events: Number(fd.get('min_events') || 2),
        eps_km: Number(fd.get('eps_km') || 2),
        window_km: Number(fd.get('window_km') || 1),
        max_snap_m: Number(fd.get('max_snap_m') || 1500),
        death_weight: Number(fd.get('death_weight') || 3),
        min_radius: Number(fd.get('min_radius') || 500),
        max_radius: Number(fd.get('max_radius') || 1000),
        ignore_placeholder_times: fd.has('ignore_placeholder_times'),
        snap_to_n1: fd.has('snap_to_n1'),
        only_n1: fd.has('only_n1'),
        no_dedupe: fd.has('no_dedupe'),
        no_tiles: !fd.has('satellite'),
        no_zoom_pngs: !fd.has('zoom_pngs'),
        segment_closeups: fd.has('segmentation')
      };

      var submit = form.querySelector('button[type="submit"]');
      if (submit) { submit.disabled = true; submit.textContent = 'Starting…'; }

      try {
        var res = await N.request('/api/datasets/' + encodeURIComponent(opts.datasetId) + '/rebuild', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        if (modal) modal.hidden = true;
        if (overlay) overlay.hidden = false;
        if (overlayBar) overlayBar.style.width = '4%';
        if (overlayMsg) overlayMsg.textContent = 'Queued. The agent will start in a moment…';

        var job = await N.pollJob(res.job.id, function (j) {
          if (overlayBar) overlayBar.style.width = Math.max(4, j.pct || 0) + '%';
          if (overlayMsg) overlayMsg.textContent = j.message || 'Working…';
        });
        if (overlayBar) overlayBar.style.width = '100%';
        if (overlayMsg) {
          overlayMsg.textContent = job.status === 'done'
            ? 'Build complete — refreshing the page…'
            : (job.status === 'partial' ? 'Finished with some errors — refreshing…' : 'The build hit an error — refreshing the report…');
        }
        setTimeout(function () { window.location.reload(); }, 900);
      } catch (err) {
        N.toast(err.message, 'error');
        if (submit) { submit.disabled = false; submit.textContent = 'Start rebuild'; }
        if (overlay) overlay.hidden = true;
        document.body.style.overflow = '';
      }
    });
  }

  /* ------------------------------------------------------------------ delete */
  function initDelete() {
    document.querySelectorAll('[data-delete-dataset]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        if (!opts) return;
        var ok = window.confirm('Delete “' + opts.label + '”?\n\nThis removes the uploaded CSV and every map, KML and table built from it. This cannot be undone.');
        if (!ok) return;
        try {
          await N.request('/api/datasets/' + encodeURIComponent(opts.datasetId), { method: 'DELETE' });
          try { sessionStorage.setItem('n1_toast', 'Deleted “' + opts.label + '”.'); } catch (e) { /* noop */ }
          window.location.href = '/';
        } catch (err) {
          N.toast(err.message, 'error');
        }
      });
    });
  }

  window.N1Year = { init: init };
})();
