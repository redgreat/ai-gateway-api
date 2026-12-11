// DBMCP 示例数据。连接与授权分开存。Key 不在这里签发，权限页读取 API Key 列表。
const dbConnDefaults = [
  { id: 1, name: '报表库', host: '10.0.1.12', port: 3306, db_type: 'mysql', database: 'report', username: 'report_ro', description: '经营报表', created_at: '2026-05-01 10:12:00' },
  { id: 2, name: '业务主库', host: '10.0.2.8', port: 5432, db_type: 'postgresql', database: 'app', username: 'app_rw', description: '核心业务', created_at: '2026-05-12 09:30:00' },
  { id: 3, name: 'EHR', host: '10.0.3.4', port: 1433, db_type: 'mssql', database: 'ehr', username: 'ehr_ro', description: '人事查询', created_at: '2026-06-02 14:08:00' }
];
const dbPermDefaults = [
  { id: 'dp1', key_id: 'k2', connection_id: 1, level: 'readonly', created_at: '2026-09-04 16:20:00' },
  { id: 'dp2', key_id: 'k4', connection_id: 2, level: 'readwrite', created_at: '2026-09-02 11:05:00' }
];
const dbWlDefaults = [
  { id: 'dw1', key_id: 'k2', cidr: '10.20.0.0/16', description: 'CRM 办公网' },
  { id: 'dw2', key_id: 'k4', cidr: '192.0.2.10', description: '示例科技出口' }
];
const readDb = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.DB_CONNS = readDb('gw-db-conns-v1', dbConnDefaults);
window.DB_PERMS = readDb('gw-db-perms-v1', dbPermDefaults).map((p) => ({ ...p, level: p.level === 'full' ? 'ddl' : p.level }));
window.DB_WHITELIST = readDb('gw-db-whitelist-v1', dbWlDefaults);
window.saveDb = () => {
  sessionStorage.setItem('gw-db-conns-v1', JSON.stringify(DB_CONNS));
  sessionStorage.setItem('gw-db-perms-v1', JSON.stringify(DB_PERMS));
  sessionStorage.setItem('gw-db-whitelist-v1', JSON.stringify(DB_WHITELIST));
};
window.dbLevelText = (level) => ({ readonly: '只读', readwrite: '读写', ddl: 'DDL' }[level] || level);
window.DB_PORTS = { mysql: 3306, postgresql: 5432, mssql: 1433 };
