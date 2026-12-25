# Optional Linux toolchain for the offline, synthetic benchmark. Build from
# project root: docker build -f bench/Dockerfile -t musichub-bench .
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 gcc libc6-dev golang-go rustc libsqlite3-0 libssl-dev ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
COPY bench ./bench
ENV PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python3","-B","bench/run.py"]
