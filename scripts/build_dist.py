"""构建 Docker 镜像所需的依赖产物：

1. lunz-* 公共包 wheel 放进 dist/wheels/ —— 默认从云效 Packages PyPI 下载（制品库正式路径），
   `--local` 时退回旁仓本地构建（离线/未发布版本的调试场景）；
2. `uv export --no-emit-local --no-dev` 生成 requirements.lock
   （本地路径包不进 lock——它们在镜像里以上一步的 wheel 安装）。

凭据（仅下载模式需要，与发布侧同名）：
    LUNZ_PYPI_USERNAME / LUNZ_PYPI_PASSWORD  云效制品仓账号
    LUNZ_VERSION                             钉版版本，默认 0.1.0.dev0；
                                             dev/预发布路由 snapshot 仓，正式版路由 release 仓

用法：
    uv run python scripts/build_dist.py            # 从制品库下载
    uv run python scripts/build_dist.py --local    # 旁仓本地构建（旧行为）
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMONS = ROOT.parent / "lunz-python-commons" / "packages"
WHEELS = ROOT / "dist" / "wheels"

# 全量 9 个包防漏（lunz-signing 网关未直接依赖，但随包族统一下发）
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

YUNXIAO_ORG = "657c01688563d7a716332d5d"
PUBLIC_INDEX = "https://mirrors.aliyun.com/pypi/simple"


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd))
    result = subprocess.run(cmd, cwd=cwd or ROOT)  # noqa: S603 - 命令为本脚本硬编码，无外部输入
    if result.returncode != 0:
        sys.exit(f"命令失败：{cmd[0]}（{result.returncode}）")


def is_prerelease(version: str) -> bool:
    """与发布侧同规则：dev/a/b/rc 后缀为预发布，进 snapshot 仓。"""
    import re

    return bool(re.search(r"(?:\.dev\d*|a\d*|b\d*|rc\d*)$", version))


def download_wheels(version: str) -> None:
    username = os.environ.get("LUNZ_PYPI_USERNAME")
    password = os.environ.get("LUNZ_PYPI_PASSWORD")
    if not username or not password:
        sys.exit("缺 LUNZ_PYPI_USERNAME/LUNZ_PYPI_PASSWORD 环境变量（或改用 --local 旁仓构建）")
    repo = "repo-snapshot" if is_prerelease(version) else "repo-release"
    index = f"https://{username}:{password}@packages.aliyun.com/{YUNXIAO_ORG}/pypi/{repo}/"
    print(f"从云效 {repo} 下载 lunz-*=={version}")
    # uv venv 默认不含 pip，用 uv run --with pip 临时环境执行下载
    run(
        [
            "uv",
            "run",
            "--no-project",
            "--with",
            "pip",
            "python",
            "-m",
            "pip",
            "download",
            "--no-deps",
            "--no-cache-dir",
            "-d",
            str(WHEELS),
            "--index-url",
            index,
            "--extra-index-url",
            PUBLIC_INDEX,
            *[f"{pkg}=={version}" for pkg in LUNZ_PACKAGES],
        ]
    )


def build_wheels_local() -> None:
    for package in LUNZ_PACKAGES:
        pkg_dir = COMMONS / package
        if not pkg_dir.exists():
            sys.exit(f"公共包目录不存在：{pkg_dir}（先建好 lunz-python-commons）")
        run(["uv", "build", "--wheel", "--out-dir", str(WHEELS)], cwd=pkg_dir)


def main() -> None:
    local = "--local" in sys.argv
    if WHEELS.exists():
        shutil.rmtree(WHEELS)
    WHEELS.mkdir(parents=True)

    if local:
        build_wheels_local()
    else:
        download_wheels(os.environ.get("LUNZ_VERSION", "0.1.0.dev0"))

    wheels = sorted(p.name for p in WHEELS.glob("*.whl"))
    print(f"\n{len(wheels)} 个 wheel：")
    for name in wheels:
        print(" -", name)
    if len(wheels) != len(LUNZ_PACKAGES):
        sys.exit("wheel 数量与包数量不符，检查下载/构建输出")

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
