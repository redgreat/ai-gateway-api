(() => {
  const keys = {
    'crm-key': { app: 'CRM 应用', appCaps: ['chat', 'vision', 'db'], grants: ['chat', 'db'] },
    'ext-key': { app: '示例科技应用', appCaps: ['chat', 'vision', 'qcc'], grants: ['chat', 'qcc'] }
  };
  const identities = {
    sales: { name: '销售用户', grants: { 'db-report': ['read'] } },
    svc: { name: '报表服务身份', grants: { 'db-report': ['read'], 'db-crm': ['read', 'write'] } }
  };
  const actions = {
    query: { label: '报表连接 · 查询', capability: 'db', resource: 'db-report', action: 'read', exec: ['read'] },
    write: { label: '报表连接 · 写入', capability: 'db', resource: 'db-report', action: 'write', exec: ['read'] },
    ddl: { label: '报表连接 · DDL', capability: 'db', resource: 'db-report', action: 'ddl', exec: ['read'] }
  };
  const layersBody = document.getElementById('layers');
  const decision = document.getElementById('decision');
  document.getElementById('check').addEventListener('click', () => {
    const key = keys[document.getElementById('t-key').value];
    const identity = identities[document.getElementById('t-identity').value];
    const target = actions[document.getElementById('t-action').value];
    const rows = [
      ['平台发布', true, '资源已发布且在有效期内'],
      ['应用能力上限', key.appCaps.includes(target.capability), `${key.app} 授权范围：${key.appCaps.join(' / ')}`],
      ['Key 授权', key.grants.includes(target.capability), 'Key 已授权能力：' + key.grants.join(' / ')],
      ['用户资源授权', (identity.grants[target.resource] || []).includes(target.action), `${identity.name} 对该连接的动作：${(identity.grants[target.resource] || []).join(' / ') || '无'}`],
      ['执行端策略', target.exec.includes(target.action), '报表连接配置为只读']
    ];
    layersBody.replaceChildren();
    let allowed = true;
    rows.forEach(([name, pass, note]) => {
      if (!pass) allowed = false;
      const tr = layersBody.insertRow();
      tr.insertCell().textContent = name;
      const cell = tr.insertCell();
      cell.innerHTML = pass ? '<span class="status-live">允许</span>' : '<span class="status-warn">拒绝</span>';
      tr.insertCell().textContent = note;
    });
    decision.textContent = allowed
      ? '试算结果：允许 · 各层均通过；实际调用仍按参数二次校验并计量。'
      : '试算结果：拒绝 · 存在未通过的判定层，任一显式拒绝即整体拒绝。';
  });
  const appDialog = document.getElementById('app-dialog');
  const grantDialog = document.getElementById('grant-dialog');
  const appForm = document.getElementById('app-form');
  const grantForm = document.getElementById('grant-form');
  const appTbody = document.querySelector('#app-table tbody');
  const grantTbody = document.querySelector('#grant-table tbody');
  let editing = null;
  const capText = () => [...appForm.querySelectorAll('[name=caps]:checked')].map(input => input.value).join(' / ') || '未授权';
  document.getElementById('new-app').onclick = () => {
    editing = null;
    appForm.reset();
    document.getElementById('app-dialog-title').textContent = '新增应用';
    appDialog.showModal();
  };
  document.querySelectorAll('.app-edit').forEach(button => button.addEventListener('click', () => {
    editing = button.closest('tr');
    appForm.name.value = editing.cells[0].textContent;
    appForm.owner.value = editing.cells[1].textContent.trim().startsWith('内') ? '内部' : '外部';
    document.getElementById('app-dialog-title').textContent = '编辑应用 · ' + editing.cells[0].textContent;
    appDialog.showModal();
  }));
  appForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(appForm));
    const caps = capText();
    if (editing) {
      editing.cells[0].textContent = data.name;
      editing.cells[1].textContent = data.owner;
      editing.cells[2].textContent = data.lead + ' · ' + (data.modules || 'default');
      editing.cells[3].textContent = caps;
      editing.dataset.note = `编辑后的能力上限：${caps}。`;
    } else {
      const tr = appTbody.insertRow();
      tr.innerHTML = '<td></td><td></td><td></td><td></td><td>Key 只能在此范围内勾选子集</td><td><button type="button" class="key-open row-info">详情</button></td>';
      tr.cells[0].textContent = data.name;
      tr.cells[1].textContent = data.owner;
      tr.cells[2].textContent = data.lead + ' · ' + (data.modules || 'default');
      tr.cells[3].textContent = caps;
      tr.dataset.note = `能力上限：${caps}；新建应用名下尚无 Key。`;
    }
    appDialog.close();
    appForm.reset();
    editing = null;
  });
  document.getElementById('new-grant').onclick = () => grantDialog.showModal();
  grantForm.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(grantForm));
    const identity = identities[data.subject];
    const resName = data.resource === 'db-report' ? 'DB MCP / 报表连接' : 'DB MCP / 客户库连接';
    const actName = { read: '只读查询', write: '写入', ddl: 'DDL' }[data.action];
    if (identity) (identity.grants[data.resource] ||= []).push(data.action);
    const tr = grantTbody.insertRow();
    tr.innerHTML = '<td></td><td></td><td></td><td><button type="button" class="key-open row-info">详情</button></td>';
    tr.cells[0].textContent = (data.subject === 'sales' ? 'CRM 助手 / 销售用户' : 'CRM 助手 / 报表服务身份');
    tr.cells[1].textContent = resName;
    tr.cells[2].textContent = actName + (data.scope ? ' · ' + data.scope : '');
    tr.dataset.note = `新授权已参与试算：${identity ? identity.name : data.subject} 对 ${data.resource} 增加 ${data.action}。`;
    grantDialog.close();
    grantForm.reset();
  });
})();
