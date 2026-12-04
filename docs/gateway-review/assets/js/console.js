(() => {
  // 防御：页面若被重复执行（预览/刷新机制异常触发重复加载），第二次执行时 .ry-app 外壳已存在，直接跳过，避免重复清空 document.body 导致前一次初始化持有的引用失效。
  if (document.querySelector('.ry-app.ry-demo-app')) return;
  // 读取原始页面中的业务内容(.console)与评审说明（.console 之外、main 内的其余元素），
  // 整页改造为 ry-app 全屏外壳：侧边栏+顶栏常驻，业务内容与评审说明分层放入 ry-page。
  const mainEl = document.querySelector('main');
  if (!mainEl) return;
  const consoleContent = mainEl.querySelector('.console') || mainEl.querySelector('.workspace .console');
  // 页面若已自带完整的 .ry-review-notes-wrap（新建页面手写好的评审说明），不再重复打包，直接复用；
  // 否则按旧逻辑把 main 内除 workspace 之外的散落节点打包进新建的折叠区。
  const existingWrap = mainEl.querySelector(':scope > .ry-review-notes-wrap');
  let reviewNotes = null;
  if (existingWrap) {
    // 保护：若手写的 .ry-review-notes-wrap 内部没有实际内容（仅 summary），不展示空壳，直接移除。
    const hasBody = Array.from(existingWrap.children).some((c) => c.tagName !== 'SUMMARY');
    if (hasBody) {
      reviewNotes = existingWrap;
    } else {
      existingWrap.remove();
    }
  } else {
    const inner = document.createElement('div');
    inner.className = 'ry-review-notes';
    Array.from(mainEl.childNodes).forEach(node => {
      if (node.nodeType !== 1) return;
      if (node.classList && (node.classList.contains('workspace'))) return;
      inner.appendChild(node);
    });
    if (inner.childNodes.length) {
      const wrap = document.createElement('details');
      wrap.className = 'ry-review-notes-wrap';
      wrap.innerHTML = '<summary>评审说明（页面需求与验收依据，非系统界面内容）</summary>';
      wrap.appendChild(inner);
      reviewNotes = wrap;
    }
  }

  const roles = {
    '平台管理员': ['dashboard.html', 'routes.html', 'routing.html', 'routing-kill.html', 'routing-rule.html', 'model-detail.html', 'vendors.html', 'vendor-detail.html', 'vendor-new.html', 'mcp.html', 'skills.html', 'api-services.html', 'api-detail.html', 'systems.html', 'system-detail.html', 'keys.html', 'api-key-groups.html', 'api-key-group-detail.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'billing.html', 'tools.html', 'settings.html', 'audit.html', 'audit-admin.html', 'accounts.html', 'roles.html'],
    '应用负责人': ['dashboard.html', 'keys.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'tools.html', 'audit.html', 'accounts.html'],
    '财务': ['dashboard.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'cost.html', 'billing.html', 'accounts.html'],
    '审计员': ['dashboard.html', 'routes.html', 'routing.html', 'routing-kill.html', 'routing-rule.html', 'model-detail.html', 'vendors.html', 'vendor-detail.html', 'vendor-new.html', 'mcp.html', 'skills.html', 'api-services.html', 'api-detail.html', 'systems.html', 'system-detail.html', 'keys.html', 'api-key-groups.html', 'api-key-group-detail.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'billing.html', 'tools.html', 'settings.html', 'audit.html', 'audit-admin.html', 'accounts.html', 'roles.html']
  };
  const groupsOrder = ['总览', '接入管理', '对外服务', '应用与权限', '监控与审计', '系统管理'];
  const entries = [
    ['dashboard.html', '概览', '总览'],
    ['vendors.html', '渠道', '接入管理'],
    ['routes.html', '模型', '接入管理'],
    ['routing.html', '路由策略', '接入管理'],
    ['prices.html', '价格策略', '接入管理'],
    ['mcp.html', 'MCP 管理', '对外服务'],
    ['skills.html', '技能管理', '对外服务'],
    ['api-services.html', 'API 管理', '对外服务'],
    ['systems.html', '系统对接', '应用与权限'],
    ['keys.html', 'API Key 管理', '应用与权限'],
    ['api-key-groups.html', '访问分组', '应用与权限'],
    ['tools.html', '应用与资源授权', '应用与权限'],
    ['customers.html', '客户管理', '对外服务'],
    ['wallet.html', '充值与退款', '对外服务'],
    ['billing.html', '费用对账', '对外服务'],
    ['usage.html', '调用明细', '监控与审计'],
    ['cost.html', '费用明细', '监控与审计'],
    ['audit.html', '应用调用日志', '监控与审计'],
    ['audit-admin.html', '后台操作日志', '监控与审计'],
    ['accounts.html', '账号', '系统管理'],
    ['roles.html', '角色与菜单', '系统管理'],
    ['settings.html', '系统设置', '系统管理']
  ];
  const pageToSpec = {
    'dashboard.html': ['../spec/req6.html', '运行与部署'],
    'routes.html': ['../spec/req1.html', '模型接入'],
    'routing.html': ['../spec/req6.html', '运行保护'],
    'routing-rule.html': ['../spec/req6.html', '运行保护'],
    'routing-kill.html': ['../spec/req6.html', '运行保护'],
    'price-policy.html': ['../spec/req3.html', '定价与成本'],
    'systems.html': ['../spec/req9.html', '业务系统调用包'],
    'system-detail.html': ['../spec/req9.html', '业务系统调用包'],
    'cost.html': ['../spec/req3.html', '定价与成本'],
    'model-detail.html': ['../spec/req1.html', '模型接入'],
    'vendors.html': ['../spec/req1.html', '模型接入'],
    'vendor-detail.html': ['../spec/req1.html', '模型接入'],
    'vendor-new.html': ['../spec/req1.html', '模型接入'],
    'mcp.html': ['../spec/req4.html', '工具与技能'],
    'skills.html': ['../spec/req4.html', '工具与技能'],
    'api-services.html': ['../spec/req10.html', 'API 与模型权限'],
    'api-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'keys.html': ['../spec/req2.html', '身份与用量'],
    'api-key-groups.html': ['../spec/req10.html', 'API 与模型权限'],
    'api-key-group-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'api-key-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'tools.html': ['../spec/req2.html', '身份与用量'],
    'customers.html': ['../spec/req8.html', '客户门户与用量统计'],
    'wallet.html': ['../spec/req3.html', '定价与成本'],
    'prices.html': ['../spec/req3.html', '定价与成本'],
    'billing.html': ['../spec/req3.html', '定价与成本'],
    'usage.html': ['../spec/req2.html', '身份与用量'],
    'audit.html': ['../spec/accept.html', '权限与验收'],
    'audit-admin.html': ['../spec/accept.html', '权限与验收'],
    'accounts.html': ['../spec/req2.html', '身份与用量'],
    'roles.html': ['../spec/req2.html', '身份与用量'],
    'settings.html': ['../spec/req6.html', '运行与部署']
  };
  const page = location.pathname.split('/').pop() || 'index.html';
  let role = '平台管理员';
  let loggedIn = true;
  try {
    role = sessionStorage.getItem('gateway-demo-role') || role;
    loggedIn = sessionStorage.getItem('gateway-demo-logged-out') !== '1';
  } catch (_) {}
  if (!roles[role]) role = '平台管理员';

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function navHtml() {
    return groupsOrder.map((group) => {
      const items = entries.filter((e) => e[2] === group);
      const body = items.map(([href, label]) =>
        '<a class="ry-nav__item" data-page="' + href + '" href="' + href + '"' + (page === href ? ' aria-current="page"' : '') + '>' + esc(label) + '</a>'
      ).join('');
      return '<div class="ry-nav__group"><div class="ry-nav__title">' + esc(group) + '</div>' + body + '</div>';
    }).join('');
  }

  // 整页重建为 ry-app 外壳，吞掉原 header/main，仅保留 <title> 等 <head> 内容。
  const shell = document.createElement('div');
  shell.className = 'ry-app ry-demo-app';
  shell.innerHTML = `
    <aside class="ry-side" id="ry-demo-side">
      <div class="ry-brand"><span class="ry-brand__mark">A</span><span class="ry-brand__txt"><b>AI GATEWAY</b><i>企业智能服务平台</i></span></div>
      <div class="ry-nav__title" style="padding-top:14px">WORKSPACE <span style="float:right;color:var(--faint)">示例环境</span></div>
      <nav class="ry-nav" id="ry-demo-menu">${navHtml()}</nav>
      <div class="ry-side__foot">
        <div class="ry-side__user"><b class="ry-demo-user-name"></b><span>产品原型 · 非真实环境</span></div>
        <p class="ry-side__note">原型仅用于评审页面结构与业务规则表达，不代表生产实现或技术承诺。“评审资料”分组内的页面不是系统功能菜单，是本次评审附带的支撑材料。</p>
      </div>
    </aside>
    <div class="ry-main">
      <header class="ry-top" id="ry-demo-top">
        <div class="ry-top__left"><button class="ry-iconbtn" type="button" id="ry-demo-toggle" aria-controls="ry-demo-side" aria-expanded="true" aria-label="收起或展开后台菜单">☰</button>
          <span class="ry-top__home" style="margin-left:4px">企业 AI 网关 · V0.9 评审稿</span>
        </div>
        <div class="ry-top__right">
          <a class="ry-btn ry-btn--sm ry-demo-back-prd" id="ry-demo-back-prd" href="#">← 返回 PRD</a>
          <span class="ry-tag ry-tag--brand">DEMO</span>
          <details class="ry-top__avatar-menu"><summary class="ry-avatar" title="当前演示角色">管</summary>
            <div class="ry-top__avatar-pop">
              <strong>示例账号</strong>
              <p class="ry-hint" style="margin:4px 0 8px">仅用于预览菜单，不连接用户中心</p>
              <label class="ry-field__label" for="ry-demo-role">切换示例角色</label>
              <select class="ry-input" id="ry-demo-role" style="margin:4px 0 8px"></select>
              <button type="button" class="ry-btn ry-btn--block ry-demo-logout">退出演示</button>
            </div>
          </details>
          <button class="ry-btn ry-btn--sm ry-demo-login" type="button" hidden>登录演示</button>
        </div>
      </header>
      <main class="ry-page" id="ry-demo-page">
        <div class="ry-state ry-demo-denied" hidden></div>
      </main>
    </div>`;
  document.body.innerHTML = '';
  document.body.appendChild(shell);
  const pageHost = shell.querySelector('#ry-demo-page');
  if (consoleContent) pageHost.appendChild(consoleContent);
  if (reviewNotes) pageHost.appendChild(reviewNotes);
  const deniedPlaceholder = shell.querySelector('.ry-demo-denied');
  pageHost.insertBefore(deniedPlaceholder, pageHost.firstChild);

  const menu = shell.querySelector('#ry-demo-menu');
  const roleSelect = shell.querySelector('#ry-demo-role');
  const avatarMenu = shell.querySelector('.ry-top__avatar-menu');
  const login = shell.querySelector('.ry-demo-login');
  const denied = deniedPlaceholder;
  Object.keys(roles).forEach(name => {
    const option = document.createElement('option');
    option.value = option.textContent = name;
    roleSelect.append(option);
  });
  const current = entries.find(item => item[0] === page);
  const specTarget = pageToSpec[page];
  const backBtn = shell.querySelector('#ry-demo-back-prd');
  if (specTarget) {
    backBtn.href = specTarget[0];
    backBtn.textContent = '← 返回 PRD · ' + specTarget[1];
  } else {
    backBtn.hidden = true;
  }
  const scenario = pageHost.querySelector('.context .tag');
  if (scenario && page !== 'accounts.html') scenario.textContent = '示例场景：' + scenario.textContent;

  function render() {
    const allowed = loggedIn && roles[role].includes(page);
    roleSelect.value = role;
    shell.querySelector('.ry-demo-user-name').textContent = role;
    avatarMenu.hidden = !loggedIn;
    login.hidden = loggedIn;
    menu.querySelectorAll('a').forEach(link => { link.hidden = !loggedIn || !roles[role].includes(link.dataset.page); });
    menu.querySelectorAll('.ry-nav__group').forEach(group => {
      const visible = Array.from(group.querySelectorAll('a')).some(a => !a.hidden);
      group.hidden = !visible;
    });
    if (consoleContent) consoleContent.hidden = !allowed;
    denied.hidden = allowed;
    denied.innerHTML = loggedIn
      ? '<div class="ry-state__title">无该菜单权限</div><div class="ry-state__body">当前示例角色没有此菜单权限。请在右上角切换角色。</div>'
      : '<div class="ry-state__title">演示已退出</div><div class="ry-state__body">请点击右上角"登录演示"恢复预览。</div>';
    pageHost.querySelectorAll('[data-demo-roles]').forEach(item => {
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
  shell.querySelector('.ry-demo-logout').addEventListener('click', () => {
    loggedIn = false;
    avatarMenu.open = false;
    try { sessionStorage.setItem('gateway-demo-logged-out', '1'); } catch (_) {}
    render();
  });
  login.addEventListener('click', () => {
    loggedIn = true;
    try { sessionStorage.removeItem('gateway-demo-logged-out'); } catch (_) {}
    render();
  });
  shell.querySelector('#ry-demo-toggle').addEventListener('click', event => {
    const collapsed = shell.classList.toggle('ry-demo-sidebar-collapsed');
    event.currentTarget.setAttribute('aria-expanded', String(!collapsed));
  });
  render();
})();
