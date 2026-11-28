(() => {
  const routeForm = document.getElementById('route-form');
  const modelForm = document.getElementById('model-form');
  const vendorForm = document.getElementById('vendor-form');
  const routeDialog = document.getElementById('route-dialog');
  const modelDialog = document.getElementById('model-dialog');
  const vendorDialog = document.getElementById('vendor-dialog');
  const modelTbody = document.querySelector('#panel-models table[data-detail] tbody');
  const vendorTbody = document.querySelector('#panel-vendors table[data-detail] tbody');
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
    modelForm.price.value = editing.cells[4].textContent.startsWith('¥') ? editing.cells[4].textContent : '';
    document.getElementById('model-dialog-title').textContent = '编辑模型 · ' + editing.cells[0].textContent;
    modelDialog.showModal();
  });

  document.getElementById('new-route').onclick = () => routeDialog.showModal();
  routeForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(routeForm));
    const tr = modelTbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td></td><td></td><td></td><td>继承网关默认</td><td><button type="button" class="key-open row-info">详情</button> <button type="button" class="key-secondary model-edit" data-demo-roles="平台管理员">编辑</button></td>';
    tr.cells[0].textContent = data.alias;
    tr.cells[1].textContent = data.deploy;
    tr.cells[2].textContent = data.caps;
    tr.cells[3].textContent = data.scope;
    tr.cells[4].textContent = data.price || '待定价';
    tr.dataset.note = `新登记别名 v1${data.hint ? '；' + data.hint : ''}；切线经「校验并发布」，能力不足的部署会被拒绝。`;
    bindEdit(tr.querySelector('.model-edit'));
    routeDialog.close();
    routeForm.reset();
  });

  document.querySelectorAll('.model-edit').forEach(bindEdit);
  modelForm.addEventListener('submit', event => {
    event.preventDefault();
    if (!editing) return;
    const data = Object.fromEntries(new FormData(modelForm));
    editing.cells[4].textContent = data.price || '待定价';
    editing.cells[5].textContent = limitText(data);
    editing.dataset.note = `已更新：定价 ${editing.cells[4].textContent}；网关限制 ${editing.cells[5].textContent}。自定义值优先于网关默认。`;
    modelDialog.close();
    editing = null;
  });

  document.getElementById('new-vendor').onclick = () => vendorDialog.showModal();
  vendorForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(vendorForm));
    const tr = vendorTbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td></td><td></td><td></td><td><span class="status-warn">● 待验证</span> · 冷却 30s</td><td></td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].textContent = data.name;
    tr.cells[1].textContent = '新接入 · ' + data.endpoint;
    tr.cells[2].textContent = data.proto;
    tr.cells[3].textContent = data.cred || '待绑定';
    tr.cells[4].textContent = data.caps;
    tr.cells[6].textContent = data.billing;
    tr.dataset.note = `端点 ${data.endpoint}；能力探测通过后才可作为发布目标。`;
    vendorDialog.close();
    vendorForm.reset();
  });
})();
