// 模型别名（示例数据，保存后写入 sessionStorage）。
// 状态生命周期与价格策略一致：草稿 → 已发布 → 已停用 → 可重新发布。
//   草稿：未对应用暴露，调用返回「模型不存在」；可改可删。
//   已发布：可被分组 / Key 授权并调用；发布前须至少 1 个可用候选、已选已发布的计价策略；不能退回草稿。
//   已停用：调用返回「模型已停用」，全部模型转发 Key 都不能再调；历史账单不变。
const modelDefaults = [
  {
    alias: 'chat-default', policy: 'p1', status: '已发布', affinity: true,
    chain: [
      { rank: 1, weight: 70, vendor: '阿里云百炼 · qwen-max', quota: 'TokenPlan 预付套餐', retry: 2, cond: '额度耗尽' },
      { rank: 1, weight: 30, vendor: '小米 TokenPlan · qwen-equivalent', quota: '包月', retry: 2, cond: '故障熔断' },
      { rank: 2, weight: 100, vendor: 'DeepSeek 开放平台 · deepseek-chat', quota: '按量付费（无上限）', retry: 1, cond: '' }
    ]
  },
  {
    alias: 'vision-default', policy: 'p2', status: '已发布', affinity: false,
    chain: [
      { rank: 1, weight: 100, vendor: '线路 B · vision-default', quota: '按量付费', retry: 1, cond: '故障熔断' }
    ]
  },
  {
    alias: 'embed-default', policy: '', status: '草稿', affinity: false,
    chain: []
  }
];
const readModelStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.MODELS = readModelStore('gw-models-v1', modelDefaults);
window.saveModels = () => sessionStorage.setItem('gw-models-v1', JSON.stringify(MODELS));
window.MODEL_STATUSES = ['草稿', '已发布', '已停用'];
window.modelByAlias = alias => MODELS.find(m => m.alias === alias);
window.publishedModels = () => MODELS.filter(m => m.status === '已发布');
// 引用某别名的访问分组与 Key（需同时加载 keys-data.js）
window.modelRefs = alias => ({
  groups: (window.KEY_GROUPS || []).filter(g => g.resources.includes(alias)).map(g => g.name),
  keys: (window.API_KEYS || []).filter(k => k.individual.includes(alias)).map(k => k.name)
});
window.modelTransitionError = function (model, next) {
  const cur = model ? model.status : '草稿';
  if (cur === next) return '';
  if (next === '已发布') {
    if (!model || !model.chain.length) return '发布前至少配置 1 个调用候选。';
    if (window.candidateAvailable && !model.chain.some(c => candidateAvailable(c.vendor))) return '发布前至少有 1 个候选处于可调度状态（渠道与上游模型均启用）。';
    if (!model.policy) return '发布前须选择计价策略，否则调用无法计价。';
    if (window.PRICE_POLICIES) {
      const p = PRICE_POLICIES.find(x => x.id === model.policy);
      if (!p || p.status !== '已发布') return '所选计价策略不是已发布状态，请先发布策略或更换。';
    }
  }
  if (next === '已停用') {
    if (cur === '草稿') return '草稿无需停用，直接删除即可。';
  }
  if (next === '草稿' && cur !== '草稿') return '已发布过的别名不能退回草稿；如需下线请改为停用。';
  return '';
};
