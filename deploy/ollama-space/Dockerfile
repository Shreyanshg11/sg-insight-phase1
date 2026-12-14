# Free Ollama host for SG-Insight on a Hugging Face Space (Docker SDK, free CPU basic: 2 vCPU / 16 GB RAM).
FROM ollama/ollama:latest
ENV OLLAMA_HOST=0.0.0.0:7860 \
    OLLAMA_MODELS=/tmp/ollama \
    OLLAMA_KEEP_ALIVE=30m \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_MODEL=qwen2.5:3b
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 7860
ENTRYPOINT ["/entrypoint.sh"]
