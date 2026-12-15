"""构建 Docker 镜像所需的依赖产物：

1. 把 lunz-* 公共包逐个 `uv build` 成 wheel 放进 dist/wheels/；
2. `uv export --no-emit-local --no-dev` 生成 requirements.lock
   （本地路径包不进 lock——它们在镜像里以上一步的 wheel 安装）。

说明：lunz-* 已可发布到云效 Packages PyPI（见 lunz-python-commons/scripts/publish.py），
待镜像切换为 index 安装后本脚本可退役；当前 wheels 方案仍是镜像构建的正式路径。

用法：uv run python scripts/build_dist.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMONS = ROOT.parent / "lunz-python-commons" / "packages"
WHEELS = ROOT / "dist" / "wheels"

# 构建顺序无要求（wheel 构建不互相依赖），但列出全部 9 个包防漏
LUNZ_PACKAGES = [
    "lunz-core",
    "lunz-config",
    "lunz-logging",
    "lunz-http",
    "lunz-fastapi",
    "lunz-db",
    "lunz-ucs",
    "lunz-signing",
    "lunz-files",
]


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd))
    result = subprocess.run(cmd, cwd=cwd or ROOT)  # noqa: S603 - 命令为本脚本硬编码的 uv 调用，无外部输入
    if result.returncode != 0:
        sys.exit(f"命令失败：{cmd[0]}（{result.returncode}）")


def main() -> None:
    if WHEELS.exists():
        shutil.rmtree(WHEELS)
    WHEELS.mkdir(parents=True)

    for package in LUNZ_PACKAGES:
        pkg_dir = COMMONS / package
        if not pkg_dir.exists():
            sys.exit(f"公共包目录不存在：{pkg_dir}（先建好 lunz-python-commons）")
        run(["uv", "build", "--wheel", "--out-dir", str(WHEELS)], cwd=pkg_dir)

    wheels = sorted(p.name for p in WHEELS.glob("*.whl"))
    print(f"\n{len(wheels)} 个 wheel：")
    for name in wheels:
        print(" -", name)
    if len(wheels) != len(LUNZ_PACKAGES):
        sys.exit("wheel 数量与包数量不符，检查构建输出")

    run(
        [
            "uv",
            "export",
            "--no-emit-local",
            "--no-dev",
            "--format",
            "requirements.txt",
            "-o",
            "requirements.lock",
        ]
    )
    print("\nrequirements.lock 已生成（不含本地包，镜像内先装 wheels 再装 lock）")


if __name__ == "__main__":
    main()
