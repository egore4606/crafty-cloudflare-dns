FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY sync.py /app/sync.py
RUN chmod 755 /app/sync.py

HEALTHCHECK --interval=60s --timeout=5s --retries=3 --start-period=15s \
    CMD python3 -c "import os, time, sys; p='/tmp/healthy'; sys.exit(0 if os.path.exists(p) and (time.time()-os.path.getmtime(p))<300 else 1)"

ENTRYPOINT ["python3", "/app/sync.py"]
