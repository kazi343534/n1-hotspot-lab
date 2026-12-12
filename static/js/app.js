/* N1 Hotspot Lab — shared UI helpers and charts */
window.N1 = (function () {
  'use strict';

  var COLORS = {
    ink: '#12211e',
    muted: '#6f7a74',
    line: '#e1dacb',
    accent: '#e2542c',
    accentSoft: 'rgba(226, 84, 44, .16)',
    teal: '#146b5e',
    tealSoft: 'rgba(20, 107, 94, .15)',
    gold: '#d9a441',
    paper: '#f4f1e8'
  };

  function escapeHtml(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function num(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
    return Number(value).toLocaleString('en-US');
  }

  function fmtDate(value) {
    if (!value) return '—';
    var raw = String(value).slice(0, 10);
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
    if (!m) return escapeHtml(value);
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    if (Number.isNaN(d.getTime())) return escapeHtml(raw);
    return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
  }

  var toastTimer = null;
  function toast(message, type) {
    var el = document.getElementById('toast');
    if (!el) return;
    el.textContent = message;
    el.className = 'toast show' + (type === 'error' ? ' is-error' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast'; }, 3600);
  }

  async function request(url, options) {
    var response = await fetch(url, options);
    var data = null;
    try { data = await response.json(); } catch (e) { /* non-JSON */ }
    if (!response.ok) {
      throw new Error((data && data.error) || ('Request failed (' + response.status + ')'));
    }
    return data;
  }

  function startSample(sample, years) {
    return request('/api/sample', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sample: sample || 'quick', years: years || [] })
    });
  }

  async function pollJob(jobId, onUpdate, interval) {
    var delay = interval || 900;
    for (;;) {
      var job = await request('/api/jobs/' + encodeURIComponent(jobId));
      if (onUpdate) onUpdate(job);
      if (job.status === 'done' || job.status === 'partial' || job.status === 'error') return job;
      await new Promise(function (resolve) { setTimeout(resolve, delay); });
    }
  }

  function chartAvailable(canvas) {
    if (window.Chart) return true;
    var wrap = canvas && canvas.parentElement;
    if (wrap) {
      wrap.innerHTML = '<p class="muted" style="display:grid;place-items:center;height:100%;font-size:12px;text-align:center;padding:20px">Charts need an internet connection once to load Chart.js.<br>The maps and tables still work.</p>';
    }
    return false;
  }

  function baseChartOptions(dualAxis) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: 'rgba(18,33,30,.94)',
          titleFont: { family: 'Inter', size: 11, weight: '600' },
          bodyFont: { family: 'Inter', size: 11 },
          padding: 10,
          cornerRadius: 8,
          boxPadding: 4,
          displayColors: true
        }
      },
      scales: {
        x: {
          grid: { display: false },
          border: { color: COLORS.line },
          ticks: { color: COLORS.muted, font: { family: 'Inter', size: 10.5 }, maxRotation: 0, autoSkipPadding: 12 }
        },
        y: {
          beginAtZero: true,
          position: 'left',
          grid: { color: 'rgba(111,122,116,.13)', drawTicks: false },
          border: { display: false },
          ticks: { color: COLORS.muted, font: { family: 'Inter', size: 10 }, padding: 6, precision: 0 }
        },
        y1: {
          display: !!dualAxis,
          beginAtZero: true,
          position: 'right',
          grid: { display: false },
          border: { display: false },
          ticks: { color: COLORS.muted, font: { family: 'Inter', size: 10 }, padding: 6, precision: 0 }
        }
      }
    };
  }

  function overview(canvas, data) {
    if (!chartAvailable(canvas)) return null;
    var ctx = canvas.getContext('2d');
    return new Chart(ctx, {
      type: 'bar',
      data: {
        labels: data.labels,
        datasets: [
          {
            label: 'Crashes',
            data: data.crashes,
            backgroundColor: COLORS.accent,
            borderRadius: 5,
            borderSkipped: false,
            barPercentage: .58,
            categoryPercentage: .72,
            yAxisID: 'y',
            order: 2
          },
          {
            label: 'Deaths',
            data: data.deaths,
            type: 'line',
            borderColor: COLORS.teal,
            backgroundColor: COLORS.teal,
            borderWidth: 2.2,
            pointRadius: 3.5,
            pointHoverRadius: 5,
            pointBackgroundColor: '#fff',
            pointBorderWidth: 2,
            tension: .32,
            yAxisID: 'y1',
            order: 0
          },
          {
            label: 'Injuries',
            data: data.injuries,
            type: 'line',
            borderColor: COLORS.gold,
            backgroundColor: COLORS.gold,
            borderWidth: 1.8,
            borderDash: [4, 4],
            pointRadius: 2.5,
            pointHoverRadius: 4,
            pointBackgroundColor: '#fff',
            pointBorderWidth: 1.5,
            tension: .3,
            yAxisID: 'y1',
            order: 1
          }
        ]
      },
      options: baseChartOptions(true)
    });
  }

  function updateStoreBanner(store) {
    var banner = document.getElementById('storeBanner');
    if (!banner) return;
    banner.className = 'store-banner store-' + store.state;
    banner.setAttribute('data-state', store.state);
    var text = document.getElementById('storeBannerText');
    if (text) text.textContent = store.message || '';
    var retry = document.getElementById('storeRetry');
    if (store.state === 'error' && store.can_write && !retry) {
      retry = document.createElement('button');
      retry.type = 'button';
      retry.id = 'storeRetry';
      retry.className = 'store-banner-action';
      retry.textContent = 'Retry save';
      banner.appendChild(retry);
      bindStoreRetry(retry);
    } else if (retry && store.state !== 'error') {
      retry.remove();
    }
    if (store.state === 'idle') {
      setTimeout(function () { if (banner.parentNode) banner.style.display = 'none'; }, 1800);
    }
  }

  function bindStoreRetry(button) {
    button.addEventListener('click', async function () {
      button.disabled = true;
      button.textContent = 'Retrying…';
      try {
        await request('/api/store/retry', { method: 'POST' });
        watchStoreSave();
      } catch (err) {
        button.disabled = false;
        button.textContent = 'Retry save';
        toast(err.message, 'error');
      }
    });
  }

  function watchStoreSave() {
    var timer = setInterval(async function () {
      try {
        var store = await request('/api/store');
        updateStoreBanner(store);
        if (!store.saving && store.state !== 'restoring') clearInterval(timer);
      } catch (err) { /* transient network error */ }
    }, 1800);
  }

  function initStoreBanner() {
    var banner = document.getElementById('storeBanner');
    if (!banner) return;
    var retry = document.getElementById('storeRetry');
    if (retry) bindStoreRetry(retry);
    var state = banner.getAttribute('data-state');
    if (state === 'restoring') {
      var timer = setInterval(async function () {
        try {
          var store = await request('/api/store');
          if (!store.restoring) {
            clearInterval(timer);
            window.location.reload();
          } else {
            updateStoreBanner(store);
          }
        } catch (err) { /* wait for the network */ }
      }, 2000);
    } else if (state === 'saving') {
      watchStoreSave();
    }
  }

  awaitReady(function () {
    // Toasts queued from a previous page (for example after deleting a year).
    try {
      var queued = sessionStorage.getItem('n1_toast');
      if (queued) {
        sessionStorage.removeItem('n1_toast');
        toast(queued);
      }
    } catch (e) { /* private mode */ }
    initStoreBanner();
  });

  function awaitReady(callback) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', callback);
    } else {
      callback();
    }
  }

  if (window.Chart) {
    Chart.defaults.font.family = "'Inter', -apple-system, BlinkMacSystemFont, sans-serif";
    Chart.defaults.color = COLORS.muted;
    Chart.defaults.borderColor = COLORS.line;
  }

  return {
    colors: COLORS,
    escapeHtml: escapeHtml,
    num: num,
    fmtDate: fmtDate,
    toast: toast,
    request: request,
    startSample: startSample,
    pollJob: pollJob,
    chartAvailable: chartAvailable,
    baseChartOptions: baseChartOptions,
    charts: { overview: overview }
  };
})();
