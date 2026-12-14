#!/bin/sh
# Start the server, pull the model once per boot (Space disk is ephemeral), then keep serving.
ollama serve &
SERVER_PID=$!
for i in $(seq 1 60); do
  ollama list >/dev/null 2>&1 && break
  sleep 1
done
echo "Pulling ${OLLAMA_MODEL} ..."
ollama pull "${OLLAMA_MODEL}" || echo "Model pull failed; check the Space logs."
wait $SERVER_PID
