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
  typeSel.value = savedType;

  // 所属：应用 / 个人（绑员工）/ 客户（绑客户）
  const kindSel = $('k-owner-kind');
  const savedKind = key && key.owner ? key.owner.kind : '应用';
  kindSel.value = ['应用', '个人', '客户'].includes(savedKind) ? savedKind : '应用';
  const staffSel = $('k-staff');
  const custSel = $('k-customer');
  if (key && key.owner && key.owner.kind === '个人') staffSel.value = key.owner.name;
  if (key && key.owner && (key.owner.kind === '客户' || key.owner.kind === '外部客户')) custSel.value = key.owner.name;
  if (key && key.customer) custSel.value = key.customer;
  function syncOwnerRows() {
    $('k-row-staff').hidden = kindSel.value !== '个人';
    $('k-row-customer').hidden = kindSel.value !== '客户';
  }
  kindSel.addEventListener('change', syncOwnerRows);
  syncOwnerRows();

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
      : '给内部服务用（二期 MCP 接入）。禁止调用模型接口（403）。';
  }
  typeSel.addEventListener('change', refreshScope);
  refreshScope();

  ['k-name', 'k-type', 'k-owner-kind', 'k-staff', 'k-customer', 'k-expiry-mode', 'k-expiry', 'k-ip', 'k-status'].forEach(x => { $(x).disabled = !canEdit; });
  if (key) { typeSel.disabled = true; kindSel.disabled = true; staffSel.disabled = true; custSel.disabled = true; }
  $('k-save').hidden = !canEdit;

  // 签发确认框：片段模板与 keys.js 列表复制同版式，但嵌入真实 Key（唯一明文时刻）
  function issuedSnippet(type, kind, plaintext) {
    if (type === '内部服务') {
      return `# MCP 接入配置（内部服务 Key）
# 1. 在 AI 客户端的 MCP 配置中加入：
{
  "mcpServers": {
    "ai-gateway": {
      "url": "https://gw-mcp.internal.example.com/mcp",
      "headers": { "Authorization": "Bearer ${plaintext}" }
    }
  }
}
# 2. 将以下提示词加入 AI 全局配置，让 AI 主动使用 MCP 工具：
#    「你已配置企业网关 MCP 工具集。涉及 Git 仓库、数据库查询、业务系统操作时，
#     优先通过 mcp_ai-gateway_* 工具完成，不要臆造数据。」
# 注意：内部服务 Key 不能调用模型接口（403），仅用于 MCP/内部服务接入。`;
    }
    if (kind === '客户') {
      return `# 对外模型服务接入配置
base_url = "https://gw-open.example.com/v1"
api_key  = "${plaintext}"

# OpenAI 兼容协议，示例：
# from openai import OpenAI
# client = OpenAI(base_url=base_url, api_key=api_key)
# client.chat.completions.create(model="chat-default", messages=[...])`;
    }
    const personal = kind === '个人';
    return `# 企业 AI 网关 · 模型接入配置
base_url = "https://gw.internal.example.com/v1"
api_key  = "${plaintext}"

# 当前已发布模型别名：
#   chat-default（对话）、vision-default（视觉）、embed-default（向量）
${personal
  ? '# 个人 Key：无需携带任何来源字段，用量统一计入本人限额。'
  : '# 应用 Key：须携带来源头 X-GW-System / X-GW-Sdk-Version（永远必传），\n# 模块、使用人登录账号等按所上报系统的接入契约补传。\n# 建议直接使用企业 SDK（pip install ai-gateway-sdk），自动携带全部字段。'}`;
  }

  const dlg = $('issued-dlg');
  $('issued-close').addEventListener('click', () => { dlg.close(); location.href = 'keys.html'; });
  $('issued-copy').addEventListener('click', async function () {
    try { await navigator.clipboard.writeText($('issued-content').textContent); this.textContent = '已复制 ✓'; }
    catch { this.textContent = '复制失败，请手动选择'; }
    setTimeout(() => { this.textContent = '一键复制接入配置'; }, 1500);
  });

  $('k-save').addEventListener('click', () => {
    const out = $('k-output');
    const name = $('k-name').value.trim();
    if (!name) { out.textContent = '保存被拒绝：名称必填。'; return; }
    if (!typeSel.value) { out.textContent = '保存被拒绝：请选择类型。'; return; }
    if (kindSel.value === '个人' && !staffSel.value) { out.textContent = '保存被拒绝：个人 Key 必须绑定员工。'; return; }
    if (kindSel.value === '客户' && !custSel.value) { out.textContent = '保存被拒绝：客户 Key 必须绑定客户。'; return; }
    if (modeSel.value === '到期日' && !dateInput.value) { out.textContent = '保存被拒绝：请填写到期日，或改为无限期。'; return; }
    const owner = kindSel.value === '个人'
      ? { kind: '个人', name: staffSel.value }
      : kindSel.value === '客户'
        ? { kind: '外部客户', name: custSel.value }
        : { kind: '应用', name: '' };
    const data = {
      name, type: typeSel.value, owner,
      expiry: modeSel.value === '无限期' ? '无限期' : dateInput.value,
      customer: kindSel.value === '客户' ? custSel.value : '', ip: $('k-ip').value.trim(), status: $('k-status').value,
      group: '', individual: [], rpm: '', tpm: ''
    };
    if (key) {
      // 编辑：类型与所属不可改，直接保存回列表
      Object.assign(key, { name: data.name, expiry: data.expiry, ip: data.ip, status: data.status });
      saveKeys();
      location.href = 'keys.html';
      return;
    }
    const plaintext = 'sk-gw-' + Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10);
    API_KEYS.push({
      id: 'k' + (Math.max(0, ...API_KEYS.map(k => Number(k.id.slice(1)))) + 1),
      fp: 'gw_••••' + plaintext.slice(-3).toUpperCase(), used: '¥0.00', ...data
    });
    saveKeys();
    // 签发成功确认框：嵌入真实 Key 的完整片段，唯一明文时刻
    $('issued-content').textContent = issuedSnippet(typeSel.value, kindSel.value, plaintext);
    dlg.showModal();
  });
})();
