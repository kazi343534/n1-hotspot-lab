/* N1 Hotspot Lab — upload + live build progress */
(function () {
  'use strict';

  var N = window.N1;
  var opts = null;
  var files = [];
  var busy = false;

  function init(options) {
    opts = options || {};
    var dropzone = document.getElementById('dropzone');
    var input = document.getElementById('fileInput');
    var form = document.getElementById('uploadForm');
    var sampleBtn = document.getElementById('sampleBtn');
    if (!dropzone || !form) return;

    dropzone.addEventListener('click', function () { input.click(); });
    dropzone.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); input.click(); }
    });
    input.addEventListener('change', function () { addFiles(input.files); input.value = ''; });

    ['dragenter', 'dragover'].forEach(function (eventName) {
      dropzone.addEventListener(eventName, function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        dropzone.classList.add('is-drag');
      });
    });
    ['dragleave', 'drop'].forEach(function (eventName) {
      dropzone.addEventListener(eventName, function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        dropzone.classList.remove('is-drag');
      });
    });
    dropzone.addEventListener('drop', function (ev) {
      if (ev.dataTransfer && ev.dataTransfer.files) addFiles(ev.dataTransfer.files);
    });

    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (busy) return;
      if (!files.length) {
        N.toast('Choose at least one CSV file first.', 'error');
        return;
      }
      var fd = new FormData(form);
      fd.delete('files');
      files.forEach(function (file) { fd.append('files', file, file.name); });
      startRequest(fd, 'Uploading ' + files.length + (files.length === 1 ? ' file' : ' files'));
    });

    if (sampleBtn) {
      sampleBtn.addEventListener('click', async function () {
        if (busy) return;
        sampleBtn.disabled = true;
        showProgress();
        setProgress({ pct: 2, title: 'Starting the sample build', message: 'Copying the bundled 2015–2016 crash file…' });
        try {
          var res = await N.startSample('quick');
          monitor(res.job.id);
        } catch (err) {
          sampleBtn.disabled = false;
          N.toast(err.message, 'error');
          setErrorState(err.message);
        }
      });
    }

    var jobId = new URLSearchParams(window.location.search).get('job');
    if (jobId) {
      showProgress();
      setProgress({ pct: 2, title: 'Resuming build', message: 'Checking the build queue…' });
      monitor(jobId);
    }
  }

  function addFiles(fileList) {
    var rejected = 0;
    Array.prototype.forEach.call(fileList, function (file) {
      if (!/\.(csv|txt)$/i.test(file.name)) { rejected += 1; return; }
      var key = file.name + '|' + file.size + '|' + (file.lastModified || 0);
      var exists = files.some(function (f) { return (f.name + '|' + f.size + '|' + (f.lastModified || 0)) === key; });
      if (!exists) files.push(file);
    });
    if (rejected) N.toast(rejected + ' file' + (rejected > 1 ? 's were' : ' was') + ' skipped — only .csv and .txt are accepted.', 'error');
    renderFiles();
  }

  function renderFiles() {
    var list = document.getElementById('fileList');
    var labelField = document.getElementById('labelField');
    if (labelField) labelField.hidden = files.length !== 1;
    if (!list) return;
    if (!files.length) { list.hidden = true; list.innerHTML = ''; return; }
    list.hidden = false;
    list.innerHTML = files.map(function (file, index) {
      return '<div class="file-item">' +
        '<span class="file-type">CSV</span>' +
        '<div><strong>' + N.escapeHtml(file.name) + '</strong><span>' + formatSize(file.size) + '</span></div>' +
        '<button type="button" data-remove="' + index + '" title="Remove" aria-label="Remove ' + N.escapeHtml(file.name) + '">✕</button>' +
        '</div>';
    }).join('');
    list.querySelectorAll('[data-remove]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        files.splice(Number(btn.getAttribute('data-remove')), 1);
        renderFiles();
      });
    });
  }

  function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
  }

  /* ------------------------------------------------------------------ progress */
  function showProgress() {
    var card = document.getElementById('progress');
    if (!card) return;
    card.hidden = false;
    setTimeout(function () { card.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 80);
  }

  function setProgress(job) {
    var pct = Math.max(0, Math.min(100, Number(job.pct) || 0));
    document.getElementById('progressBar').style.width = pct + '%';
    document.getElementById('progressPct').textContent = Math.round(pct) + '%';
    if (job.title) document.getElementById('progressTitle').textContent = job.title;
    if (job.message) document.getElementById('progressMessage').textContent = job.message;
    if (job.pct === undefined) {
      document.getElementById('progressPct').textContent = '—';
    }
    if (job.current !== undefined) document.getElementById('progressCurrent').textContent = job.current || '—';
    if (job.completed !== undefined) document.getElementById('progressCompleted').textContent = job.completed || '';
  }

  function monitor(jobId) {
    busy = true;
    setBusy(true);
    var bar = document.getElementById('progressBar');
    var pct = document.getElementById('progressPct');
    N.pollJob(jobId, function (job) {
      var value = Number(job.pct) || 0;
      bar.style.width = value + '%';
      pct.textContent = Math.round(value) + '%';
      document.getElementById('progressEyebrow').textContent =
        job.status === 'done' ? 'Build complete' : (job.status === 'queued' ? 'Waiting in the queue' : 'Agent running');
      document.getElementById('progressTitle').textContent =
        job.status === 'done' ? 'Your maps are ready' :
        job.status === 'partial' ? 'Finished with some errors' :
        job.status === 'error' ? 'The build hit a problem' : 'Building hotspots';
      document.getElementById('progressMessage').textContent = job.message || 'Working…';
      document.getElementById('progressCurrent').textContent = job.current_label ? ('Current: ' + job.current_label) : '—';
      document.getElementById('progressCompleted').textContent = (job.completed || 0) + ' / ' + (job.total || 0) + ' builds';
      renderResults(job);
    }).then(function (job) {
      var value = Number(job.pct) || 100;
      bar.style.width = value + '%';
      pct.textContent = Math.round(value) + '%';
      document.getElementById('progressEyebrow').textContent = job.status === 'done' ? 'Build complete' : 'Build finished';
      document.getElementById('progressTitle').textContent =
        job.status === 'done' ? 'Your maps are ready' :
        job.status === 'partial' ? 'Finished with some errors' : 'The build hit a problem';
      document.getElementById('progressMessage').textContent = job.message || '';
      document.getElementById('progressCompleted').textContent = (job.completed || 0) + ' / ' + (job.total || 0) + ' builds';
      renderResults(job, true);
      busy = false;
      setBusy(false);
      var sampleBtn = document.getElementById('sampleBtn');
      if (sampleBtn) sampleBtn.disabled = false;
      if (job.status === 'done') N.toast('All builds complete.');
      else if (job.status === 'error') N.toast('The build did not complete.', 'error');
      else N.toast('Finished with some errors — check the list below.', 'error');
      try {
        var url = new URL(window.location.href);
        url.searchParams.set('job', job.id);
        history.replaceState(null, '', url.toString());
      } catch (e) { /* noop */ }
    }).catch(function (err) {
      N.toast(err.message, 'error');
      setErrorState(err.message);
      busy = false;
      setBusy(false);
    });
  }

  function renderResults(job, final) {
    var wrap = document.getElementById('jobResults');
    if (!wrap) return;
    var results = job.results || [];
    var html = results.map(function (r) {
      if (r.ok) {
        return '<div class="job-result"><span class="status-dot"></span><div class="job-result-copy">' +
          '<strong>' + N.escapeHtml(r.label) + '</strong>' +
          '<span>' + N.num(r.crashes) + ' crashes · ' + N.num(r.hotspots) + ' hotspots mapped</span></div>' +
          '<a href="/year/' + encodeURIComponent(r.dataset_id) + '">Open year →</a></div>';
      }
      return '<div class="job-result is-error"><span class="status-dot"></span><div class="job-result-copy">' +
        '<strong>' + N.escapeHtml(r.label || 'Build') + '</strong>' +
        '<span>' + N.escapeHtml(r.error || 'Build failed') + '</span></div></div>';
    }).join('');
    if (final && job.status !== 'error' && results.some(function (r) { return r.ok; })) {
      html += '<div class="job-result"><span class="status-dot"></span><div class="job-result-copy"><strong>Done</strong><span>Every build above is available in the archive.</span></div><a href="/">Open overview →</a></div>';
    }
    wrap.innerHTML = html;
  }

  function setErrorState(message) {
    document.getElementById('progressEyebrow').textContent = 'Build failed';
    document.getElementById('progressTitle').textContent = 'The build hit a problem';
    document.getElementById('progressMessage').textContent = message;
    document.getElementById('progressBar').style.width = '100%';
    document.getElementById('progressBar').style.background = '#a53228';
    document.getElementById('progressPct').textContent = '!';
  }

  function setBusy(value) {
    var btn = document.getElementById('buildBtn');
    if (!btn) return;
    btn.disabled = value;
    btn.innerHTML = value
      ? 'Building… <span class="spinner spinner-xs" style="border-color:rgba(255,255,255,.4);border-top-color:#fff"></span>'
      : 'Build hotspots <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h9m0 0L8.5 4.5M12 8l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  }

  function startRequest(formData, title) {
    busy = true;
    setBusy(true);
    showProgress();
    setProgress({ pct: 3, title: title, message: 'Sending the CSV to the build agent…' });
    document.getElementById('progressBar').style.background = '';
    document.getElementById('jobResults').innerHTML = '';

    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/upload');
    xhr.responseType = 'json';
    xhr.upload.onprogress = function (ev) {
      if (!ev.lengthComputable) return;
      var pct = 3 + (ev.loaded / ev.total) * 17;
      document.getElementById('progressBar').style.width = pct + '%';
      document.getElementById('progressPct').textContent = Math.round(pct) + '%';
      document.getElementById('progressMessage').textContent = 'Uploading… ' + Math.round((ev.loaded / ev.total) * 100) + '%';
    };
    xhr.upload.onload = function () {
      document.getElementById('progressTitle').textContent = 'Running the hotspot agent';
      document.getElementById('progressMessage').textContent = 'Upload complete. Cleaning rows and finding hotspots…';
      document.getElementById('progressBar').style.width = '22%';
      document.getElementById('progressPct').textContent = '22%';
    };
    xhr.onload = function () {
      var data = xhr.response;
      if (!data) {
        try { data = JSON.parse(xhr.responseText); } catch (e) { data = null; }
      }
      if (xhr.status >= 200 && xhr.status < 300 && data && data.job) {
        try {
          var url = new URL(window.location.href);
          url.searchParams.set('job', data.job.id);
          history.replaceState(null, '', url.toString());
        } catch (e) { /* noop */ }
        monitor(data.job.id);
      } else {
        var message = (data && data.error) || ('Upload failed (HTTP ' + xhr.status + ').');
        setErrorState(message);
        N.toast(message, 'error');
        busy = false;
        setBusy(false);
      }
    };
    xhr.onerror = function () {
      setErrorState('Could not reach the server. Check the service logs and try again.');
      N.toast('Could not reach the server.', 'error');
      busy = false;
      setBusy(false);
    };
    xhr.send(formData);
  }

  window.N1Upload = { init: init };
})();
