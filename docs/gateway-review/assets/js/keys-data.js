// API Key 与访问分组（示例数据，保存后写入 sessionStorage）。
// 一把 Key 只属于一类：模型 Key（调用模型）或 对外服务 Key（调用 API、MCP 工具、托管技能）。
// 最终单价 = 价格（模型取价格策略，对外服务取 API 价目）× 调用倍率；资源的特殊倍率覆盖分组倍率。
const keyGroupDefaults = [
  { id: 'g1', name: '标准组', type: '模型', base: 1.0, resources: ['chat-default'], special: [], order: 1, status: '启用' },
  { id: 'g2', name: '高级组', type: '模型', base: 1.2, resources: ['chat-default', 'vision-default'], special: [{ res: 'vision-default', ratio: 1.5 }], order: 2, status: '启用' },
  { id: 'g3', name: '报表 API 组', type: '对外服务', base: 1.0, resources: ['DB MCP · 报表库查询', '库查询 API'], special: [], order: 1, status: '启用' },
  { id: 'g4', name: '企业数据组', type: '对外服务', base: 1.1, resources: ['企业数据 · 企业查询'], special: [], order: 2, status: '启用' }
];
const keyDefaults = [
  { id: 'k1', name: 'CRM 模型 Key', fp: 'gw_••••A12', type: '模型', owner: { kind: '对接系统', name: 'CRM' }, group: '标准组', individual: [], expiry: '2027-06-30', budget: 2000, rpm: 600, tpm: 200000, ip: '', status: '启用', used: '¥1,918.20' },
  { id: 'k2', name: 'CRM 报表 API Key', fp: 'gw_••••C07', type: '对外服务', owner: { kind: '对接系统', name: 'CRM' }, group: '报表 API 组', individual: [], expiry: '2027-06-30', budget: '', rpm: '', tpm: '', ip: '', status: '启用', used: '¥0.00' },
  { id: 'k3', name: '示例科技 模型 Key', fp: 'gw_••••B34', type: '模型', owner: { kind: '外部客户', name: '示例科技' }, group: '高级组', individual: [], expiry: '2027-03-31', budget: 600, rpm: 120, tpm: '', ip: '192.0.2.0/24', status: '启用', used: '¥250.00' },
  { id: 'k4', name: '示例科技 API Key', fp: 'gw_••••E19', type: '对外服务', owner: { kind: '外部客户', name: '示例科技' }, group: '企业数据组', individual: ['库查询 API'], expiry: '2027-03-31', budget: 300, rpm: 60, tpm: '', ip: '', status: '启用', used: '¥120.00' },
  { id: 'k5', name: '张三 个人 Key', fp: 'gw_••••C56', type: '模型', owner: { kind: '个人', name: 'U0009 张三' }, group: '标准组', individual: [], expiry: '2027-06-30', budget: 50, rpm: 10, tpm: '', ip: '', status: '启用', used: '¥6.10' }
];
const readKeysStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.KEY_GROUPS = readKeysStore('gw-key-groups-v1', keyGroupDefaults);
window.API_KEYS = readKeysStore('gw-api-keys-v1', keyDefaults);
window.saveKeys = () => {
  sessionStorage.setItem('gw-key-groups-v1', JSON.stringify(KEY_GROUPS));
  sessionStorage.setItem('gw-api-keys-v1', JSON.stringify(API_KEYS));
};
window.keyGroupByName = name => KEY_GROUPS.find(g => g.name === name);
window.groupsOfType = type => KEY_GROUPS.filter(g => g.type === type);
// 某资源在某分组中的调用倍率：特殊倍率优先，否则为分组基础倍率
window.resourceRatio = (group, res) => {
  const sp = group.special.find(x => x.res === res);
  return sp ? sp.ratio : group.base;
};
window.keyCountOfGroup = name => API_KEYS.filter(k => k.group === name).length;
