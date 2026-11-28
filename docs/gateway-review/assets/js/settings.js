(() => {
  const inputs = { rpm: by('g-rpm'), tpm: by('g-tpm') };
  const format = value => Number(value).toLocaleString('en-US');
  by('g-save').addEventListener('click', () => {
    const invalid = Object.values(inputs).find(input => !input.value || !input.checkValidity());
    if (invalid) {
      by('g-result').textContent = 'RPM 和 TPM 必须是不小于 1 的数值。';
      invalid.focus();
      return;
    }
    Object.entries(inputs).forEach(([name, input]) => {
      by('d-' + name).textContent = format(input.value);
      document.querySelectorAll(`[data-inherit="${name}"]`).forEach(cell => { cell.textContent = format(input.value); });
    });
    by('g-result').textContent = '默认值已保存：继承的 Key 采用新值，已单独设置的 Key 不受影响。';
  });
})();
