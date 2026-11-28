(() => {
  const workspace = document.querySelector('.workspace');
  if (!workspace) return;

  const roles = {
    '平台管理员': ['dashboard.html', 'routes.html', 'mcp.html', 'skills.html', 'keys.html', 'usage.html', 'customers.html', 'wallet.html', 'prices.html', 'billing.html', 'tools.html', 'access.html', 'settings.html', 'audit.html'],
    '应用负责人': ['dashboard.html', 'keys.html', 'usage.html', 'tools.html', 'access.html', 'audit.html'],
    '财务': ['dashboard.html', 'customers.html', 'wallet.html', 'prices.html', 'billing.html', 'access.html'],
    '审计员': ['dashboard.html', 'routes.html', 'mcp.html', 'skills.html', 'keys.html', 'usage.html', 'customers.html', 'wallet.html', 'prices.html', 'billing.html', 'tools.html', 'access.html', 'settings.html', 'audit.html']
  };
  const entries = [
    ['dashboard.html', '概览', '▦', '总览'],
    ['routes.html', '模型管理', '◈', '接入管理'],
    ['mcp.html', 'MCP 管理', '⬡', '接入管理'],
    ['skills.html', '技能管理', '✧', '接入管理'],
    ['keys.html', 'API Key 管理', '⌘', '应用与权限'],
    ['tools.html', '应用与资源授权', '◇', '应用与权限'],
    ['customers.html', '客户管理', '♧', '客户与计费'],
    ['wallet.html', '充值与退款', '¤', '客户与计费'],
    ['prices.html', '价格管理', '◫', '客户与计费'],
    ['billing.html', '费用对账', '▤', '客户与计费'],
    ['usage.html', '调用明细', '≡', '监控与审计'],
    ['audit.html', '操作审计', '☷', '监控与审计'],
    ['access.html', '账号与权限', '♙', '系统管理'],
    ['settings.html', '网关设置', '⚙', '系统管理']
  ];
  const page = location.pathname.split('/').pop() || 'index.html';
  let role = '平台管理员';
  let loggedIn = true;
  try {
    role = sessionStorage.getItem('gateway-demo-role') || role;
    loggedIn = sessionStorage.getItem('gateway-demo-logged-out') !== '1';
  } catch (_) {}
  if (!roles[role]) role = '平台管理员';

  const oldBar = workspace.querySelector('.appbar');
  const consoleContent = workspace.querySelector('.console');
  const shell = document.createElement('div');
  shell.className = 'demo-shell';
  shell.innerHTML = `
    <div class="demo-sidebar" id="demo-sidebar">
      <div class="demo-brand"><span class="demo-brand-mark">A</span><div><strong>AI GATEWAY</strong><small>企业智能服务平台</small></div></div>
      <div class="demo-sidebar-caption">WORKSPACE <span>示例环境</span></div>
      <div class="demo-menu"></div>
      <div class="demo-sidebar-foot">◉ <span>产品原型 · 非真实环境</span></div>
    </div>
    <div class="demo-body">
      <div class="demo-topbar">
        <div class="demo-top-left"><button class="demo-toggle" type="button" aria-controls="demo-sidebar" aria-expanded="true" aria-label="收起或展开后台菜单">☰</button><span>管理控制台</span></div>
        <div class="demo-top-right"><span class="demo-env">DEMO</span>
          <details class="demo-user"><summary><span class="demo-avatar">管</span><span class="demo-user-name"></span><span aria-hidden="true">⌄</span></summary>
            <div class="demo-user-panel"><strong>示例账号</strong><p>仅用于预览菜单，不连接用户中心</p><label for="demo-role">切换示例角色</label><select id="demo-role"></select><button type="button" class="demo-logout">退出演示</button></div>
          </details>
          <button class="demo-login" type="button" hidden>登录演示</button>
        </div>
      </div>
      <div class="demo-content"><div class="demo-breadcrumb">工作台 <span>/</span> <b></b></div><div class="demo-denied" hidden></div></div>
    </div>`;
  oldBar.replaceWith(shell);
  shell.querySelector('.demo-content').append(consoleContent);
  const menu = shell.querySelector('.demo-menu');
  const roleSelect = shell.querySelector('#demo-role');
  const user = shell.querySelector('.demo-user');
  const login = shell.querySelector('.demo-login');
  const denied = shell.querySelector('.demo-denied');
  entries.forEach(([href, label, icon, group], index) => {
    if (!index || entries[index - 1][3] !== group) {
      const heading = document.createElement('div');
      heading.className = 'demo-menu-heading';
      heading.textContent = group;
      menu.append(heading);
    }
    const link = document.createElement('a');
    link.href = href;
    link.dataset.page = href;
    link.innerHTML = `<span class="demo-icon" aria-hidden="true">${icon}</span><span>${label}</span>`;
    if (page === href) link.setAttribute('aria-current', 'page');
    menu.append(link);
  });
  Object.keys(roles).forEach(name => {
    const option = document.createElement('option');
    option.value = option.textContent = name;
    roleSelect.append(option);
  });
  shell.querySelector('.demo-breadcrumb b').textContent = (entries.find(item => item[0] === page) || [null, '后台原型'])[1];
  const scenario = consoleContent.querySelector('.context .tag');
  if (scenario && page !== 'access.html') scenario.textContent = '示例场景：' + scenario.textContent;

  function render() {
    const allowed = loggedIn && roles[role].includes(page);
    roleSelect.value = role;
    shell.querySelector('.demo-user-name').textContent = role;
    user.hidden = !loggedIn;
    login.hidden = loggedIn;
    menu.querySelectorAll('a').forEach(link => { link.hidden = !loggedIn || !roles[role].includes(link.dataset.page); });
    menu.querySelectorAll('.demo-menu-heading').forEach(heading => {
      let next = heading.nextElementSibling;
      let visible = false;
      while (next && !next.classList.contains('demo-menu-heading')) {
        if (!next.hidden) visible = true;
        next = next.nextElementSibling;
      }
      heading.hidden = !visible;
    });
    consoleContent.hidden = !allowed;
    denied.hidden = allowed;
    denied.textContent = loggedIn ? '当前示例角色没有此菜单权限。请在右上角切换角色。' : '演示已退出。请点击右上角“登录演示”恢复预览。';
    consoleContent.querySelectorAll('[data-demo-roles]').forEach(item => {
      item.hidden = !item.dataset.demoRoles.split(',').includes(role);
    });
    const button = document.getElementById('confirm');
    if (button) button.hidden = role !== '财务';
    const publish = document.getElementById('publish');
    if (publish) publish.hidden = role !== '平台管理员';
    document.dispatchEvent(new CustomEvent('demo-role-changed', { detail: { role, loggedIn } }));
  }
  roleSelect.addEventListener('change', () => {
    role = roleSelect.value;
    try { sessionStorage.setItem('gateway-demo-role', role); } catch (_) {}
    render();
  });
  shell.querySelector('.demo-logout').addEventListener('click', () => {
    loggedIn = false;
    user.open = false;
    try { sessionStorage.setItem('gateway-demo-logged-out', '1'); } catch (_) {}
    render();
  });
  login.addEventListener('click', () => {
    loggedIn = true;
    try { sessionStorage.removeItem('gateway-demo-logged-out'); } catch (_) {}
    render();
  });
  shell.querySelector('.demo-toggle').addEventListener('click', event => {
    const collapsed = shell.classList.toggle('sidebar-collapsed');
    event.currentTarget.setAttribute('aria-expanded', String(!collapsed));
  });
  render();
})();
