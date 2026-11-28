const policyStore = {
  read() {
    return JSON.parse(sessionStorage.getItem('gateway-price-policies-v2') || 'null') || [
      {id:'vip', title:'VIP 客户价', tier:'VIP', start:'', end:'', priority:10, dimension:'企业查询 MCP / 次', rate:0.08},
      {id:'holiday', title:'元旦促销', tier:'全部', start:'2027-01-01', end:'2027-01-03', priority:20, dimension:'企业查询 MCP / 次', rate:0.06}
    ];
  },
  write(items) { sessionStorage.setItem('gateway-price-policies-v2', JSON.stringify(items)); }
};
