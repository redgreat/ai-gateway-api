// 路由规则与立即关停记录（示例数据，保存后写入 sessionStorage，各页共享）。
// 指标：请求频率（次 / 每分钟）、调用次数（次）、费用（元）、Token 量（Token）。
// 五层：资源层（模型、API）对所有调用方生效；调用方层（对接系统、模块、人员）限定调用方。
// 各层规则独立保存，不做跨层高低校验，运行时同指标同窗口取最严。费用额度只在此维护，Key 层不设费用额度。
// 原型以显示名作 target；正式实现以结构化标识（系统编码、模块值、使用人登录名、模型别名、API 编号）保存。
window.ROUTE_LEVELS = ['模型', '对接系统', '模块', '人员', 'API'];
window.ROUTE_METRICS = ['请求频率', '调用次数', '费用', 'Token 量'];
window.ROUTE_WINDOWS = ['每分钟', '每小时', '每日', '每月'];
window.ROUTE_ACTIONS = ['拒绝请求', '熔断至窗口重置', '仅告警'];
const routeDefaults = [
  { id: 'r1', level: '模型', target: 'chat-default', metric: '请求频率', window: '每分钟', threshold: 600, action: '拒绝请求', used: '128 次', status: '运行中', note: '' },
  { id: 'r2', level: '模型', target: 'chat-default', metric: '费用', window: '每日', threshold: 5000, action: '熔断至窗口重置', used: '¥418.00', status: '运行中', note: '' },
  { id: 'r3', level: '模型', target: 'vision-default', metric: '调用次数', window: '每月', threshold: 200000, action: '拒绝请求', used: '1,240 次', status: '运行中', note: '' },
  { id: 'r4', level: '对接系统', target: 'CRM', metric: '费用', window: '每月', threshold: 2000, action: '拒绝请求', used: '¥1,918.20', status: '预警', note: '' },
  { id: 'r5', level: '对接系统', target: '示例科技', metric: '费用', window: '每月', threshold: 600, action: '拒绝请求', used: '¥250.00', status: '运行中', note: '' },
  { id: 'r6', level: '对接系统', target: '示例科技', metric: '请求频率', window: '每分钟', threshold: 300, action: '拒绝请求', used: '42 次', status: '运行中', note: '' },
  { id: 'r7', level: '模块', target: 'CRM · visit_summary', metric: '费用', window: '每日', threshold: 200, action: '拒绝请求', used: '¥98.00', status: '运行中', note: '' },
  { id: 'r8', level: '模块', target: 'CRM · lead_extract', metric: '费用', window: '每月', threshold: 800, action: '拒绝请求', used: '¥938.20', status: '已触发 · 拒绝新请求', note: '' },
  { id: 'r9', level: '人员', target: 'CRM · U002', metric: '费用', window: '每日', threshold: 30, action: '拒绝请求', used: '¥12.40', status: '运行中', note: '' },
  { id: 'r10', level: '人员', target: 'U0009 张三（个人 Key）', metric: '费用', window: '每月', threshold: 50, action: '拒绝请求', used: '¥6.10', status: '运行中', note: '个人 Key 月度费用额度（原 Key 层月度上限迁入）' },
  { id: 'r11', level: '人员', target: 'U0009 张三（个人 Key）', metric: '费用', window: '每日', threshold: 20, action: '拒绝请求', used: '¥6.10', status: '运行中', note: '' },
  { id: 'r12', level: 'API', target: 'DB MCP · 报表库查询', metric: '请求频率', window: '每分钟', threshold: 60, action: '拒绝请求', used: '18 次', status: '运行中', note: '' },
  { id: 'r13', level: 'API', target: 'DB MCP · 报表库查询', metric: '调用次数', window: '每日', threshold: 5000, action: '拒绝请求', used: '1,206 次', status: '运行中', note: '' },
  { id: 'r14', level: 'API', target: '企业数据 · 企业查询', metric: '费用', window: '每月', threshold: 3000, action: '拒绝请求', used: '¥1,240.00', status: '运行中', note: '' }
];
const killDefaults = [
  { id: 'k1', level: '人员', target: 'CRM · U003', reason: '离岗', at: '11-27 10:20', status: '已关停' }
];
const readStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.ROUTE_RULES = readStore('gw-route-rules-v4', routeDefaults);
window.ROUTE_KILLS = readStore('gw-route-kills-v4', killDefaults);
window.saveRoutes = () => {
  sessionStorage.setItem('gw-route-rules-v4', JSON.stringify(ROUTE_RULES));
  sessionStorage.setItem('gw-route-kills-v4', JSON.stringify(ROUTE_KILLS));
};
window.ruleUnit = m => (m === '费用' ? '元' : m === 'Token 量' ? 'Token' : '次');
window.ruleThreshold = r => (r.metric === '费用' ? '¥' + Number(r.threshold).toLocaleString('en-US') : Number(r.threshold).toLocaleString('en-US') + ' ' + ruleUnit(r.metric));
