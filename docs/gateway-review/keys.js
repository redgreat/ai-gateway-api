(() => {
  const editor = document.getElementById('key-editor');
  const permissions = document.getElementById('key-permissions');
  const constraints = document.getElementById('key-constraints');
  const checkboxes = [...permissions.querySelectorAll('input[type="checkbox"]')];
  const fields = {
    modelBudget: document.getElementById('key-model-budget'),
    serviceBudget: document.getElementById('key-service-budget'),
    costBudget: document.getElementById('key-cost-budget'),
    rpm: document.getElementById('key-rpm'),
    expiry: document.getElementById('key-expiry'),
    ip: document.getElementById('key-ip')
  };
  const result = document.getElementById('key-result');
  const save = document.getElementById('key-save');
  const role = () => document.getElementById('demo-role').value;
  const canEdit = () => role() === '平台管理员' || role() === '应用负责人';
  const examples = {
    crm: {
      title: 'CRM 应用 · gw_••••A12',
      subtitle: '内部应用 · 服务销售免费 · 成本仍受预算控制',
      allowed: ['chat', 'vision', 'db', 'skill'],
      selected: ['chat', 'db', 'skill'],
      modelBudget: '500', serviceBudget: '', costBudget: '300', rpm: '60', expiry: '', ip: ''
    },
    external: {
      title: '示例科技 · gw_••••B34',
      subtitle: '外部应用 · 付费调用同时受 Key 预算和客户余额限制',
      allowed: ['chat', 'vision', 'qcc'],
      selected: ['chat', 'qcc'],
      modelBudget: '120', serviceBudget: '200', costBudget: '300', rpm: '60', expiry: '', ip: ''
    }
  };
  let current = null;
  function closeEditor() {
    editor.hidden = true;
    current = null;
  }
  function updateButtons() {
    document.querySelectorAll('.key-open').forEach(button => {
      button.textContent = canEdit() ? '配置权限' : '查看权限';
    });
  }
  function openEditor(key) {
    if (!examples[key] || (role() === '应用负责人' && key !== 'crm')) return;
    current = key;
    const data = examples[key];
    editor.hidden = false;
    document.getElementById('key-editor-title').textContent = data.title;
    document.getElementById('key-editor-subtitle').textContent = data.subtitle;
    permissions.disabled = !canEdit();
    constraints.disabled = !canEdit();
    checkboxes.forEach(input => {
      input.checked = data.selected.includes(input.value);
      input.disabled = !data.allowed.includes(input.value);
      input.parentElement.title = input.disabled ? '超出应用已授权范围' : '';
    });
    Object.keys(fields).forEach(name => { fields[name].value = data[name]; });
    fields.serviceBudget.disabled = key === 'crm';
    document.getElementById('key-service-note').textContent = key === 'crm' ? '内部服务免费，不消耗销售预算。' : '还需同时满足客户钱包余额。';
    save.hidden = !canEdit();
    result.textContent = canEdit() ? '选择能力并保存后，可试算 Key 本身的权限。' : '只读预览；可试算已保存的 Key 权限。';
    editor.scrollIntoView({ block: 'nearest' });
  }
  function updateSummary(key) {
    const selected = examples[key].selected;
    const count = values => values.filter(value => selected.includes(value)).length;
    document.getElementById('scope-' + key).textContent =
      `模型 ${count(['chat', 'vision'])} · MCP ${count(['db', 'qcc'])} · 技能 ${count(['skill'])}`;
  }
  document.querySelectorAll('.key-open').forEach(button => {
    button.addEventListener('click', () => openEditor(button.dataset.key));
  });
  document.getElementById('key-close').addEventListener('click', closeEditor);
  save.addEventListener('click', () => {
    if (!current || !canEdit()) return;
    const invalid = Object.values(fields).find(input => !input.disabled && !input.checkValidity());
    if (invalid) {
      result.textContent = '请检查预算和限流：预算不能为负数，RPM 至少为 1。';
      invalid.focus();
      return;
    }
    const data = examples[current];
    data.selected = checkboxes.filter(input => input.checked && data.allowed.includes(input.value)).map(input => input.value);
    Object.keys(fields).forEach(name => { data[name] = fields[name].value; });
    updateSummary(current);
    result.textContent = '示例权限已保存到当前页面内存；刷新即恢复，不会修改真实配置。';
  });
  document.getElementById('key-test').addEventListener('click', () => {
    if (!current) return;
    const selected = examples[current].selected;
    const target = document.getElementById('key-test-resource').value;
    if (!selected.includes(target)) {
      result.textContent = 'Key 层拒绝：该能力未在已保存的示例权限中授权。';
    } else if (target === 'skill' && (!selected.includes('chat') || !selected.includes('db'))) {
      result.textContent = 'Key 层拒绝：技能依赖的模型或 MCP 工具未全部授权。';
    } else {
      result.textContent = 'Key 层已授权；实际调用仍须校验用户、执行端权限、限流及适用费用。';
    }
  });
  document.addEventListener('demo-role-changed', () => {
    closeEditor();
    updateButtons();
  });
  updateButtons();
})();
