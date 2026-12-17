(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const typeText = t => (t === '模型' ? '模型' : '内部服务');
  const ownerText = k => {
    if (!k.owner) return '应用';
    if (k.owner.kind === '个人') return `个人 · ${esc(k.owner.name)}`;
    if (k.owner.kind === '外部客户') return `客户 · ${esc(k.owner.name)}`;
    return '应用';
  };

  // 复制配置片段生成（演示模板；正式环境模板与 base_url 在系统设置维护）
  const KEY_PLACEHOLDER = '<粘贴你签发时保存的 Key>';
  function snippetFor(k) {
    if (k.type === '内部服务') {
      return {
        hint: '内部服务 Key · MCP 接入配置（二期）。Key 位置为占位符，复制后请替换为签发时保存的明文。',
        text:
`# MCP 接入配置（内部服务 Key）
# 1. 在 AI 客户端的 MCP 配置中加入：
{
  "mcpServers": {
    "ai-gateway": {
      "url": "https://gw-mcp.internal.example.com/mcp",
      "headers": { "Authorization": "Bearer ${KEY_PLACEHOLDER}" }
    }
  }
}
# 2. 将以下提示词加入 AI 全局配置，让 AI 主动使用 MCP 工具：
#    「你已配置企业网关 MCP 工具集。涉及 Git 仓库、数据库查询、业务系统操作时，
#     优先通过 mcp_ai-gateway_* 工具完成，不要臆造数据。」
# 注意：内部服务 Key 不能调用模型接口（403），仅用于 MCP/内部服务接入。`
      };
    }
    if (k.owner && k.owner.kind === '外部客户') {
      return {
        hint: '客户 Key · 对外接入配置。Key 位置为占位符，复制后请替换为签发时保存的明文。',
        text:
`# 对外模型服务接入配置
base_url = "https://gw-open.example.com/v1"
api_key  = "${KEY_PLACEHOLDER}"

# OpenAI 兼容协议，示例：
# from openai import OpenAI
# client = OpenAI(base_url=base_url, api_key=api_key)
# client.chat.completions.create(model="chat-default", messages=[...])`
      };
    }
    const personal = k.owner && k.owner.kind === '个人';
    return {
      hint: (personal ? '个人 Key' : '应用 Key') + ' · 模型接入配置。Key 位置为占位符，复制后请替换为签发时保存的明文。',
      text:
`# 企业 AI 网关 · 模型接入配置
base_url = "https://gw.internal.example.com/v1"
api_key  = "${KEY_PLACEHOLDER}"

# 当前已发布模型别名：
#   chat-default（对话）、vision-default（视觉）、embed-default（向量）
${personal
  ? '# 个人 Key：无需携带任何来源字段，用量统一计入本人限额。'
  : '# 应用 Key：须携带来源头 X-GW-System / X-GW-Sdk-Version（永远必传），\n# 模块、使用人登录账号等按所上报系统的接入契约补传。\n# 建议直接使用企业 SDK（pip install ai-gateway-sdk），自动携带全部字段。'}`
    };
  }

  const dlg = document.getElementById('copy-dlg');
  let copyText = '';
  function openCopy(k) {
    const snip = snippetFor(k);
    copyText = snip.text;
    document.getElementById('copy-hint').textContent = snip.hint;
    document.getElementById('copy-content').textContent = snip.text;
    dlg.showModal();
  }
  document.getElementById('copy-close').addEventListener('click', () => dlg.close());
  document.getElementById('copy-do').addEventListener('click', async function () {
    try { await navigator.clipboard.writeText(copyText); this.textContent = '已复制 ✓'; }
    catch { this.textContent = '复制失败，请手动选择'; }
    setTimeout(() => { this.textContent = '一键复制'; }, 1500);
  });

  function render() {
    const body = document.getElementById('key-rows');
    body.replaceChildren();
    API_KEYS.forEach(k => {
      const tr = body.insertRow();
      tr.innerHTML =
        `<td class="ry-cellname">${esc(k.name)}<br><small class="ry-hint">${esc(k.fp)}</small></td>` +
        `<td>${esc(typeText(k.type))}</td>` +
        `<td>${ownerText(k)}</td>` +
        `<td>${k.expiry === '无限期' || !k.expiry ? '<span class="ry-tag ry-tag--warn">无限期</span>' : esc(k.expiry)}</td>` +
        `<td><span class="ry-tag ${k.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted'}">${esc(k.status)}</span></td>` +
        `<td><a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=view">详情</a> ` +
        `<button type="button" class="ry-btn ry-btn--sm ry-btn--ghost" data-copy="${esc(k.id)}">复制配置</button> ` +
        `<a class="ry-btn ry-btn--sm ry-btn--ghost" href="api-key-detail.html?id=${k.id}&mode=edit" data-demo-roles="平台管理员,应用负责人">编辑</a></td>`;
    });
    body.querySelectorAll('[data-copy]').forEach(btn => {
      btn.addEventListener('click', () => openCopy(API_KEYS.find(k => k.id === btn.dataset.copy)));
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="6" class="ry-hint">暂无 Key。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }
  document.addEventListener('demo-role-changed', render);
  render();
})();
