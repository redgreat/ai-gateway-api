(() => {
  const rows = [...document.querySelectorAll('#usage-rows tr')];
  const empty = document.getElementById('usage-empty');
  const fields = {
    system: document.getElementById('u-system'),
    person: document.getElementById('u-person'),
    status: document.getElementById('u-status'),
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
    rows.forEach((row) => {
      const t = new Date(row.dataset.time).getTime();
      const match = (!fields.system.value || row.dataset.system === fields.system.value) &&
        (!fields.person.value || row.dataset.person === fields.person.value) &&
        (!fields.status.value || row.dataset.status === fields.status.value) &&
        (!from || t >= from) &&
        (!to || t <= to) &&
        (!kw || (row.dataset.search || '').toLowerCase().includes(kw));
      row.hidden = !match;
      if (match) shown += 1;
    });
    if (empty) empty.hidden = shown !== 0;
  }

  function openRow(row) {
    text('d-system', row.dataset.system);
    text('d-title', row.dataset.trace || '模型调用');
    text('d-person', row.dataset.person);
    text('d-model', row.dataset.model);
    text('d-status', row.dataset.status);
    text('d-trace', row.dataset.trace);
    text('d-first', row.dataset.first);
    text('d-ms', dur(row.dataset.ms));
    text('d-tries', row.dataset.tries);
    text('d-token', num(Number(row.dataset.in || 0) + Number(row.dataset.out || 0)) + '（入 ' + num(row.dataset.in) + ' / 出 ' + num(row.dataset.out) + '）');
    text('d-cost', row.dataset.cost);
    text('d-verdict', row.dataset.verdict);
    detail.showModal();
  }

  document.getElementById('u-query').onclick = apply;
  document.getElementById('u-reset').onclick = () => {
    Object.values(fields).forEach((el) => { if (el) el.value = ''; });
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
