# ai-gateway-api：纯 Python 运行镜像（管理台在独立前端仓，不在此构建）
# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=swr.cn-east-3.myhuaweicloud.com/lunz-devops/python:3.13.18-slim

FROM ${PYTHON_IMAGE}

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
ARG PIP_DEFAULT_TIMEOUT=120
ARG PIP_RETRIES=10

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 依赖单独成层：requirements.lock / lunz wheel 不变时，后续只改业务代码不会重装包。
# 1. dist/wheels/*.whl —— lunz-* 公共包，构建前由 scripts/build_dist.py 从云效制品库下载；
#    凭据不进镜像构建（避免 docker history 泄漏），下载在 CI 构建机完成；
# 2. requirements.lock —— 其余全部三方依赖（uv export --no-emit-project，钉版带哈希）。
# wheels 必须 --no-deps：否则 pip 会按 lunz-* 的宽松依赖从镜像源拉最新 fastapi/pydantic 等，
# 与 lock 钉版漂移。三方包一律只从 requirements.lock 安装。
# pip 下载缓存挂 BuildKit cache mount，层失效时也不必把 wheel 重新下一遍。
COPY requirements.lock ./
COPY dist/wheels ./dist/wheels
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-deps ./dist/wheels/*.whl \
    && pip install \
      --index-url "${PIP_INDEX_URL}" \
      --timeout "${PIP_DEFAULT_TIMEOUT}" \
      --retries "${PIP_RETRIES}" \
      -r requirements.lock \
    && rm -rf ./dist

COPY app ./app
COPY db ./db
COPY scripts ./scripts
COPY conf/config.test.yml conf/config.prod.yml ./conf/

RUN mkdir -p conf .local logs && chown -R nobody:nogroup /app

USER nobody:nogroup

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ready', timeout=2)"

ENTRYPOINT ["python", "scripts/start.py"]
