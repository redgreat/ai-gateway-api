// 业务系统 MCP：一行一个 MCP 插件实例。工具来自上游 OpenAPI/Swagger 白名单。
const bizMcpDefaults = [
  {
    id: 'bm1',
    name: '仓储中心 MCP',
    code: 'warehouse-mcp',
    endpoint: 'https://mcp.example.com/warehouse/sse',
    image: 'registry.example.com/ai-gateway/biz-api-mcp:1.2.0',
    upstream_base: 'https://warehouse-api.example.com',
    swagger_url: 'https://warehouse-api.example.com/swagger/docs/v1',
    auth_mode: 'appKey',
    app_key_set: true,
    status: 'enabled',
    health: 'ok',
    version: '1.2.0',
    updated_at: '2026-12-07 18:20'
  },
  {
    id: 'bm2',
    name: '商城 OMS MCP',
    code: 'oms-mcp',
    endpoint: 'https://mcp.example.com/oms/sse',
    image: 'registry.example.com/ai-gateway/biz-api-mcp:1.2.0',
    upstream_base: 'https://oms-api.example.com',
    swagger_url: 'https://oms-api.example.com/swagger/docs/v1',
    auth_mode: 'appKey',
    app_key_set: true,
    status: 'enabled',
    health: 'ok',
    version: '1.2.0',
    updated_at: '2026-12-06 11:05'
  },
  {
    id: 'bm3',
    name: '服务工单 MCP',
    code: 'serviceplatform-mcp',
    endpoint: 'https://mcp.example.com/sp/sse',
    image: 'registry.example.com/ai-gateway/biz-api-mcp:1.3.0-rc1',
    upstream_base: 'https://sp-api.example.com',
    swagger_url: 'https://sp-api.example.com/docs/swagger.json',
    auth_mode: 'serviceJwt',
    app_key_set: true,
    status: 'disabled',
    health: 'unknown',
    version: '1.3.0-rc1',
    updated_at: '2026-12-08 09:10'
  }
];

const bizToolDefaults = [
  { id: 't1', mcp_id: 'bm1', name: 'warehouse_get_code_by_model', method: 'POST', path: '/api/OutwardInterface/GetCodeByModel', level: 'read', published: true, desc: '按模型取编号' },
  { id: 't2', mcp_id: 'bm1', name: 'warehouse_get_info_by_code', method: 'GET', path: '/api/OutwardInterface/GetInfoByCode', level: 'read', published: true, desc: '按编号查信息' },
  { id: 't3', mcp_id: 'bm1', name: 'warehouse_create_outstock', method: 'POST', path: '/api/OutwardInterface/CreateOutStock', level: 'write', published: false, desc: '创建出库（未发布）' },
  { id: 't4', mcp_id: 'bm2', name: 'oms_query_order', method: 'GET', path: '/api/OutInterface/QueryOrder', level: 'read', published: true, desc: '查询订单' },
  { id: 't5', mcp_id: 'bm2', name: 'oms_receive_status', method: 'POST', path: '/api/Receive/Status', level: 'write', published: true, desc: '回写收货状态' },
  { id: 't6', mcp_id: 'bm3', name: 'sp_list_orders', method: 'GET', path: '/api/common-order/list', level: 'read', published: true, desc: '工单列表' },
  { id: 't7', mcp_id: 'bm3', name: 'sp_get_order', method: 'GET', path: '/api/common-order/{id}', level: 'read', published: false, desc: '工单详情（草稿）' }
];

const bizPermDefaults = [
  { id: 'bp1', key_id: 'k2', mcp_id: 'bm1', tool_ids: ['t1', 't2'], level: 'read', updated_at: '2026-12-07' },
  { id: 'bp2', key_id: 'k2', mcp_id: 'bm2', tool_ids: ['t4'], level: 'read', updated_at: '2026-12-06' },
  { id: 'bp3', key_id: 'k4', mcp_id: 'bm1', tool_ids: ['t1', 't2', 't3'], level: 'write', updated_at: '2026-12-05' }
];

const bizWlDefaults = [
  { id: 'bw1', key_id: 'k2', cidr: '10.20.0.0/16', desc: '办公网' }
];

const readStore = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.BIZ_MCPS = readStore('gw-biz-mcps-v1', bizMcpDefaults);
window.BIZ_TOOLS = readStore('gw-biz-tools-v1', bizToolDefaults);
window.BIZ_PERMS = readStore('gw-biz-perms-v1', bizPermDefaults);
window.BIZ_WL = readStore('gw-biz-wl-v1', bizWlDefaults);
window.saveBizMcp = () => {
  sessionStorage.setItem('gw-biz-mcps-v1', JSON.stringify(BIZ_MCPS));
  sessionStorage.setItem('gw-biz-tools-v1', JSON.stringify(BIZ_TOOLS));
  sessionStorage.setItem('gw-biz-perms-v1', JSON.stringify(BIZ_PERMS));
  sessionStorage.setItem('gw-biz-wl-v1', JSON.stringify(BIZ_WL));
};
window.bizMcpById = (id) => BIZ_MCPS.find((m) => m.id === id);
window.bizToolsOf = (mcpId) => BIZ_TOOLS.filter((t) => t.mcp_id === mcpId);
window.bizPublishedCount = (mcpId) => bizToolsOf(mcpId).filter((t) => t.published).length;
