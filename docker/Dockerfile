FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN mkdir -p /data /media && chown 10001:10001 /data
COPY *.py ./
COPY static ./static
USER 10001:10001
EXPOSE 8686
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8686/', timeout=3)"]
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","8686","--no-access-log","--no-proxy-headers"]
