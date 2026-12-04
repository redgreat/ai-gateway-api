(() => {
  // API 地址：登记网关对外接入地址与文档入口，仅供控制台/文档站展示。
  const COLORS = {
    blue: '#3b82f6', green: '#22c55e', cyan: '#06b6d4', purple: '#8b5cf6',
    pink: '#ec4899', red: '#ef4444', orange: '#f97316', amber: '#f59e0b',
    yellow: '#eab308', lime: '#84cc16', teal: '#14b8a6', indigo: '#6366f1',
    violet: '#a855f7', slate: '#64748b'
  };
  const COLOR_NAMES = {
    blue: '蓝', green: '绿', cyan: '青', purple: '紫', pink: '粉', red: '红',
    orange: '橙', amber: '琥珀', yellow: '黄', lime: '黄绿', teal: '蓝绿',
    indigo: '靛蓝', violet: '紫罗兰', slate: '石板'
  };
  const seed = [
    { id: 1, url: 'https://gw.example.com/v1', route: '默认接入', description: '生产环境，供内部应用与外部客户调用', color: 'blue' },
    { id: 2, url: 'https://gw-backup.example.com/v1', route: '备用接入', description: '主地址故障时切换，鉴权方式一致', color: 'cyan' },
    { id: 3, url: 'https://docs.example.com/api', route: '开发文档', description: '接口说明、错误码与调用示例', color: 'purple' }
  ];
  let items = seed.map(item => ({ ...item }));
  const rows = document.getElementById('api-rows');
  const empty = document.getElementById('api-empty');
  const selected = new Set();
  let editingId = null;
  let deleteIds = [];

  const colorSelect = document.getElementById('api-color');
  Object.entries(COLOR_NAMES).forEach(([value, name]) => colorSelect.add(new Option(name, value)));

  function render() {
    rows.replaceChildren();
    items.forEach(item => {
      const tr = rows.insertRow();
      const cell = tr.insertCell();
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'api-check';
      box.checked = selected.has(item.id);
      box.setAttribute('aria-label', '选择 ' + item.route);
      box.addEventListener('change', () => {
        if (box.checked) selected.add(item.id); else selected.delete(item.id);
        syncSelection();
      });
      cell.append(box);
      tr.insertCell().innerHTML = '<code class="ry-code"></code>';
      tr.cells[1].querySelector('code').textContent = item.url;
      tr.insertCell().textContent = item.route;
      tr.insertCell().textContent = item.description;
      tr.insertCell().innerHTML = '<span><i style="display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px;background:' + COLORS[item.color] + '"></i>' + COLOR_NAMES[item.color] + '</span>';
      const acts = tr.insertCell();
      acts.className = 'ry-tbl-act';
      const edit = document.createElement('button');
      edit.type = 'button';
      edit.className = 'ry-btn ry-btn--sm';
      edit.textContent = '编辑';
      edit.addEventListener('click', () => openDialog(item));
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'ry-btn ry-btn--sm ry-btn--ghost';
      del.textContent = '删除';
      del.addEventListener('click', () => confirmDelete([item.id], '删除后调用方将无法在控制台看到该入口，不影响已下发的 Key 与调用。'));
      acts.append(edit, del);
    });
    empty.hidden = items.length > 0;
    syncSelection();
  }

  function syncSelection() {
    document.getElementById('api-selected').textContent = selected.size;
    const all = document.getElementById('api-check-all');
    all.checked = items.length > 0 && selected.size === items.length;
    all.indeterminate = selected.size > 0 && selected.size < items.length;
  }

  document.getElementById('api-check-all').addEventListener('change', event => {
    selected.clear();
    if (event.target.checked) items.forEach(item => selected.add(item.id));
    render();
  });

  const dialog = document.getElementById('api-dialog');
  const form = document.getElementById('api-form');
  function openDialog(item) {
    editingId = item ? item.id : null;
    document.getElementById('api-dialog-title').textContent = item ? '编辑 API 快捷入口' : '新增 API 快捷入口';
    form.reset();
    if (item) {
      form.elements.url.value = item.url;
      form.elements.route.value = item.route;
      form.elements.description.value = item.description;
      form.elements.color.value = item.color;
    }
    dialog.showModal();
  }
  document.getElementById('api-add').addEventListener('click', () => openDialog(null));
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    if (editingId) {
      const item = items.find(row => row.id === editingId);
      Object.assign(item, data);
    } else {
      items.push({ id: Math.max(0, ...items.map(row => row.id)) + 1, ...data });
    }
    dialog.close();
    render();
    result('已保存到当前页面，点击「保存设置」后生效。');
  });

  const deleteDialog = document.getElementById('api-delete');
  function confirmDelete(ids, text) {
    deleteIds = ids;
    document.getElementById('api-delete-text').textContent = text;
    deleteDialog.showModal();
  }
  document.getElementById('api-batch-delete').addEventListener('click', () => {
    if (!selected.size) return result('请先勾选要删除的地址。');
    confirmDelete([...selected], '将删除选中的 ' + selected.size + ' 个 API 地址，删除后调用方将无法在控制台看到这些入口。');
  });
  document.getElementById('api-delete-confirm').addEventListener('click', () => {
    items = items.filter(item => !deleteIds.includes(item.id));
    selected.clear();
    deleteDialog.close();
    render();
    result('已删除，点击「保存设置」后生效。');
  });

  document.getElementById('api-save').addEventListener('click', () => {
    result('API 地址设置已保存到当前页面内存；刷新即恢复，不影响真实配置。');
  });
  document.getElementById('api-enabled').addEventListener('change', event => {
    result(event.target.checked ? '已在控制台展示 API 地址。' : '已关闭控制台的 API 地址展示，地址本身仍可访问。');
  });

  function result(text) {
    const out = document.getElementById('api-result');
    out.textContent = text;
    out.hidden = false;
  }

  render();
})();
