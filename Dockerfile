FROM python:3.12-slim-bookworm
WORKDIR /srv/anzhi
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 APP_HOST=0.0.0.0 \
    TESSDATA_PREFIX=/srv/anzhi/app/tessdata
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 data
COPY requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt && pip check
COPY app/ app/
COPY web/ web/
COPY manage_user.py check_web.py ./
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=4 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).close()"]
CMD ["python", "-m", "web.run_local"]
