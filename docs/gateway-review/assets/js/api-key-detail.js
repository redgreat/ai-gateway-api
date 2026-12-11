(() => {
  const q = new URLSearchParams(location.search);
  const id = q.get('id') || 'new';
  const isNew = id === 'new';
  const key = isNew ? null : API_KEYS.find(k => k.id === id);
  const mode = isNew ? 'edit' : (q.get('mode') || 'view');
  const $ = x => document.getElementById(x);
  const role = ($('ry-demo-role') || {}).value;
  const canEdit = role !== '审计员' && mode === 'edit';

  $('kd-h1').textContent = isNew ? '新增 Key' : 'Key 详情';
  $('kd-title').textContent = isNew ? '新增 Key' : key.name;
  $('kd-crumb').textContent = isNew ? '新增 Key' : key.name;
  $('kd-mode').textContent = canEdit ? '编辑' : '只读';
  $('k-name').value = key ? key.name : '';
  $('k-ip').value = key ? key.ip : '';
  $('k-status').value = key ? key.status : '启用';

  const typeSel = $('k-type');
  typeSel.add(new Option('模型', '模型'));
  typeSel.add(new Option('内部服务', '内部服务'));
  let savedType = key ? key.type : (q.get('type') || '模型');
  if (savedType === '对外服务') savedType = '内部服务';
  if (savedType && ![...typeSel.options].some(o => o.value === savedType)) typeSel.add(new Option(savedType, savedType));
  typeSel.value = savedType;
  const custSel = $('k-customer');
  const savedCustomer = key ? (key.customer || (key.owner && key.owner.kind === '外部客户' ? key.owner.name : '')) : '';
  if (savedCustomer && [...custSel.options].some((o) => o.value === savedCustomer)) custSel.value = savedCustomer;

  const modeSel = $('k-expiry-mode');
  const dateInput = $('k-expiry');
  const infinite = key ? (key.expiry === '无限期' || !key.expiry) : false;
  modeSel.value = infinite ? '无限期' : '到期日';
  dateInput.value = infinite ? '' : (key ? key.expiry : '2027-06-30');
  function syncExpiry() { dateInput.hidden = modeSel.value === '无限期'; }
  modeSel.addEventListener('change', syncExpiry);
  syncExpiry();

  function refreshScope() {
    $('k-scope').textContent = typeSel.value === '模型'
      ? '给模型调用用。本页不勾选具体模型，也不分配权限。'
      : '给内部服务用。本页不分配权限。MCP 的认证和权限以后在 MCP 服务里再定。';
  }
  typeSel.addEventListener('change', refreshScope);
  refreshScope();

  ['k-name', 'k-type', 'k-customer', 'k-expiry-mode', 'k-expiry', 'k-ip', 'k-status'].forEach(x => { $(x).disabled = !canEdit; });
  if (key) typeSel.disabled = true;
  $('k-save').hidden = !canEdit;

  $('k-save').addEventListener('click', () => {
    const out = $('k-output');
    const name = $('k-name').value.trim();
    if (!name) { out.textContent = '保存被拒绝：名称必填。'; return; }
    if (!typeSel.value) { out.textContent = '保存被拒绝：请选择类型。'; return; }
    if (modeSel.value === '到期日' && !dateInput.value) { out.textContent = '保存被拒绝：请填写到期日，或改为无限期。'; return; }
    const data = {
      name, type: typeSel.value,
      expiry: modeSel.value === '无限期' ? '无限期' : dateInput.value,
      customer: $('k-customer').value, ip: $('k-ip').value.trim(), status: $('k-status').value,
      group: '', individual: [], rpm: '', tpm: ''
    };
    if (key) Object.assign(key, data);
    else API_KEYS.push({ id: 'k' + (Math.max(0, ...API_KEYS.map(k => Number(k.id.slice(1)))) + 1), fp: 'gw_••••' + Math.random().toString(36).slice(2, 5).toUpperCase(), used: '¥0.00', ...data });
    saveKeys();
    location.href = 'keys.html';
  });
})();
