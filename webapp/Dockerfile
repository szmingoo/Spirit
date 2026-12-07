# Spirit 后端：FastAPI + Uvicorn，同时托管 dist 静态页面（127.0.0.1:4173）
# dist 由 docker-compose 挂载进来（frontend npm run build 产物）
# Docker Desktop 拉不了 docker.io，基础镜像走内部 Nexus
FROM hub.designorder.cn/autotest/python:3.12-slim

WORKDIR /app

# Optional local proxy CA certificates; keep TLS verification enabled.
COPY certs/ /usr/local/share/ca-certificates/spirit-local/
RUN update-ca-certificates

COPY requirements.txt /app/webapp/requirements.txt
RUN pip install --no-cache-dir -r /app/webapp/requirements.txt

COPY . /app/webapp

ENV SPIRIT_HOST=0.0.0.0 \
    PORT=4173 \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

EXPOSE 4173

CMD ["python", "-m", "webapp.server"]
