# 使用 Python 3.13 精简版镜像
FROM python:3.13-slim

# 设置工作目录
WORKDIR /app

# 安装系统依赖（用于编译某些 Python 包）
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# 先复制依赖文件，利用 Docker 缓存层
COPY requirements.txt .

# 安装 Python 依赖（含 gunicorn）
RUN pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y gcc \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# 复制所有项目文件
COPY . .

# 创建必要的目录（与 docker-compose DATA_DIR 保持一致）
RUN mkdir -p /app/data/logs /app/data/tts_cache /app/html/videos \
    && ln -sf /app/data/logs /app/logs \
    && ln -sf /app/data/tts_cache /app/tts_cache

# 创建非 root 用户运行应用
RUN useradd -m -s /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

# 暴露端口
EXPOSE 8080

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/api/status')" || exit 1

# 使用 gunicorn 启动应用，配合 uvicorn worker
# 注意：本项目使用 SQLite（单写者限制），必须使用单 worker，避免多进程并发写导致
# "database is locked"。如需更高并发，请先迁移 PostgreSQL/MySQL 再增大 -w。
CMD ["gunicorn", "python.main:app", "-w", "1", "-k", "uvicorn.workers.UvicornWorker", "--bind", "0.0.0.0:8080"]
