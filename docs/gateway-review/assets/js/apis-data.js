// 对外服务 API 目录（示例）。API 是资源：由平台登记，归属服务，计价按次；路由策略按 API 设置频率、调用次数与费用上限。
const apiDefaults = [
  { name: 'DB MCP · 报表库查询', kind: 'MCP 工具', service: 'DB MCP', billing: '按次', price: '¥0.02 / 次', status: '已发布', owner: '数据组', keys: 2 },
  { name: '企业数据 · 企业查询', kind: 'MCP 工具', service: '企业数据服务', billing: '按次（约定事件）', price: '¥0.10 / 次', status: '已发布', owner: '客户经理', keys: 1 },
  { name: '库查询 API', kind: '查询 API', service: '库查询服务', billing: '按次', price: '待定', status: '待发布', owner: '数据组', keys: 0 },
  { name: '拜访摘要', kind: '托管技能', service: '技能执行器', billing: '按次包价', price: '待发布价目', status: '草稿', owner: '销售运营组', keys: 0 }
];
window.APIS = JSON.parse(sessionStorage.getItem('gw-apis-v1') || 'null') || apiDefaults;
window.saveApis = () => sessionStorage.setItem('gw-apis-v1', JSON.stringify(APIS));
window.apiByName = name => APIS.find(a => a.name === name);
