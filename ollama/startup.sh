#!/bin/bash
set -e

# Default models if environment variables are not set
CHAT_MODEL_DEFAULT="llama3"
EMBEDDING_MODEL_DEFAULT="nomic-embed-text"
VISION_MODEL_DEFAULT="nomic-ai/nomic-embed-text-v1.5"
VISION_EMBEDDING_MODEL=${VISION_EMBEDDING_MODEL:-$VISION_MODEL_DEFAULT}

# Use environment variables or defaults
CHAT_MODEL=${CHAT_MODEL:-$CHAT_MODEL_DEFAULT}
EMBEDDING_MODEL=${EMBEDDING_MODEL:-$EMBEDDING_MODEL_DEFAULT}

# Curated set of chat models exposed by the UI. Kept in sync with
# shared/ai_client/model_catalog.py — any Ollama-backed entry listed there
# belongs here too so the user never hits a "model not installed" dead-end.
# Override via OLLAMA_CHAT_MODELS (space-separated) to customise.
OLLAMA_CHAT_MODELS_DEFAULT="llama3.1:8b gemma3:1b mistral:7b"
OLLAMA_CHAT_MODELS=${OLLAMA_CHAT_MODELS:-$OLLAMA_CHAT_MODELS_DEFAULT}

# Skip pre-pulling the curated set when PULL_CURATED_CHAT_MODELS=false.
# Useful for CI / smoke tests where disk and bandwidth are at a premium.
PULL_CURATED_CHAT_MODELS=${PULL_CURATED_CHAT_MODELS:-true}

pull_if_missing() {
    local model="$1"
    if [ -z "$model" ]; then
        return 0
    fi
    if ollama list | awk '{print $1}' | grep -Fxq "$model"; then
        echo "Model $model already present"
    else
        echo "Pulling $model ..."
        if ollama pull "$model"; then
            echo "Successfully pulled $model"
        else
            # Don't abort the container if one curated model fails — the user
            # can still pick another. Hard-fail only for the configured
            # CHAT_MODEL / EMBEDDING_MODEL below.
            echo "WARNING: failed to pull $model; continuing."
        fi
    fi
}

echo "Starting Ollama server..."
ollama serve &
OLLAMA_PID=$!

# Wait for Ollama to be ready
echo "⏳ Waiting for Ollama server to be ready..."
for i in {1..30}; do
    if curl -s http://localhost:11434/api/tags > /dev/null 2>&1; then
        echo "Ollama server is ready!"
        break
    fi
    echo "   Attempt $i/30: Waiting for Ollama..."
    sleep 2
done

# Check if using Ollama provider
if [ "${AI_PROVIDER}" = "ollama" ]; then
    echo "AI_PROVIDER=ollama detected. Pulling local models..."

    # Pull the configured chat model (hard-fail on error: the app can't
    # function without its active chat model).
    echo "Pulling chat model: $CHAT_MODEL"
    if ! ollama list | awk '{print $1}' | grep -Fxq "$CHAT_MODEL"; then
        ollama pull "$CHAT_MODEL"
        echo "Successfully pulled chat model: $CHAT_MODEL"
    else
        echo "Chat model $CHAT_MODEL already exists"
    fi

    # Pull embedding model (hard-fail).
    echo "Pulling embedding model: $EMBEDDING_MODEL"
    if ! ollama list | awk '{print $1}' | grep -Fxq "$EMBEDDING_MODEL"; then
        ollama pull "$EMBEDDING_MODEL"
        echo "Successfully pulled embedding model: $EMBEDDING_MODEL"
    else
        echo "Embedding model $EMBEDDING_MODEL already exists"
    fi

    # Pull vision model if specified and not the default
    if [ -n "$VISION_EMBEDDING_MODEL" ] && [ "$VISION_EMBEDDING_MODEL" != "nomic-ai/nomic-embed-text-v1.5" ]; then
        echo "Pulling vision model: $VISION_EMBEDDING_MODEL"
        pull_if_missing "$VISION_EMBEDDING_MODEL"
    fi

    # Pre-pull the curated chat-model catalog so the model switcher always
    # has something to offer. Best-effort: any single failure is logged but
    # does not abort startup.
    if [ "$PULL_CURATED_CHAT_MODELS" = "true" ]; then
        echo "Pre-pulling curated chat models: $OLLAMA_CHAT_MODELS"
        for m in $OLLAMA_CHAT_MODELS; do
            pull_if_missing "$m"
        done
    else
        echo "PULL_CURATED_CHAT_MODELS=false — skipping curated chat-model pre-pull"
    fi

    echo "All models ready!"
    ollama list
else
    echo "AI_PROVIDER not set to ollama. Skipping model downloads."
fi

echo "Ollama is ready to serve requests on port 11434"

# Keep the server running
wait $OLLAMA_PID
