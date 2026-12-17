// 系统对接（示例数据）。系统由平台登记；模块与使用人不预先定义，由调用日志自动捕获（秒级入表，无需人工登记）。
// 校验按 Key 类型分野而非接入路径：应用 Key 无论 SDK/HTTP 都按系统契约校验；个人/客户 Key 不校验；内部服务 Key 禁调模型。
// requiredFields 是系统的接入契约（字典 source_field 多选）：模块 / 使用人登录账号 / 使用人姓名 / 链路追踪 ID。
// 系统编码与 SDK 版本永远必传、不进字典。Key 不绑定系统，哪把 Key 被哪个系统调用看调用日志。
const systemDefaults = [
  { code: 'crm', name: 'CRM', kind: '内部', owner: '销售运营组', access: 'Python SDK / Java SDK', sdk: 'Python 1.4.2 · Java 1.4.1', minSdk: 'Python 1.4.0 · Java 1.4.0', status: '启用', requiredFields: ['模块', '使用人登录账号', '使用人姓名'] },
  { code: 'report', name: '报表服务', kind: '内部', owner: '数据组', access: 'Python SDK', sdk: 'Python 1.4.2', minSdk: 'Python 1.4.0', status: '启用', requiredFields: ['模块'] },
  { code: 'sample-tech', name: '示例科技', kind: '外部', owner: '客户经理', access: 'HTTP 直连', sdk: '—', minSdk: '—', status: '启用', requiredFields: ['模块', '使用人登录账号'] }
];
// 模块与使用人来自调用日志自动捕获：首见即入表，first 7 天内为「新发现」。
// users 为对象数组（登录账号 + 姓名）；登录名大小写不敏感，统一小写归一。
const moduleDefaults = {
  crm: [
    { module: 'visit_summary', users: [{ login: 'zr00000021', name: '王销售' }], calls: 6210, first: '10-02', last: '11-27' },
    { module: 'lead_extract', users: [{ login: 'zr00000032', name: '李运营' }], calls: 4210, first: '10-05', last: '11-27' },
    { module: 'leadExtractV2', users: [{ login: 'zr00000032', name: '李运营' }], calls: 36, first: '11-25', last: '11-26', fresh: true },
    { module: 'chat_assist', users: [{ login: 'zr00000021', name: '王销售' }, { login: 'zr00000045', name: '张客服', nf: true }], calls: 120, first: '11-26', last: '11-27', fresh: true }
  ],
  report: [
    { module: 'nightly_report', users: [{ login: 'svc_report', name: '报表服务身份' }], calls: 96, first: '10-10', last: '11-27' }
  ],
  'sample-tech': [
    { module: 'contract_review', users: [{ login: 'zhangsan', name: '张三' }], calls: 1020, first: '11-01', last: '11-27' }
  ]
};
const readSysStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.SYSTEMS = readSysStore('gw-systems-v4', systemDefaults);
window.SYSTEM_MODULES = readSysStore('gw-system-modules-v4', moduleDefaults);
window.saveSystems = () => {
  sessionStorage.setItem('gw-systems-v4', JSON.stringify(SYSTEMS));
  sessionStorage.setItem('gw-system-modules-v4', JSON.stringify(SYSTEM_MODULES));
};
window.systemByName = name => SYSTEMS.find(s => s.name === name);
window.systemByCode = code => SYSTEMS.find(s => s.code === code);
// 某系统捕获的使用人（按登录名去重合并调用次数；姓名取出现的值）
window.systemUsers = code => {
  const map = {};
  (SYSTEM_MODULES[code] || []).forEach(m => m.users.forEach(u => {
    map[u.login] ||= { login: u.login, name: u.name, modules: [], calls: 0, first: m.first, last: m.last, fresh: false };
    map[u.login].modules.push(m.module);
    map[u.login].calls += Math.round(m.calls / m.users.length);
    if (u.nf) map[u.login].fresh = true;
  }));
  return Object.values(map);
};
// 系统契约的简短描述（系统编码 + SDK 版本永远必传，不列入选项）
window.systemContract = s => (s.requiredFields && s.requiredFields.length ? '必传 ' + s.requiredFields.join('、') : '仅系统编码 + SDK 版本');
