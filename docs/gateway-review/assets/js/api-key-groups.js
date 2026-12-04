(() => {
  const body = by('grp-rows');
  const editable = () => (by('ry-demo-role') || {}).value === '平台管理员';
  function render() {
    body.replaceChildren();
    KEY_GROUPS.forEach(g => {
      const tr = body.insertRow();
      tr.insertCell().innerHTML = `<a class="ry-cellname" href="api-key-group-detail.html?id=${g.id}&mode=view">${g.name}</a>`;
      tr.insertCell().textContent = g.type;
      tr.insertCell().textContent = g.resources.join('、');
      tr.insertCell().textContent = g.base.toFixed(1) + '×';
      tr.insertCell().textContent = g.special.length ? g.special.map(x => `${x.res} ${x.ratio.toFixed(1)}×`).join('；') : '无';
      tr.insertCell().textContent = g.order;
      tr.insertCell().textContent = keyCountOfGroup(g.name);
      tr.insertCell().innerHTML = g.status === '启用' ? '<span class="ry-tag ry-tag--ok">启用</span>' : '<span class="ry-tag ry-tag--muted">停用</span>';
      tr.insertCell().innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-group-detail.html?id=${g.id}&mode=${editable() ? 'edit' : 'view'}">${editable() ? '编辑' : '详情'}</a>`;
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
