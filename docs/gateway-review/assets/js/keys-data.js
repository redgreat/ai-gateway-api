// API Key 与访问分组（示例数据，保存后写入 sessionStorage）。
// 一把 Key 一个类型：模型，或内部服务。本页只签发，不分配权限。Git 仓库权限在 GitMCP，数据库连接权限在 DBMCP。
// 最终单价 = 价格（模型取价格策略，对外服务取 API 价目）× 调用倍率；资源的特殊倍率覆盖分组倍率。
// Key 只签发：类型、有效期、IP、状态。费用按调用上报的系统、模块、使用人归集，不在 Key 上指定归属。
// 归属在签发时确定且不可改（计费归属、系统绑定、额度所在层都由它决定）；归属为对接系统的 Key 自动绑定该系统（一把 Key 只绑一个系统）。
// 有效期可为具体日期或「无限期」；无限期 Key 不自动失效，依赖人工停用，列表中标注。
// 访问分组状态：启用 / 停用。停用前须无 Key 关联；停用后不能被新 Key 选择。
const keyGroupDefaults = [
  { id: 'g1', name: '标准组', type: '模型', base: 1.0, resources: ['chat-default'], special: [], order: 1, status: '启用' },
  { id: 'g2', name: '高级组', type: '模型', base: 1.2, resources: ['chat-default', 'vision-default'], special: [{ res: 'vision-default', ratio: 1.5 }], order: 2, status: '启用' },
  { id: 'g3', name: '报表 API 组', type: '对外服务', base: 1.0, resources: ['DB MCP · 报表库查询', '库查询 API'], special: [], order: 1, status: '启用' },
  { id: 'g4', name: '企业数据组', type: '对外服务', base: 1.1, resources: ['企业数据 · 企业查询'], special: [], order: 2, status: '启用' },
  { id: 'g5', name: '试用组（已停用）', type: '模型', base: 0.8, resources: ['chat-default'], special: [], order: 3, status: '停用' }
];
const keyDefaults = [
  { id: 'k1', name: 'CRM 模型 Key', fp: 'gw_••••A12', type: '模型', owner: { kind: '对接系统', name: 'CRM' }, group: '标准组', individual: [], expiry: '2027-06-30', rpm: 600, tpm: 200000, ip: '', status: '启用', used: '¥1,918.20' },
  { id: 'k2', name: 'CRM 内部服务 Key', fp: 'gw_••••C07', type: '内部服务', owner: { kind: '对接系统', name: 'CRM' }, group: '报表 API 组', individual: [], expiry: '无限期', rpm: '', tpm: '', ip: '10.20.0.0/16', status: '启用', used: '¥0.00' },
  { id: 'k3', name: '示例科技 模型 Key', fp: 'gw_••••B34', type: '模型', owner: { kind: '外部客户', name: '示例科技' }, group: '高级组', individual: [], expiry: '2027-03-31', rpm: 120, tpm: '', ip: '192.0.2.0/24', status: '启用', used: '¥250.00' },
  { id: 'k4', name: '示例科技内部服务 Key', fp: 'gw_••••E19', type: '内部服务', owner: { kind: '外部客户', name: '示例科技' }, group: '企业数据组', individual: ['库查询 API'], expiry: '2027-03-31', rpm: 60, tpm: '', ip: '', status: '启用', used: '¥120.00' },
  { id: 'k5', name: '张三 个人 Key', fp: 'gw_••••C56', type: '模型', owner: { kind: '个人', name: 'U0009 张三' }, group: '标准组', individual: [], expiry: '2027-06-30', rpm: 10, tpm: '', ip: '', status: '启用', used: '¥6.10' },
  { id: 'k6', name: '周宁 个人 Key（已停用）', fp: 'gw_••••D81', type: '模型', owner: { kind: '个人', name: 'U0031 周宁' }, group: '标准组', individual: [], expiry: '2026-12-31', rpm: 10, tpm: '', ip: '', status: '停用', used: '¥0.00' }
];
const readKeysStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.KEY_GROUPS = readKeysStore('gw-key-groups-v3', keyGroupDefaults);
window.API_KEYS = readKeysStore('gw-api-keys-v4', keyDefaults);
window.saveKeys = () => {
  sessionStorage.setItem('gw-key-groups-v3', JSON.stringify(KEY_GROUPS));
  sessionStorage.setItem('gw-api-keys-v4', JSON.stringify(API_KEYS));
};
window.keyGroupByName = name => KEY_GROUPS.find(g => g.name === name);
window.groupsOfType = type => KEY_GROUPS.filter(g => g.type === type);
// 某资源在某分组中的调用倍率：特殊倍率优先，否则为分组基础倍率
window.resourceRatio = (group, res) => {
  const sp = group.special.find(x => x.res === res);
  return sp ? sp.ratio : group.base;
};
window.keyCountOfGroup = name => API_KEYS.filter(k => k.group === name).length;
window.keysOfGroup = name => API_KEYS.filter(k => k.group === name);
// 归属某主体（系统名 / 客户名 / 员工）的全部 Key
window.keysOfOwner = name => API_KEYS.filter(k => k.owner && k.owner.name === name);
// 可授权资源目录：模型取「模型」页已发布的别名；对外服务为 API、MCP 工具与托管技能
const SERVICE_CATALOG = ['DB MCP · 报表库查询', '库查询 API', '企业数据 · 企业查询', '拜访摘要（托管技能）'];
window.resourceCatalog = type => type === '模型'
  ? (window.MODELS ? MODELS.filter(m => m.status === '已发布').map(m => m.alias) : ['chat-default', 'vision-default'])
  : SERVICE_CATALOG;
// 分组状态流转：停用前须无 Key 关联
window.groupTransitionError = function (group, next) {
  const cur = group ? group.status : '启用';
  if (cur === next) return '';
  if (next === '停用') {
    const keys = group ? keysOfGroup(group.name) : [];
    if (keys.length) return `不能停用「${group.name}」：Key ${keys.map(k => k.name).join('、')} 正在关联该分组，请先为这些 Key 更换分组。`;
  }
  return '';
};
// 有效期展示
window.expiryText = k => k.expiry === '无限期' || !k.expiry ? '无限期' : k.expiry;
