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
  const attDialog = document.getElementById('att-dialog');
  const attList = document.getElementById('att-list');
  const attOutput = attDialog ? attDialog.querySelector('output') : null;
  const detailAttachments = document.getElementById('d-attachments');
  const text = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value; };
  const num = (n) => Number(n || 0).toLocaleString('zh-CN');
  const dur = (ms) => {
    const n = Number(ms || 0);
    return n >= 1000 ? (n / 1000).toFixed(2) + ' s' : n + ' ms';
  };
  const sizeText = (bytes) => {
    const n = Number(bytes || 0);
    if (!n) return '大小未知';
    if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(2) + ' MB';
    if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
    return n + ' B';
  };
  const parseAttachments = (row) => {
    try {
      const value = JSON.parse(row.dataset.attachments || '[]');
      return Array.isArray(value) ? value : [];
    } catch {
      return [];
    }
  };

  function renderAttachments(container, list) {
    if (!container) return;
    container.replaceChildren();
    if (!list.length) {
      const li = document.createElement('li');
      const label = document.createElement('span');
      label.textContent = '附件';
      const body = document.createElement('b');
      body.className = 'ry-hint';
      body.textContent = '无（正文与附件内容不入日志）';
      li.append(label, body);
      container.append(li);
      return;
    }
    list.forEach((att) => {
      const li = document.createElement('li');
      const name = document.createElement('span');
      name.textContent = att.name || att.oss_key || '附件';
      const body = document.createElement('b');
      const meta = document.createElement('span');
      meta.className = 'ry-hint';
      meta.textContent = (att.type || att.content_type || '-') + ' · ' + sizeText(att.size ?? att.size_bytes);
      const code = document.createElement('code');
      code.textContent = att.oss_url || att.oss_key || '未归档到 OSS';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'ry-btn ry-btn--sm';
      button.style.marginLeft = '8px';
      button.textContent = att.oss_key || att.oss_url ? '下载' : '未归档';
      if (att.oss_key || att.oss_url) {
        button.dataset.demoSave = '已开始下载 ' + (att.name || '附件') + '（网关代理从 OSS 取回，沿用日志查看权限）';
      } else {
        button.disabled = true;
      }
      body.append(meta, document.createElement('br'), code, button);
      li.append(name, body);
      container.append(li);
    });
  }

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
    renderAttachments(detailAttachments, parseAttachments(row));
    detail.showModal();
  }

  function openAttachments(row) {
    if (!attDialog || !attList) return;
    renderAttachments(attList, parseAttachments(row));
    if (attOutput) attOutput.textContent = '';
    attDialog.showModal();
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
    const trigger = row.querySelector('[data-att-trigger]');
    if (trigger) {
      trigger.addEventListener('click', (event) => {
        event.stopPropagation();
        openAttachments(row);
      });
    }
  });
  document.getElementById('d-close').onclick = () => detail.close();
  const attClose = document.getElementById('att-close');
  if (attClose && attDialog) attClose.onclick = () => attDialog.close();
  apply();
})();
