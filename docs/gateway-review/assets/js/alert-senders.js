// 预警对象（示例数据，保存写入 sessionStorage）。参考 dbadmin alert_sender 模式：
// 名称 / 渠道类型（一期仅企业微信群机器人）/ 群 webhook key / 启用 / 备注；测试发送验证配置。
const senderDefaults = [
  { id: 'as1', name: '网关运维群', channel: 'WECOM_GROUP', target: '693a91f6-7aaa-4bbb-8ccc-dddddddddddd', status: '启用', remark: '平台管理员值班群', created: '2026-11-20 10:32' },
  { id: 'as2', name: '应用负责人通知群', channel: 'WECOM_GROUP', target: '7c1e2f88-1111-2222-3333-eeeeeeeeeeee', status: '停用', remark: '二期启用', created: '2026-11-25 16:08' }
];
const readSenderStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.ALERT_SENDERS = readSenderStore('gw-alert-senders-v1', senderDefaults);
window.saveSenders = () => sessionStorage.setItem('gw-alert-senders-v1', JSON.stringify(ALERT_SENDERS));

(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const channelText = c => (c === 'WECOM_GROUP' ? '企业微信群' : c);
  const maskTarget = t => (t.length > 12 ? `${t.slice(0, 8)}…${t.slice(-4)}` : t);
  const body = document.getElementById('sender-rows');
  const dlg = document.getElementById('sender-dlg');
  const form = document.getElementById('sender-form');
  const canEdit = () => (by('ry-demo-role') || {}).value === '平台管理员';
  let editingId = null;

  function render() {
    body.replaceChildren();
    ALERT_SENDERS.forEach(row => {
      const tr = body.insertRow();
      tr.innerHTML =
        `<td class="ry-cellname">${esc(row.name)}</td>` +
        `<td>${esc(channelText(row.channel))}</td>` +
        `<td><code>${esc(maskTarget(row.target))}</code></td>` +
        `<td><span class="ry-tag ${row.status === '启用' ? 'ry-tag--ok' : 'ry-tag--muted'}">${esc(row.status)}</span></td>` +
        `<td>${esc(row.remark || '—')}</td>` +
        `<td><button type="button" class="ry-btn ry-btn--sm ry-btn--ghost" data-test="${esc(row.id)}">测试发送</button> ` +
        (canEdit() ? `<button type="button" class="ry-btn ry-btn--sm ry-btn--ghost" data-edit="${esc(row.id)}">编辑</button>` : '') +
        `</td>`;
    });
    if (!body.rows.length) body.innerHTML = '<tr><td colspan="6" class="ry-hint">暂无预警对象。</td></tr>';
    body.querySelectorAll('[data-test]').forEach(btn => btn.addEventListener('click', function () {
      const row = ALERT_SENDERS.find(x => x.id === btn.dataset.test);
      this.textContent = '已发送 ✓';
      setTimeout(() => { this.textContent = '测试发送'; }, 1500);
      // 演示：真实环境写入预警日志（类型：测试）并推送企业微信
      alert(`已向「${row.name}」推送测试消息（演示环境不实际发送）。\n发送记录可在「监控与审计 · 预警日志」查看。`);
    }));
    body.querySelectorAll('[data-edit]').forEach(btn => btn.addEventListener('click', () => openEdit(btn.dataset.edit)));
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }

  function openEdit(id) {
    editingId = id || null;
    const row = id ? ALERT_SENDERS.find(x => x.id === id) : null;
    document.getElementById('sender-dlg-title').textContent = row ? '编辑预警对象' : '新增预警对象';
    form.name.value = row ? row.name : '';
    form.channel.value = row ? row.channel : 'WECOM_GROUP';
    form.target.value = row ? row.target : '';
    form.status.value = row ? row.status : '启用';
    form.remark.value = row ? (row.remark || '') : '';
    dlg.showModal();
  }

  document.getElementById('sender-add').addEventListener('click', () => openEdit(null));
  form.addEventListener('submit', ev => {
    ev.preventDefault();
    // webhook 完整地址自动提取 key
    let target = form.target.value.trim();
    const m = target.match(/key=([0-9a-f-]{8,})/i);
    if (m) target = m[1];
    const data = { name: form.name.value.trim(), channel: form.channel.value, target, status: form.status.value, remark: form.remark.value.trim() };
    if (!data.name || !data.target) return;
    if (editingId) Object.assign(ALERT_SENDERS.find(x => x.id === editingId), data);
    else ALERT_SENDERS.push({ id: 'as' + (Math.max(0, ...ALERT_SENDERS.map(x => Number(x.id.slice(2)))) + 1), created: new Date().toISOString().slice(0, 16).replace('T', ' '), ...data });
    saveSenders();
    dlg.close();
    render();
  });

  document.addEventListener('demo-role-changed', render);
  render();
})();
