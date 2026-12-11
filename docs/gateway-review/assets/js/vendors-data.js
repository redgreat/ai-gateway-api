// 渠道（示例数据，保存后写入 sessionStorage）。
// 渠道有两个互不替代的维度：
//   管理状态 status：待验证 → 启用 → 已停用 → 可重新启用。待验证不参与调度；已停用后其上游模型全部退出候选调度、不能被新引用、停止探测。
//   运行状态 health：健康 / 降级 / 异常 / 熔断中，由网关探测自动得出，不可人工改。
// 上游模型 enabled 为单个上游模型的开关；停用渠道或停用上游模型前，须保证引用它的每个已发布别名仍有其他可用候选。
const vendorDefaults = [
  {
    id: 'vendor-01', name: '阿里云百炼', proto: 'OpenAI Compatible', endpoint: 'https://dashscope.aliyuncs.com/compatible-mode/v1', secretRef: 'ref-01', status: '启用', tested: true,
    health: { score: 98, status: '健康', tagCls: 'ry-tag--ok', window: '近 60 分钟 60 次探测，成功 59 次', latency: '182 ms', lastProbe: '11-27 10:42', lastFail: '11-27 09:18 · 超时' },
    usage: { billing: 'TokenPlan 预付套餐', left: '待接入', used: '待接入', source: '后台任务定时拉取（后期开发）' },
    upstream: [
      { model: 'qwen-max', caps: '对话 / 流式 / 工具调用', enabled: true },
      { model: 'qwen-vl-max', caps: '视觉理解 / 流式', enabled: true }
    ]
  },
  {
    id: 'vendor-02', name: 'DeepSeek 开放平台', proto: 'OpenAI Compatible', endpoint: 'https://api.deepseek.com/v1', secretRef: 'ref-02', status: '启用', tested: true,
    health: { score: 95, status: '健康', tagCls: 'ry-tag--ok', window: '近 60 分钟 60 次探测，成功 57 次', latency: '410 ms', lastProbe: '11-27 10:42', lastFail: '11-26 22:04 · 超时' },
    usage: { billing: '按 Token 结算（充值余额）', left: '待接入', used: '待接入', source: '后台任务定时拉取（后期开发）' },
    upstream: [
      { model: 'deepseek-chat', caps: '对话 / 流式 / 工具调用', enabled: true }
    ]
  },
  {
    id: 'vendor-03', name: '小米 TokenPlan', proto: '私有协议', endpoint: 'https://api.xiaomi-tokenplan.cn/v1', secretRef: 'ref-03', status: '启用', tested: true,
    health: { score: 83, status: '降级', tagCls: 'ry-tag--warn', window: '近 60 分钟 60 次探测，成功 50 次', latency: '630 ms', lastProbe: '11-27 10:42', lastFail: '11-27 10:31 · 5xx' },
    usage: { billing: '包月套餐', left: '待接入', used: '待接入', source: '后台任务定时拉取（后期开发）' },
    upstream: [
      { model: 'qwen-equivalent', caps: '对话 / 流式', enabled: true },
      { model: '语音转写', caps: '语音转写', enabled: true }
    ]
  },
  {
    id: 'vendor-04', name: '线路 B', proto: 'OpenAI Compatible', endpoint: 'https://line-b.example.internal/v1', secretRef: 'ref-04', status: '启用', tested: true,
    health: { score: 97, status: '健康', tagCls: 'ry-tag--ok', window: '近 60 分钟 60 次探测，成功 58 次', latency: '220 ms', lastProbe: '11-27 10:42', lastFail: '11-25 03:12 · 超时' },
    usage: { billing: '按量付费', left: '待接入', used: '待接入', source: '后台任务定时拉取（后期开发）' },
    upstream: [
      { model: 'vision-default', caps: '视觉理解 / 流式', enabled: true }
    ]
  },
  {
    id: 'vendor-05', name: '火山方舟', proto: 'OpenAI Compatible', endpoint: 'https://ark.cn-beijing.volces.com/api/v3', secretRef: 'ref-05', status: '待验证', tested: false,
    health: { score: null, status: '未探测', tagCls: 'ry-tag--muted', window: '尚未通过连通性测试', latency: '—', lastProbe: '—', lastFail: '—' },
    usage: { billing: '按 Token 结算', left: '待接入', used: '待接入', source: '后台任务定时拉取（后期开发）' },
    upstream: []
  }
];
const readVendorStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.VENDORS = readVendorStore('gw-vendors-v1', vendorDefaults);
window.saveVendors = () => sessionStorage.setItem('gw-vendors-v1', JSON.stringify(VENDORS));
window.VENDOR_STATUSES = ['待验证', '启用', '已停用'];
window.vendorById = id => VENDORS.find(v => v.id === id);
window.vendorByName = name => VENDORS.find(v => v.name === name);
// 候选字符串「渠道 · 上游模型」拆分
window.splitCandidate = s => { const i = s.indexOf(' · '); return i < 0 ? { vendor: s, model: '' } : { vendor: s.slice(0, i), model: s.slice(i + 3) }; };
// 某候选当前是否可调度：渠道启用且上游模型启用
window.candidateAvailable = cand => {
  const { vendor, model } = splitCandidate(cand);
  const v = vendorByName(vendor);
  if (!v || v.status !== '启用') return false;
  const u = v.upstream.find(x => x.model === model);
  return !!(u && u.enabled);
};
// 引用某渠道（或其某个上游模型）的已发布别名
window.vendorRefs = (vendorName, model) => (window.MODELS || []).filter(m => m.status === '已发布' && m.chain.some(c => {
  const p = splitCandidate(c.vendor);
  return p.vendor === vendorName && (!model || p.model === model);
}));
// 若把某渠道（或其某个上游模型）从调度中移除，哪些已发布别名会没有任何可用候选
window.vendorStrandedAliases = (vendorName, model) => vendorRefs(vendorName, model).filter(m => !m.chain.some(c => {
  const p = splitCandidate(c.vendor);
  if (p.vendor === vendorName && (!model || p.model === model)) return false;
  return candidateAvailable(c.vendor);
}));
window.vendorTransitionError = function (vendor, next) {
  const cur = vendor ? vendor.status : '待验证';
  if (cur === next) return '';
  if (next === '启用' && vendor && !vendor.tested) return `「${vendor.name}」尚未通过连通性测试，请先在详情页「测试连接」成功后再启用。`;
  if (next === '已停用') {
    if (cur === '待验证') return '待验证的渠道无需停用，直接删除即可。';
    const stranded = vendorStrandedAliases(vendor.name);
    if (stranded.length) return `不能停用「${vendor.name}」：模型别名 ${stranded.map(m => m.alias).join('、')} 停用后将没有可用候选，请先在「模型」页为这些别名补充其他渠道的候选。`;
  }
  if (next === '待验证' && cur !== '待验证') return '已启用过的渠道不能退回待验证。';
  return '';
};
window.upstreamDisableError = function (vendor, model) {
  const stranded = vendorStrandedAliases(vendor.name, model);
  return stranded.length ? `不能停用上游模型「${model}」：模型别名 ${stranded.map(m => m.alias).join('、')} 将没有可用候选，请先补充其他候选。` : '';
};
