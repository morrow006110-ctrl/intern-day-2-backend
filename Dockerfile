# 记账本后端运行镜像
# 基础镜像与 .devcontainer/Dockerfile 保持一致，避免本地与容器环境差异过大。
FROM mcr.microsoft.com/devcontainers/python:3-3.15-bookworm

# uv 固定版本，保证依赖安装行为可复现
RUN pip install --no-cache-dir uv==0.13.8

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# 先只拷贝依赖清单：源码变动时不会重建依赖层
# README.md 是 pyproject.toml 里 readme 字段指向的文件，构建项目时必须有
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 再拷贝源码并安装项目本身（uv 默认以可编辑方式安装，config.py 的相对路径因此指向 /app）
COPY src ./src
RUN uv sync --frozen --no-dev

# 直接使用虚拟环境里的解释器和命令
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

# 建表 + 幂等创建虚构练习账号，然后启动服务
# 全部写在镜像里，不需要人工进入容器再执行任何命令
CMD ["sh", "-c", "python -m ledger_backend.init_db && uvicorn ledger_backend.main:app --host 0.0.0.0 --port 8000"]
