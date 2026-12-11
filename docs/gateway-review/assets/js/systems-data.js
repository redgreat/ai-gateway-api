// 系统对接（示例数据）。系统由平台登记；模块与使用人不预先定义，来自 SDK 上报的调用日志（近 30 天）。
// SDK 仅支持 Python 包与 Java jar；HTTP 直连不做来源字段校验。
// requiredFields 是系统的接入契约：绑定本系统的 Key 调用时必须携带的来源字段（系统编码始终必传）。不同系统可不同，Key 不单独配置。
// 系统页不保存 Key 绑定。哪把 Key 被哪个系统调用，在调用日志里看。
const systemDefaults = [
  { code: 'crm', name: 'CRM', kind: '内部', owner: '销售运营组', access: 'Python SDK / Java SDK', sdk: 'Python 1.4.2 · Java 1.4.1', minSdk: 'Python 1.4.0 · Java 1.4.0', status: '启用', requiredFields: ['模块', '使用人'] },
  { code: 'report', name: '报表服务', kind: '内部', owner: '数据组', access: 'Python SDK', sdk: 'Python 1.4.2', minSdk: 'Python 1.4.0', status: '启用', requiredFields: ['模块'] },
  { code: 'sample-tech', name: '示例科技', kind: '外部', owner: '客户经理', access: 'HTTP 直连（不做来源校验）', sdk: '—', minSdk: '—', status: '启用', requiredFields: [] }
];
const moduleDefaults = {
  crm: [
    { module: 'visit_summary', users: ['U001'], calls: 6210, first: '10-02', last: '11-27', registered: true, label: '拜访摘要', owner: '销售运营组' },
    { module: 'lead_extract', users: ['U002'], calls: 4210, first: '10-05', last: '11-27', registered: true, label: '线索抽取', owner: '销售运营组' },
    { module: 'leadExtractV2', users: ['U002'], calls: 36, first: '11-20', last: '11-26', registered: false, label: '', owner: '' },
    { module: 'chat_assist', users: ['U001', 'U003'], calls: 120, first: '11-25', last: '11-27', registered: false, label: '', owner: '' }
  ],
  report: [
    { module: 'nightly_report', users: ['服务身份 nightly_report'], calls: 96, first: '10-10', last: '11-27', registered: true, label: '夜间报表', owner: '数据组' }
  ],
  'sample-tech': [
    { module: '（未传模块）', users: ['（未传人员）'], calls: 1020, first: '11-01', last: '11-27', registered: false, label: '', owner: '' }
  ]
};
const readSysStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.SYSTEMS = readSysStore('gw-systems-v2', systemDefaults);
window.SYSTEM_MODULES = readSysStore('gw-system-modules-v2', moduleDefaults);
window.saveSystems = () => {
  sessionStorage.setItem('gw-systems-v2', JSON.stringify(SYSTEMS));
  sessionStorage.setItem('gw-system-modules-v2', JSON.stringify(SYSTEM_MODULES));
};
window.systemByName = name => SYSTEMS.find(s => s.name === name);
window.systemByCode = code => SYSTEMS.find(s => s.code === code);
// 某系统在日志中出现过的使用人（去重后合并调用次数）
window.systemUsers = code => {
  const map = {};
  (SYSTEM_MODULES[code] || []).forEach(m => m.users.forEach(u => { map[u] ||= { user: u, modules: [], calls: 0 }; map[u].modules.push(m.module); map[u].calls += Math.round(m.calls / m.users.length); }));
  return Object.values(map);
};
// 系统契约的简短描述
window.systemContract = s => (s.access.startsWith('HTTP') ? '不校验' : (s.requiredFields && s.requiredFields.length ? '必传 ' + s.requiredFields.join('、') : '仅系统编码'));
