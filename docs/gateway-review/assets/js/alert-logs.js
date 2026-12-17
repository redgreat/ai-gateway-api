// 预警日志（示例数据）。每次推送（含失败、测试）写一条：对象快照 / 类型 / 文本摘要 / 状态 / 渠道响应。
const alertLogDefaults = [
  { time: '2026-11-27 09:00:12', sender: '网关运维群', channel: '企业微信群', type: 'Key 到期提醒', summary: '【Key 到期提醒】「示例科技 模型 Key」（gw_••••B34）将于 2026-12-11 到期，请及时轮换。', status: '成功', response: 'errcode: 0' },
  { time: '2026-11-27 09:00:12', sender: '应用负责人通知群', channel: '企业微信群', type: 'Key 到期提醒', summary: '【Key 到期提醒】「示例科技 模型 Key」（gw_••••B34）将于 2026-12-11 到期，请及时轮换。', status: '失败', response: 'errcode: 93000, errmsg: invalid webhook key' },
  { time: '2026-11-26 10:15:44', sender: '网关运维群', channel: '企业微信群', type: '个人 Key 滥用预警', summary: '【个人 Key 滥用预警】「张三 个人 Key」近 7 天带系统字段调用占比 62%（阈值 30%），疑似配到业务系统使用，请改签应用 Key。', status: '成功', response: 'errcode: 0' },
  { time: '2026-11-25 16:20:03', sender: '网关运维群', channel: '企业微信群', type: '测试', summary: '【测试】预警对象「网关运维群」配置验证消息。', status: '成功', response: 'errcode: 0' },
  { time: '2026-11-24 09:00:08', sender: '网关运维群', channel: '企业微信群', type: 'Key 到期提醒', summary: '【Key 到期提醒】「周宁 个人 Key」（gw_••••D81）将于 2026-12-08 到期，请及时轮换。', status: '成功', response: 'errcode: 0' }
];
window.ALERT_LOGS = JSON.parse(sessionStorage.getItem('gw-alert-logs-v1') || 'null') || alertLogDefaults;

(() => {
  const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const body = document.getElementById('log-rows');
  const fType = document.getElementById('f-type');
  const fStatus = document.getElementById('f-status');

  function render() {
    body.replaceChildren();
    const rows = ALERT_LOGS.filter(r =>
      (!fType.value || r.type === fType.value) && (!fStatus.value || r.status === fStatus.value)
    );
    rows.forEach(r => {
      const tr = body.insertRow();
      tr.dataset.note = `发送时间：${r.time}\n预警对象：${r.sender}\n渠道：${r.channel}\n预警类型：${r.type}\n状态：${r.status}\n渠道响应：${r.response}\n\n内容全文：\n${r.summary}`;
      tr.innerHTML =
        `<td>${esc(r.time)}</td>` +
        `<td class="ry-cellname">${esc(r.sender)}</td>` +
        `<td>${esc(r.channel)}</td>` +
        `<td>${esc(r.type)}</td>` +
        `<td style="max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.summary)}</td>` +
        `<td><span class="ry-tag ${r.status === '成功' ? 'ry-tag--ok' : 'ry-tag--warn'}">${esc(r.status)}</span></td>` +
        `<td><small class="ry-hint">${esc(r.response)}</small></td>`;
    });
    if (!rows.length) body.innerHTML = '<tr><td colspan="7" class="ry-hint">无匹配记录。</td></tr>';
    document.dispatchEvent(new CustomEvent('gw-list-changed'));
  }
  fType.addEventListener('change', render);
  fStatus.addEventListener('change', render);
  render();
})();
