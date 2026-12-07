(() => {
  const rows = [...document.querySelectorAll('#usage-rows tr')];
  const empty = document.getElementById('usage-empty');
  const fields = {
    system: document.getElementById('u-system'),
    person: document.getElementById('u-person'),
    cap: document.getElementById('u-cap'),
    status: document.getElementById('u-status'),
    review: document.getElementById('u-review'),
    from: document.getElementById('u-from'),
    to: document.getElementById('u-to'),
    kw: document.getElementById('u-kw')
  };
  const detail = document.getElementById('usage-detail');
  const text = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value; };
  const num = (n) => Number(n || 0).toLocaleString('zh-CN');
  const dur = (ms) => {
    const n = Number(ms || 0);
    return n >= 1000 ? (n / 1000).toFixed(2) + ' s' : n + ' ms';
  };

  function apply() {
    const kw = fields.kw.value.trim().toLowerCase();
    const from = fields.from.value ? new Date(fields.from.value).getTime() : 0;
    const to = fields.to.value ? new Date(fields.to.value).getTime() : 0;
    let shown = 0;
    let ok = 0;
    let bad = 0;
    let ms = 0;
    let tokens = 0;
    let pending = 0;
    rows.forEach((row) => {
      const t = new Date(row.dataset.time).getTime();
      const match = (!fields.system.value || row.dataset.system === fields.system.value) &&
        (!fields.person.value || row.dataset.person === fields.person.value) &&
        (!fields.cap.value.trim() || row.dataset.cap.includes(fields.cap.value.trim())) &&
        (!fields.status.value || row.dataset.status === fields.status.value) &&
        (!fields.review.value || row.dataset.review === fields.review.value) &&
        (!from || t >= from) &&
        (!to || t <= to) &&
        (!kw || (row.dataset.search || '').toLowerCase().includes(kw));
      row.hidden = !match;
      if (!match) return;
      shown += 1;
      if (row.dataset.status === '成功') ok += 1;
      if (row.dataset.status === '失败') bad += 1;
      ms += Number(row.dataset.ms || 0);
      tokens += Number(row.dataset.in || 0) + Number(row.dataset.out || 0);
      if (row.dataset.review === 'pending') pending += 1;
    });
    text('sum-total', num(shown));
    text('sum-sf', num(ok) + ' / ' + num(bad));
    text('sum-avg', shown ? dur(Math.round(ms / shown)) : '0 s');
    text('sum-token', num(tokens));
    text('sum-review', num(pending));
    if (empty) empty.hidden = shown !== 0;
  }

  function openRow(row) {
    text('d-system', row.dataset.system);
    text('d-title', row.querySelector('.ry-cellname')?.textContent || '模型调用');
    text('d-person', row.dataset.person);
    text('d-cap', row.dataset.cap);
    text('d-model', row.dataset.model);
    text('d-status', row.dataset.status);
    text('d-trace', row.dataset.trace);
    text('d-run', row.dataset.run);
    text('d-idem', row.dataset.idem);
    text('d-review', row.dataset.review === 'done' ? '意图正确 · 流转正确' : '待评价');
    text('d-request', row.dataset.request);
    text('d-response', row.dataset.response);
    text('d-timeline', row.dataset.timeline);
    detail.showModal();
  }

  document.getElementById('u-query').onclick = apply;
  document.getElementById('u-reset').onclick = () => {
    Object.values(fields).forEach((el) => { el.value = ''; });
    apply();
  };
  fields.kw.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') apply();
  });
  rows.forEach((row) => {
    row.style.cursor = 'pointer';
    row.addEventListener('click', () => openRow(row));
  });
  document.getElementById('d-close').onclick = () => detail.close();
  apply();
})();
