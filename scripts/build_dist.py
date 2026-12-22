"""构建 Docker 镜像所需的依赖产物：

1. lunz-* 公共包 wheel 放进 dist/wheels/ —— 默认按 **uv.lock 钉的版本**从云效 Packages PyPI
   下载（制品库正式路径，版本天生与 lock 一致，不存在钉版漂移）；
   `--local` 时退回旁仓本地构建（离线/未发布版本的调试场景）；
2. `uv export --frozen --no-emit-project --no-emit-package <lunz-*>` 生成 requirements.lock
   （lunz-* 是云效私有索引包，公网镜像拉不到、也不该带凭证进镜像——
   它们在镜像里以上一步下载的 wheel 安装，故不进 lock）。
   `--frozen`：只按已提交的 uv.lock 导出，不重新解析。CI 常把
   UV_DEFAULT_INDEX 指到阿里云镜像，该镜像不提供 upload-time，
   与仓库 `exclude-newer = "7 days"` 叠加会把 fastapi 等钉死版本判为不可用。
   `--no-emit-project`：不要写出 `-e .`。镜像里业务代码是 COPY 进去的，
   且 lock 带哈希，pip 无法给可编辑本地目录算哈希。

凭据（仅下载模式需要，与发布侧同名）：
    LUNZ_PYPI_USERNAME / LUNZ_PYPI_PASSWORD  云效制品仓账号

用法：
    uv run python scripts/build_dist.py            # 按 uv.lock 从制品库下载
    uv run python scripts/build_dist.py --local    # 旁仓本地构建（旧行为）
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMONS = ROOT.parent / "lunz-python-commons" / "packages"
WHEELS = ROOT / "dist" / "wheels"

# 公共包全量清单（--local 构建与 export 排除用）；下载模式以 uv.lock 实际钉版为准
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
    return bool(re.search(r"(?:\.dev\d*|a\d*|b\d*|rc\d*)$", version))


def locked_lunz_versions() -> dict[str, str]:
    """从 uv.lock 读取 lunz-* 钉版版本——镜像产物与开发/测试环境同源的唯一可靠口径。"""
    lock_path = ROOT / "uv.lock"
    if not lock_path.exists():
        sys.exit("uv.lock 不存在，先 uv lock")
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    versions = {pkg["name"]: pkg["version"] for pkg in data.get("package", []) if pkg["name"] in LUNZ_PACKAGES}
    if not versions:
        sys.exit("uv.lock 中没有 lunz-* 包，检查 pyproject 依赖与索引配置")
    return versions


def download_wheels() -> None:
    username = os.environ.get("LUNZ_PYPI_USERNAME")
    password = os.environ.get("LUNZ_PYPI_PASSWORD")
    if not username or not password:
        sys.exit("缺 LUNZ_PYPI_USERNAME/LUNZ_PYPI_PASSWORD 环境变量（或改用 --local 旁仓构建）")
    versions = locked_lunz_versions()
    # 按仓分组：dev/预发布 → snapshot，正式 → release（当前通常全在 snapshot，一次下载）
    by_repo: dict[str, list[str]] = {}
    for pkg, ver in sorted(versions.items()):
        repo = "repo-snapshot" if is_prerelease(ver) else "repo-release"
        by_repo.setdefault(repo, []).append(f"{pkg}=={ver}")
    for repo, specs in by_repo.items():
        index = f"https://{username}:{password}@packages.aliyun.com/{YUNXIAO_ORG}/pypi/{repo}/"
        print(f"从云效 {repo} 下载：{', '.join(specs)}")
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
                *specs,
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
        expected = len(LUNZ_PACKAGES)
    else:
        download_wheels()
        expected = len(locked_lunz_versions())

    wheels = sorted(p.name for p in WHEELS.glob("*.whl"))
    print(f"\n{len(wheels)} 个 wheel：")
    for name in wheels:
        print(" -", name)
    if len(wheels) != expected:
        sys.exit(f"wheel 数量（{len(wheels)}）与预期（{expected}）不符，检查下载/构建输出")

    run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-emit-project",
            *chain.from_iterable(("--no-emit-package", pkg) for pkg in LUNZ_PACKAGES),
            "--no-dev",
            "--format",
            "requirements.txt",
            "-o",
            "requirements.lock",
        ]
    )
    print("\nrequirements.lock 已生成（不含 lunz-* 私有索引包，镜像内先装 wheels 再装 lock）")


if __name__ == "__main__":
    main()
