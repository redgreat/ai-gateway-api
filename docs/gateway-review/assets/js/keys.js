(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ownerText = o => `${o.kind} · ${o.name}`;
  function render() {
    document.querySelectorAll('[data-type]').forEach(section => {
      const body = section.querySelector('.key-rows');
      body.replaceChildren();
      API_KEYS.filter(k => k.type === section.dataset.type).forEach(k => {
        const g = keyGroupByName(k.group);
        const ratio = g ? g.base.toFixed(1) + '×' + (g.special.length ? '（含 ' + g.special.length + ' 条特殊倍率）' : '') : '—';
        const tr = body.insertRow();
        tr.innerHTML =
          `<td class="ry-cellname">${esc(k.name)}<br><small class="ry-hint">${esc(k.fp)}</small></td>` +
          `<td>${esc(ownerText(k.owner))}</td><td>${esc(k.group)}</td><td>${esc(ratio)}</td>` +
          `<td>${k.budget ? '¥' + Number(k.budget).toLocaleString('en-US') : '不设'} / ${esc(k.used)}</td>` +
          `<td>${esc(k.expiry)}</td><td><span class="ry-tag ry-tag--ok">${esc(k.status)}</span></td>` +
          `<td><a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=view">详情</a> ` +
          `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=edit" data-demo-roles="平台管理员,应用负责人">编辑</a></td>`;
      });
      if (!body.rows.length) body.innerHTML = '<tr><td colspan="8" class="ry-hint">暂无该类型的 Key。</td></tr>';
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
