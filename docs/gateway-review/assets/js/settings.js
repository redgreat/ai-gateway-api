(() => {
  by('sys-save').addEventListener('click', () => {
    by('sys-output').textContent = '已保存（示例）：仅在当前页面生效，不影响真实配置。';
  });
})();
