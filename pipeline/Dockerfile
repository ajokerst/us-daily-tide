# Stage 1: build tippecanoe (vector tiles -> PMTiles)
FROM debian:bookworm-slim AS tippecanoe
RUN apt-get update && apt-get install -y --no-install-recommends build-essential git ca-certificates libsqlite3-dev zlib1g-dev \
 && git clone --depth 1 --branch 2.79.0 https://github.com/felt/tippecanoe /src \
 && make -C /src -j"$(nproc)" && make -C /src install

# Stage 2: Python pipeline
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libsqlite3-0 zlib1g && rm -rf /var/lib/apt/lists/*
COPY --from=tippecanoe /usr/local/bin/tippecanoe /usr/local/bin/tile-join /usr/local/bin/
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY build.py .
ENTRYPOINT ["python", "build.py"]
