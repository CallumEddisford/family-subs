FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 1000 familysubs && useradd -u 1000 -g 1000 -m familysubs
WORKDIR /app
COPY pyproject.toml constraints.txt README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -c constraints.txt . \
    && mkdir /data && chown familysubs:familysubs /data
USER familysubs
ENV FAMILYSUBS_DATA_DIR=/data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/status', timeout=4)"
ENTRYPOINT ["familysubs", "--host", "0.0.0.0", "--no-browser"]
