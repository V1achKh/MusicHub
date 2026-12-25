FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY hub/ hub/
COPY imports/ imports/
COPY ingest/ ingest/
COPY providers/ providers/
COPY ml/ ml/
COPY web/ web/
RUN mkdir /data /managed && chown -R 1000:1000 /data /managed
USER 1000:1000
EXPOSE 8080
ENTRYPOINT ["python3","-m","hub"]
CMD ["--host","0.0.0.0","--port","8080","--data-dir","/data","--managed-dir","/managed"]
