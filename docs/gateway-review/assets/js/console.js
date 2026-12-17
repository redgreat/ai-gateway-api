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
    '平台管理员': ['dashboard.html', 'routes.html', 'routing.html', 'routing-kill.html', 'routing-rule.html', 'model-detail.html', 'vendors.html', 'vendor-detail.html', 'vendor-new.html', 'git-repos.html', 'git-permissions.html', 'db-connections.html', 'db-permissions.html', 'biz-mcp.html', 'biz-mcp-permissions.html', 'systems.html', 'system-detail.html', 'keys.html', 'api-key-groups.html', 'api-key-group-detail.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'service-prices.html', 'billing.html', 'alert-senders.html', 'alert-rules.html', 'alert-logs.html', 'settings.html', 'audit.html', 'audit-admin.html', 'accounts.html', 'roles.html', 'dicts.html', 'monitor.html'],
    '应用负责人': ['dashboard.html', 'keys.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'audit.html', 'accounts.html'],
    '财务': ['dashboard.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'service-prices.html', 'cost.html', 'billing.html', 'accounts.html'],
    '审计员': ['dashboard.html', 'routes.html', 'routing.html', 'routing-kill.html', 'routing-rule.html', 'model-detail.html', 'vendors.html', 'vendor-detail.html', 'vendor-new.html', 'git-repos.html', 'git-permissions.html', 'db-connections.html', 'db-permissions.html', 'biz-mcp.html', 'biz-mcp-permissions.html', 'systems.html', 'system-detail.html', 'keys.html', 'api-key-groups.html', 'api-key-group-detail.html', 'api-key-detail.html', 'usage.html', 'cost.html', 'customers.html', 'wallet.html', 'prices.html', 'price-policy.html', 'service-prices.html', 'billing.html', 'alert-senders.html', 'alert-rules.html', 'alert-logs.html', 'settings.html', 'audit.html', 'audit-admin.html', 'accounts.html', 'roles.html', 'dicts.html', 'monitor.html']
  };
  const groupsOrder = ['总览', '接入管理', '对外服务', '应用与权限', '费用', '监控与审计', '系统管理'];
  const entries = [
    ['dashboard.html', '概览', '总览'],
    ['vendors.html', '渠道', '接入管理'],
    ['routes.html', '模型', '接入管理'],
    ['routing.html', '路由策略', '接入管理'],
    ['prices.html', '价格策略', '接入管理'],
    ['git-repos.html', '仓库管理', '对外服务', 'GitMCP'],
    ['git-permissions.html', '权限分配', '对外服务', 'GitMCP'],
    ['db-connections.html', '连接管理', '对外服务', 'DBMCP'],
    ['db-permissions.html', '权限分配', '对外服务', 'DBMCP'],
    ['biz-mcp.html', '接入管理', '对外服务', '业务系统 MCP'],
    ['biz-mcp-permissions.html', '权限分配', '对外服务', '业务系统 MCP'],
    ['systems.html', '系统对接', '应用与权限'],
    ['keys.html', 'API Key 管理', '应用与权限'],
    ['customers.html', '客户管理', '对外服务'],
    ['wallet.html', '费用管理', '费用'],
    ['billing.html', '费用对账', '费用'],
    ['cost.html', '费用明细', '费用'],
    ['service-prices.html', '服务计价', '费用'],
    ['usage.html', '模型调用日志', '监控与审计'],
    ['audit.html', '应用调用日志', '监控与审计'],
    ['audit-admin.html', '后台操作日志', '监控与审计'],
    ['alert-logs.html', '预警日志', '监控与审计'],
    ['accounts.html', '账号', '系统管理'],
    ['roles.html', '角色与菜单', '系统管理'],
    ['dicts.html', '字典维护', '系统管理'],
    ['monitor.html', '系统监控', '系统管理'],
    ['alert-senders.html', '预警对象', '系统管理'],
    ['alert-rules.html', '预警规则', '系统管理'],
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
    'git-repos.html': ['../spec/req4.html', '工具与技能'],
    'git-permissions.html': ['../spec/req4.html', '工具与技能'],
    'db-connections.html': ['../spec/req4.html', '工具与技能'],
    'db-permissions.html': ['../spec/req4.html', '工具与技能'],
    'biz-mcp.html': ['../spec/req4.html', '工具与技能'],
    'biz-mcp-permissions.html': ['../spec/req4.html', '工具与技能'],
    'api-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'keys.html': ['../spec/req2.html', '身份与用量'],
    'api-key-groups.html': ['../spec/req10.html', 'API 与模型权限'],
    'api-key-group-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'api-key-detail.html': ['../spec/req10.html', 'API 与模型权限'],
    'customers.html': ['../spec/req8.html', '客户门户与用量统计'],
    'wallet.html': ['../spec/req3.html', '定价与成本'],
    'prices.html': ['../spec/req3.html', '定价与成本'],
    'billing.html': ['../spec/req3.html', '定价与成本'],
    'service-prices.html': ['../spec/req3.html', '定价与成本'],
    'usage.html': ['../spec/req2.html', '身份与用量'],
    'audit.html': ['../spec/accept.html', '权限与验收'],
    'audit-admin.html': ['../spec/accept.html', '权限与验收'],
    'accounts.html': ['../spec/req2.html', '身份与用量'],
    'roles.html': ['../spec/req2.html', '身份与用量'],
    'dicts.html': ['../spec/req6.html', '运行与部署'],
    'monitor.html': ['../spec/req6.html', '运行与部署'],
    'settings.html': ['../spec/req6.html', '运行与部署'],
    'alert-senders.html': ['../spec/req10.html', 'API 与模型权限'],
    'alert-rules.html': ['../spec/req10.html', 'API 与模型权限'],
    'alert-logs.html': ['../spec/req10.html', 'API 与模型权限']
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

  function linkHtml(href, label, child) {
    return '<a class="ry-nav__item' + (child ? ' ry-nav__system-child' : '') + '" data-page="' + href + '" href="' + href + '"' + (page === href ? ' aria-current="page"' : '') + '>' + esc(label) + '</a>';
  }

  function navHtml() {
    return groupsOrder.map((group) => {
      const items = entries.filter((e) => e[2] === group);
      const seen = {};
      const body = items.map((item) => {
        const parent = item[3];
        if (!parent) return linkHtml(item[0], item[1], false);
        if (seen[parent]) return '';
        seen[parent] = true;
        const children = items.filter((e) => e[3] === parent);
        const open = children.some((e) => e[0] === page);
        return '<div class="ry-nav__fold ry-nav__fold--sub' + (open ? ' has-active' : '') + '">' +
          '<button type="button" class="ry-nav__toggle" aria-expanded="' + (open ? 'true' : 'false') + '"><span class="ry-nav__toggle-label">' + esc(parent) + '</span><i class="ry-nav__chevron" aria-hidden="true"></i></button>' +
          '<div class="ry-nav__fold-body"' + (open ? '' : ' hidden') + '>' +
          children.map((e) => linkHtml(e[0], e[1], true)).join('') +
          '</div></div>';
      }).join('');
      // 分组下只有一个普通菜单时，不再套一层分组标题，避免「总览 / 概览」双层导航
      const plain = items.filter((e) => !e[3]);
      const parents = [...new Set(items.map((e) => e[3]).filter(Boolean))];
      if (plain.length === 1 && parents.length === 0) {
        return '<div class="ry-nav__group">' + linkHtml(plain[0][0], plain[0][1], false) + '</div>';
      }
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
  menu.addEventListener('click', (event) => {
    const toggle = event.target.closest('.ry-nav__toggle');
    if (!toggle || !menu.contains(toggle)) return;
    const body = toggle.parentElement.querySelector('.ry-nav__fold-body');
    const expanded = toggle.getAttribute('aria-expanded') === 'true';
    toggle.setAttribute('aria-expanded', String(!expanded));
    if (body) body.hidden = expanded;
  });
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
    menu.querySelectorAll('.ry-nav__fold').forEach(fold => {
      fold.hidden = !Array.from(fold.querySelectorAll('a')).some(a => !a.hidden);
    });
    menu.querySelectorAll('.ry-nav__group').forEach(group => {
      const links = Array.from(group.querySelectorAll('a'));
      const visibleLinks = links.filter((a) => !a.hidden);
      const visibleFolds = Array.from(group.querySelectorAll('.ry-nav__fold')).filter((f) => !f.hidden);
      group.hidden = !visibleLinks.length;
      const title = group.querySelector(':scope > .ry-nav__title');
      // 可见菜单只剩一项且无折叠子菜单时，隐藏分组标题，避免「总览 / 概览」这类双层导航
      if (title) title.hidden = visibleLinks.length === 1 && visibleFolds.length === 0;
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
  function mountListPagers() {
    document.querySelectorAll('#ry-demo-page .console table.ry-table').forEach((table) => {
      if (table.dataset.pagerReady || table.closest('dialog')) return;
      const body = table.tBodies[0];
      if (!body) return;
      const probe = body.querySelector('td');
      if (probe && probe.querySelector('input, select, textarea')) return;
      table.dataset.pagerReady = '1';
      table.dataset.page = '1';
      table.dataset.pageSize = table.dataset.pageSize || '10';
      const bar = document.createElement('div');
      bar.className = 'ry-pager ry-standard-pager';
      bar.innerHTML = '<span class="ry-pager__sum" data-sum></span><div class="ry-pager__nav"><select class="ry-input ry-standard-pager__size" aria-label="每页条数"><option value="10">10 条/页</option><option value="20">20 条/页</option><option value="50">50 条/页</option></select><button type="button" class="ry-page__btn" data-dir="-1">上一页</button><span data-pages></span><button type="button" class="ry-page__btn" data-dir="1">下一页</button></div>';
      (table.closest('.ry-table__wrap') || table).insertAdjacentElement('afterend', bar);
      const paint = () => {
        const size = Number(table.dataset.pageSize || 10);
        const rows = [...body.rows].filter((row) => !row.hidden && !row.classList.contains('filtered-out'));
        const pages = Math.max(1, Math.ceil(rows.length / size));
        let page = Number(table.dataset.page || 1);
        if (page > pages) page = pages;
        if (page < 1) page = 1;
        table.dataset.page = String(page);
        body.querySelectorAll('tr').forEach((row) => row.classList.remove('gw-page-hide'));
        rows.forEach((row, index) => {
          const on = index >= (page - 1) * size && index < page * size;
          row.classList.toggle('gw-page-hide', !on);
        });
        const from = rows.length ? (page - 1) * size + 1 : 0;
        const to = Math.min(page * size, rows.length);
        bar.querySelector('[data-sum]').textContent = '第 ' + from + '–' + to + ' 条，共 ' + rows.length + ' 条';
        bar.querySelector('[data-pages]').textContent = page + ' / ' + pages;
        bar.querySelector('[data-dir="-1"]').disabled = page <= 1;
        bar.querySelector('[data-dir="1"]').disabled = page >= pages;
      };
      bar.querySelector('select').value = table.dataset.pageSize;
      bar.querySelector('select').addEventListener('change', (event) => {
        table.dataset.pageSize = event.target.value;
        table.dataset.page = '1';
        paint();
      });
      bar.querySelectorAll('[data-dir]').forEach((btn) => btn.addEventListener('click', () => {
        table.dataset.page = String(Number(table.dataset.page) + Number(btn.dataset.dir));
        paint();
      }));
      new MutationObserver(paint).observe(body, { childList: true });
      table._gwPaint = paint;
      paint();
    });
  }
  function repaintLists() {
    document.querySelectorAll('table[data-pager-ready]').forEach((table) => table._gwPaint && table._gwPaint());
  }
  document.addEventListener('demo-role-changed', repaintLists);
  document.addEventListener('gw-list-changed', () => { mountListPagers(); repaintLists(); });
  document.addEventListener('change', (event) => {
    if (event.target.closest('.ry-pager')) return;
    document.querySelectorAll('table[data-pager-ready]').forEach((table) => { table.dataset.page = '1'; });
    repaintLists();
  });
  document.addEventListener('click', (event) => {
    if (event.target.closest('.ry-pager')) return;
    requestAnimationFrame(repaintLists);
  });
  render();
  mountListPagers();
})();
