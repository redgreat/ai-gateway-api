// GitMCP 示例数据。账号密码写在仓库上，不单独维护凭据。Key 不在这里签发。
const gitRepoDefaults = [
  { id: 'r1', name: '仓储中心', url: 'https://gitlab.lunz.cn/wm/ware-house-center-hybrid.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '仓储混合仓', last_fetched_at: '2026-09-04 15:21:10' },
  { id: 'r2', name: '壹好车服后端', url: 'https://gitlab.lunz.cn/work/service-platform/service-platform.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:21:44' },
  { id: 'r3', name: '壹好车服前端', url: 'https://gitlab.lunz.cn/work/service-platform/service-platform-ui.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:21:45' },
  { id: 'r4', name: 'GFS后端', url: 'https://gitlab.lunz.cn/vfs/gfs-hybrid.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:22:12' },
  { id: 'r5', name: 'GFS前端', url: 'https://gitlab.lunz.cn/vfs/gfs-ui.git', main_branch: 'master', git_user: '', has_password: false, enabled: true, allow_write: false, allow_push: false, description: '公开仓库', last_fetched_at: '2026-09-04 15:22:09' },
  { id: 'r6', name: 'FCC微信公众号', url: 'https://gitlab.lunz.cn/efc/efc-fcc/fcc-wechat.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:43:17' },
  { id: 'r7', name: 'FCC后端', url: 'https://gitlab.lunz.cn/efc/efc-fcc/fcc-api-service.git', main_branch: 'main', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:46:29' },
  { id: 'r8', name: 'EHR微信公众号', url: 'https://gitlab.lunz.cn/efc/ehr-wechat-vue.git', main_branch: 'stage', git_user: 'gitlab-bot', has_password: true, enabled: true, allow_write: false, allow_push: false, description: '', last_fetched_at: '2026-09-04 15:49:24' },
  { id: 'r9', name: 'EHR后端', url: 'https://gitlab.lunz.cn/efc/ehr-api-service.git', main_branch: 'master', git_user: 'gitlab-bot', has_password: true, enabled: false, allow_write: false, allow_push: false, description: '暂停同步', last_fetched_at: '2026-09-08 10:41:38' }
];
const gitPermDefaults = [
  { id: 'gp1', key_id: 'k2', repo_id: 'r1', access_level: 'read_only', branch_pattern: '.*', path_pattern: '.*', created_at: '2026-09-04 16:02:11' },
  { id: 'gp2', key_id: 'k2', repo_id: 'r2', access_level: 'read_write', branch_pattern: 'master', path_pattern: '.*', created_at: '2026-09-04 16:08:40' },
  { id: 'gp3', key_id: 'k4', repo_id: 'r4', access_level: 'read_only', branch_pattern: '.*', path_pattern: 'src/.*', created_at: '2026-09-01 10:18:00' }
];
const gitWlDefaults = [
  { id: 'gw1', key_id: 'k2', cidr: '10.20.0.0/16', description: 'CRM 办公网' }
];
const readGit = (key, fallback) => JSON.parse(sessionStorage.getItem(key) || 'null') || fallback;
window.GIT_REPOS = readGit('gw-git-repos-v2', gitRepoDefaults);
window.GIT_PERMS = readGit('gw-git-perms-v1', gitPermDefaults).map((p) => ({ ...p, access_level: p.access_level === 'admin' ? 'ddl' : p.access_level }));
window.GIT_WHITELIST = readGit('gw-git-whitelist-v1', gitWlDefaults);
window.saveGit = () => {
  sessionStorage.setItem('gw-git-repos-v2', JSON.stringify(GIT_REPOS));
  sessionStorage.setItem('gw-git-perms-v1', JSON.stringify(GIT_PERMS));
  sessionStorage.setItem('gw-git-whitelist-v1', JSON.stringify(GIT_WHITELIST));
};
window.gitLevelText = (level) => ({ read_only: '只读', read_write: '读写', ddl: 'DDL' }[level] || level);
