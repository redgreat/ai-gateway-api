(() => {
  const body = by('api-rows');
  const editable = () => (by('ry-demo-role') || {}).value === '平台管理员';
  function render() {
    body.replaceChildren();
    APIS.forEach(a => {
      const rules = ROUTE_RULES.filter(r => r.level === 'API' && r.target === a.name).length;
      const tr = body.insertRow();
      tr.insertCell().innerHTML = `<a class="ry-cellname" href="api-detail.html?name=${encodeURIComponent(a.name)}&mode=view">${a.name}</a>`;
      tr.insertCell().textContent = a.kind;
      tr.insertCell().textContent = a.service;
      tr.insertCell().textContent = a.billing;
      tr.insertCell().textContent = a.price;
      tr.insertCell().textContent = a.keys;
      tr.insertCell().textContent = rules ? `${rules} 条` : '未设置（继承网关默认）';
      tr.insertCell().innerHTML = a.status === '已发布' ? '<span class="ry-tag ry-tag--ok">已发布</span>' : `<span class="ry-tag ry-tag--warn">${a.status}</span>`;
      tr.insertCell().innerHTML = `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-detail.html?name=${encodeURIComponent(a.name)}&mode=${editable() ? 'edit' : 'view'}">${editable() ? '编辑' : '详情'}</a>`;
    });
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
