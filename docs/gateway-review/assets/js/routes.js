(() => {
  const routeForm = document.getElementById('route-form');
  const modelForm = document.getElementById('model-form');
  const routeDialog = document.getElementById('route-dialog');
  const modelDialog = document.getElementById('model-dialog');
  const modelTbody = document.querySelector('table[data-detail="模型详情"] tbody');
  let editing = null;

  const limitText = data => {
    const parts = [];
    if (data.rpm) parts.push('RPM ' + Number(data.rpm).toLocaleString('en-US'));
    if (data.tpm) parts.push('TPM ' + Number(data.tpm).toLocaleString('en-US'));
    if (data.maxout) parts.push('输出 ' + Number(data.maxout).toLocaleString('en-US'));
    return parts.length ? parts.join(' · ') + ' · 自定义' : '继承网关默认';
  };
  const bindEdit = button => button.addEventListener('click', () => {
    editing = button.closest('tr');
    modelForm.reset();
    const priceCell = editing.cells[4].textContent;
    modelForm.price.value = priceCell.startsWith('¥') ? priceCell : '';
    document.getElementById('model-dialog-title').textContent = '编辑模型 · ' + editing.cells[0].textContent;
    modelDialog.showModal();
  });

  const newRouteBtn = document.getElementById('new-route');
  if (newRouteBtn) newRouteBtn.onclick = () => routeDialog.showModal();

  if (routeForm) routeForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(routeForm));
    const tr = modelTbody.insertRow();
    tr.innerHTML = '<td class="ry-cellname"></td><td></td><td></td><td></td><td></td><td>继承网关默认</td><td><button type="button" class="ry-btn ry-btn--sm key-open row-info">详情</button> <button type="button" class="ry-btn ry-btn--sm ry-btn--ghost model-edit" data-demo-roles="平台管理员">编辑</button></td>';
    tr.cells[0].textContent = data.alias;
    tr.cells[1].innerHTML = '<span class="ry-tag">' + data.deploy + '</span>';
    tr.cells[2].textContent = data.caps;
    tr.cells[3].textContent = data.scope;
    tr.cells[4].textContent = data.price || '待定价';
    bindEdit(tr.querySelector('.model-edit'));
    routeDialog.close();
    routeForm.reset();
  });

  document.querySelectorAll('.model-edit').forEach(bindEdit);
  if (modelForm) modelForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!editing) return;
    const data = Object.fromEntries(new FormData(modelForm));
    editing.cells[4].textContent = data.price || '待定价';
    editing.cells[5].textContent = limitText(data);
    modelDialog.close();
    editing = null;
  });

  document.querySelectorAll('.chain-edit').forEach(btn => btn.addEventListener('click', () => {
    const alias = btn.dataset.alias;
    document.getElementById('chain-dialog-title').textContent = '编辑候选链 · ' + alias;
    document.getElementById('chain-dialog').showModal();
  }));
})();
