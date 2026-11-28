(() => {
  const editor = document.getElementById('key-editor');
  const permissions = document.getElementById('key-permissions');
  const constraints = document.getElementById('key-constraints');
  const catalog = {'模型':{chat:'chat-default',vision:'vision-default'},'MCP 工具':{db:'报表库查询',qcc:'企业查询'},'托管技能':{skill:'拜访摘要'},'API 角色':{reader:'基础模型调用',report:'报表查询员'}};
  const groups = {reader:['chat'], report:['chat','db']};
  const labels = Object.assign({}, ...Object.values(catalog));
  let draft = [];
  function effective(data) {
    return [...new Set(data.selected.flatMap(id => groups[id] || [id]))].filter(id => data.allowed.includes(id));
  }
  function renderGrants() {
    const list = document.getElementById('grants');
    list.replaceChildren();
    draft.forEach(id => {
      const li = document.createElement('li');
      li.textContent = labels[id] + ' ';
      if (canEdit()) {
        const remove = document.createElement('button');
        remove.textContent = '移除';
        remove.onclick = () => { draft = draft.filter(value => value !== id); renderGrants(); };
        li.append(remove);
      }
      list.append(li);
    });
    const select = document.getElementById('resource');
    select.replaceChildren();
    Object.entries(catalog[document.getElementById('category').value]).forEach(([id,name]) => {
      if (!draft.includes(id) && (groups[id] || [id]).every(resource => examples[current].allowed.includes(resource))) select.add(new Option(name,id));
    });
    document.getElementById('grant').disabled = !select.value;
  }
  document.getElementById('category').onchange = renderGrants;
  document.getElementById('grant').onclick = () => { draft.push(document.getElementById('resource').value); renderGrants(); };
  const fields = {
    budget: document.getElementById('key-budget'),
    rpm: document.getElementById('key-rpm'),
    tpm: document.getElementById('key-tpm'),
    expiry: document.getElementById('key-expiry'),
    ip: document.getElementById('key-ip')
  };
  const result = document.getElementById('key-result');
  const save = document.getElementById('key-save');
  const role = () => document.getElementById('demo-role').value;
  const canEdit = () => role() === '平台管理员' || role() === '应用负责人';
  const examples = {
    crm: {
      app: 'crm',
      title: 'CRM 应用 · gw_••••A12',
      subtitle: '内部应用 · 工具服务免费 · 月度上限按成本累计',
      allowed: ['chat', 'vision', 'db', 'skill'],
      selected: ['chat', 'db', 'skill'],
      budget: '', rpm: '', tpm: '', expiry: '', ip: ''
    },
    external: {
      app: 'ext',
      title: '示例科技 · gw_••••B34',
      subtitle: '外部应用 · 月度上限按销售额累计，同时受客户余额限制',
      allowed: ['chat', 'vision', 'qcc'],
      selected: ['chat', 'qcc'],
      budget: '', rpm: '', tpm: '', expiry: '', ip: ''
    }
  };
  let current = null;
  function closeEditor() {
    editor.close();
    current = null;
  }
  function updateButtons() {
    document.querySelectorAll('.key-open').forEach(button => {
      button.textContent = canEdit() ? '配置权限' : '查看权限';
    });
  }
  function openEditor(key) {
    if (!examples[key] || (role() === '应用负责人' && examples[key].app !== 'crm')) return;
    current = key;
    const data = examples[key];
    editor.showModal();
    document.getElementById('key-editor-title').textContent = data.title;
    document.getElementById('key-editor-subtitle').textContent = data.subtitle;
    permissions.disabled = !canEdit();
    constraints.disabled = !canEdit();
    draft = [...data.selected];
    renderGrants();
    const policy = document.getElementById('policy');
    policy.replaceChildren(new Option('继承网关默认',''));
    policyStore.read().forEach(item => policy.add(new Option(item.title,item.id)));
    policy.value = data.policy || '';
    policy.disabled = role() !== '平台管理员';
    Object.keys(fields).forEach(name => { fields[name].value = data[name]; });
    document.getElementById('key-budget-label').textContent = data.app === 'crm' ? '月度成本上限（元）' : '月度销售额上限（元）';
    save.hidden = !canEdit();
    result.textContent = canEdit() ? '选择能力并保存后，可试算 Key 本身的权限。' : '只读预览；可试算已保存的 Key 权限。';

  }
  function updateSummary(key) {
    const selected = effective(examples[key]);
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
      result.textContent = '请检查上限和限流：金额不能为负数，RPM 和 TPM 至少为 1。';
      invalid.focus();
      return;
    }
    const data = examples[current];
    data.selected = [...draft];
    data.policy = document.getElementById("policy").value;
    Object.keys(fields).forEach(name => { data[name] = fields[name].value; });
    updateSummary(current);
    document.getElementById("scope-" + current).nextElementSibling.textContent = [data.budget && "月度上限 ¥" + data.budget,data.rpm && data.rpm + " RPM",data.tpm && data.tpm + " TPM",data.policy && document.getElementById("policy").selectedOptions[0].textContent].filter(Boolean).join(" · ") || "继承网关配置";
    result.textContent = '示例权限已保存到当前页面内存；刷新即恢复，不会修改真实配置。';
  });
  document.getElementById('key-test').addEventListener('click', () => {
    if (!current) return;
    const selected = effective(examples[current]);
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
  const newForm = document.getElementById('newkey-form');
  const tbody = document.querySelector('.scroll tbody');
  document.getElementById('new-key').onclick = () => document.getElementById('newkey-dialog').showModal();
  newForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(newForm));
    const id = 'k' + Math.random().toString(36).slice(2, 6);
    const fp = Math.random().toString(36).slice(2, 5).toUpperCase();
    const crm = data.app === 'crm';
    examples[id] = {
      app: data.app,
      title: data.name + ' · gw_••••' + fp,
      subtitle: (crm ? '内部应用' : '外部应用') + ' · 新 Key · 默认无调用权限',
      allowed: crm ? ['chat', 'vision', 'db', 'skill'] : ['chat', 'vision', 'qcc'],
      selected: [],
      budget: '', rpm: '', tpm: '', expiry: data.expiry || '', ip: data.ip || ''
    };
    const tr = tbody.insertRow();
    tr.innerHTML = `<td></td><td>${crm ? 'CRM / 内部' : '示例应用 / 外部'}</td><td id="scope-${id}">模型 0 · MCP 0 · 技能 0</td><td>继承网关配置</td><td></td>`;
    tr.cells[0].innerHTML = '<span></span><br><small></small>';
    tr.cells[0].querySelector('span').textContent = data.name;
    tr.cells[0].querySelector('small').textContent = 'gw_••••' + fp;
    const open = document.createElement('button');
    open.className = 'key-open';
    open.type = 'button';
    open.dataset.key = id;
    open.textContent = canEdit() ? '配置权限' : '查看权限';
    open.addEventListener('click', () => openEditor(id));
    tr.cells[4].append(open);
    document.getElementById('newkey-dialog').close();
    newForm.reset();
    openEditor(id);
  });
  updateButtons();
})();
