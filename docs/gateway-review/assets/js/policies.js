// 价格策略（按 Token 峰谷计价，单价为元 / 百万 Token）。策略挂在模型上，一套策略可被多个模型复用；费用按请求发生时刻落入的时段计价（北京时间）。
const PRICE_DEFAULTS = [
  {
    id: 'p1', name: '策略1 · 波峰波谷', status: '已发布', models: ['chat-default'],
    bands: [
      { day: '工作日', period: '谷', start: '00:00', end: '09:00', input: 2, output: 8 },
      { day: '工作日', period: '峰', start: '09:00', end: '12:00', input: 4, output: 16 },
      { day: '工作日', period: '谷', start: '12:00', end: '14:00', input: 2, output: 8 },
      { day: '工作日', period: '峰', start: '14:00', end: '18:00', input: 4, output: 16 },
      { day: '工作日', period: '谷', start: '18:00', end: '24:00', input: 2, output: 8 },
      { day: '周末及节假日', period: '谷', start: '00:00', end: '24:00', input: 2, output: 8 }
    ]
  },
  {
    id: 'p2', name: '策略2 · 统一单价', status: '已发布', models: ['vision-default'],
    bands: [{ day: '全部日期', period: '平', start: '00:00', end: '24:00', input: 20, output: 60 }]
  },
  {
    id: 'p3', name: '策略3 · 内部分摊价', status: '草稿', models: [],
    bands: [{ day: '全部日期', period: '平', start: '00:00', end: '24:00', input: 1, output: 3 }]
  }
];

window.PRICE_POLICIES = JSON.parse(sessionStorage.getItem('gw-price-policies-v2') || 'null') || PRICE_DEFAULTS;
window.savePricePolicies = () => sessionStorage.setItem('gw-price-policies-v2', JSON.stringify(PRICE_POLICIES));

// 校验时段覆盖：工作日与周末及节假日各自须无重叠、无空档地覆盖 24 小时；或只用「全部日期」一组覆盖。
window.checkPolicyBands = function (bands) {
  const toMin = t => { const [h, m] = t.split(':').map(Number); return h * 60 + m; };
  const groups = {};
  bands.forEach(b => { (groups[b.day] ||= []).push([toMin(b.start), toMin(b.end)]); });
  const days = Object.keys(groups);
  if (days.includes('全部日期') && days.length > 1) return '「全部日期」不能与其他日类型同时存在';
  const required = days.includes('全部日期') ? ['全部日期'] : ['工作日', '周末及节假日'];
  for (const day of required) {
    const spans = (groups[day] || []).sort((a, b) => a[0] - b[0]);
    let cursor = 0;
    for (const [s, e] of spans) {
      if (s !== cursor) return `${day}：${s < cursor ? '时段重叠' : '存在未覆盖的时段'}（${String(Math.floor(cursor / 60)).padStart(2, '0')}:${String(cursor % 60).padStart(2, '0')} 附近）`;
      if (e <= s) return `${day}：结束时间须晚于开始时间`;
      cursor = e;
    }
    if (cursor !== 1440) return `${day}：未覆盖到 24:00`;
  }
  return '';
};
