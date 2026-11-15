# 后端开发容器：Python 3.15 + Git（基础镜像自带）+ uv（固定版本）
FROM mcr.microsoft.com/devcontainers/python:3-3.15-bookworm

RUN pip install --no-cache-dir uv==0.13.8

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
