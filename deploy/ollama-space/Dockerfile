# Free Ollama host for SG-Insight on a Hugging Face Space (Docker SDK, free CPU basic: 2 vCPU / 16 GB RAM).
FROM ollama/ollama:latest
ENV OLLAMA_HOST=0.0.0.0:7860 \
    OLLAMA_MODELS=/tmp/ollama \
    OLLAMA_KEEP_ALIVE=30m \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_MODEL=qwen2.5:3b
COPY entrypoint.sh /entrypoint.sh
RUN groupadd --system --gid 10001 ollama \
    && useradd --system --uid 10001 --gid ollama --home-dir /home/ollama --create-home ollama \
    && mkdir -p /tmp/ollama \
    && chown -R ollama:ollama /tmp/ollama /home/ollama \
    && chmod 0555 /entrypoint.sh
ENV HOME=/home/ollama
EXPOSE 7860
USER 10001:10001
ENTRYPOINT ["/entrypoint.sh"]
