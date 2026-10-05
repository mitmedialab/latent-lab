#!/bin/bash
# ============================================
# Native macOS OCR Parser Runner
# ============================================
# Runs the parser service natively on macOS with MPS/MLX acceleration.
# This script is designed to work alongside Docker services.
#
# Features:
#   - Automatically creates and sets up venv if not present
#   - Installs all dependencies including custom_docling
#   - Uses MPS/MLX acceleration on Apple Silicon
#
# Usage:
#   ./run_native.sh              # Use default Python
#   PARSER_PYTHON=/path/to/python ./run_native.sh   # Specific interpreter
#   PARSER_VENV_DIR=/path/to/venv ./run_native.sh   # Venv location override
#
# The Electron app sets PARSER_PYTHON to its uv-managed interpreter (so
# no system Python is required) and PARSER_VENV_DIR to a writable
# location outside the .app bundle.
#
# The script connects to:
#   - Ollama at localhost:11434 (Docker container exposed port)
# ============================================

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Venv location — defaults to the historical in-tree .venv for dev runs
VENV_DIR="${PARSER_VENV_DIR:-$SCRIPT_DIR/.venv}"

# Color output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}============================================${NC}"
echo -e "${BLUE}  Native macOS OCR Parser with MPS/MLX${NC}"
echo -e "${BLUE}============================================${NC}"

# Find Python executable
find_python() {
    if [ -n "$PARSER_PYTHON" ] && [ -x "$PARSER_PYTHON" ]; then
        echo "$PARSER_PYTHON"
    elif command -v python3.14 &> /dev/null; then
        echo "python3.14"
    elif command -v python3.13 &> /dev/null; then
        echo "python3.13"
    elif command -v python3.12 &> /dev/null; then
        echo "python3.12"
    elif command -v python3 &> /dev/null; then
        echo "python3"
    else
        echo ""
    fi
}

# Create and setup venv if it doesn't exist
setup_venv() {
    echo -e "${YELLOW}No venv at $VENV_DIR. Setting up virtual environment...${NC}"

    # Find a base Python (PARSER_PYTHON override, then system)
    SYS_PYTHON=$(find_python)
    if [ -z "$SYS_PYTHON" ]; then
        echo -e "${RED}Error: Python not found. Please install Python 3.12+${NC}"
        exit 1
    fi

    echo -e "${BLUE}Using base Python: $SYS_PYTHON${NC}"
    "$SYS_PYTHON" --version

    # Create venv
    echo -e "\n${BLUE}Creating virtual environment...${NC}"
    "$SYS_PYTHON" -m venv "$VENV_DIR"

    # Activate it
    source "$VENV_DIR/bin/activate"
    PYTHON="$VENV_DIR/bin/python"
    
    # Upgrade pip
    echo -e "\n${BLUE}Upgrading pip...${NC}"
    $PYTHON -m pip install --upgrade pip
    
    # Install requirements
    echo -e "\n${BLUE}Installing dependencies (this may take a few minutes)...${NC}"
    $PYTHON -m pip install -r requirements-native.txt
    
    # Install custom docling
    echo -e "\n${BLUE}Installing custom docling...${NC}"
    if [ -n "$PARSER_VENV_DIR" ]; then
        # Managed (Electron) venv: non-editable copy so the install writes
        # nothing into the app bundle (read-only on a DMG mount; writes
        # would break the .app signature).
        $PYTHON -m pip install ./custom_docling
    else
        $PYTHON -m pip install -e ./custom_docling
    fi
    
    echo -e "\n${GREEN}Virtual environment setup complete!${NC}"
}

# Check for existing venv or create one
if [ -d "$VENV_DIR" ]; then
    echo -e "${GREEN}Found venv at $VENV_DIR, activating...${NC}"
    # Deactivate any existing venv first
    if [ -n "$VIRTUAL_ENV" ]; then
        echo -e "${YELLOW}Deactivating inherited venv: $VIRTUAL_ENV${NC}"
        deactivate 2>/dev/null || true
    fi
    source "$VENV_DIR/bin/activate"
    PYTHON="$VENV_DIR/bin/python"
else
    # Auto-create venv
    setup_venv
fi

echo -e "${GREEN}Using Python: $PYTHON${NC}"
$PYTHON --version

# Check for MLX (install if missing)
echo -e "\n${BLUE}Checking MLX availability...${NC}"
if ! $PYTHON -c "import mlx.core as mx" 2>/dev/null; then
    echo -e "${YELLOW}MLX not found, installing...${NC}"
    $PYTHON -m pip install mlx mlx-vlm
fi
$PYTHON -c "import mlx.core as mx; print('  MLX: OK ✓')"

# Check for MPS
echo -e "\n${BLUE}Checking MPS/Metal availability...${NC}"
$PYTHON -c "
import torch
if torch.backends.mps.is_available():
    print('  MPS/Metal: Available ✓')
else:
    print('  MPS/Metal: Not available (will use CPU)')
" 2>/dev/null || echo -e "${YELLOW}  PyTorch MPS check skipped${NC}"

# Environment variables for the parser
export PARSER_EMBEDS="${PARSER_EMBEDS:-false}"
export PDF_BATCH_WORKERS="${PDF_BATCH_WORKERS:-4}"
export PORT="${PORT:-8085}"

# Ollama connection - reaches Docker container via localhost
export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://localhost:11434}"
export OLLAMA_EMBEDDING_MODEL="${OLLAMA_EMBEDDING_MODEL:-nomic-embed-text}"
export OLLAMA_TIMEOUT="${OLLAMA_TIMEOUT:-120}"

# Image captioning with MLX VLM
# Note: Use SmolVLM for captioning, NOT SmolDocling (which is for DocTags extraction)
export IMAGE_CAPTIONING="${IMAGE_CAPTIONING:-true}"
export IMAGE_VLM_REPO="${IMAGE_VLM_REPO:-mlx-community/SmolVLM-256M-Instruct-8bit}"

# Processing configuration
export VLM_NUM_WORKERS="${VLM_NUM_WORKERS:-1}"
export USE_VLM_FOR_PICTURES="${USE_VLM_FOR_PICTURES:-true}"

echo -e "\n${BLUE}Configuration:${NC}"
echo -e "  PARSER_EMBEDS: $PARSER_EMBEDS"
echo -e "  PDF_BATCH_WORKERS: $PDF_BATCH_WORKERS"
echo -e "  OLLAMA_BASE_URL: $OLLAMA_BASE_URL"
echo -e "  OLLAMA_EMBEDDING_MODEL: $OLLAMA_EMBEDDING_MODEL"
echo -e "  IMAGE_CAPTIONING: $IMAGE_CAPTIONING"
echo -e "  IMAGE_VLM_REPO: $IMAGE_VLM_REPO"
echo -e "  PORT: $PORT"

# Check Ollama connection
echo -e "\n${BLUE}Checking Ollama connection...${NC}"
if curl -s "$OLLAMA_BASE_URL/api/tags" > /dev/null 2>&1; then
    echo -e "  Ollama at $OLLAMA_BASE_URL: ${GREEN}Connected ✓${NC}"
else
    echo -e "  Ollama at $OLLAMA_BASE_URL: ${YELLOW}Not available${NC}"
    echo -e "  ${YELLOW}(Embeddings will fail if PARSER_EMBEDS=true)${NC}"
fi

echo -e "\n${GREEN}Starting OCR Parser on port $PORT...${NC}"
echo -e "${BLUE}Press Ctrl+C to stop${NC}\n"

# Start the FastAPI server
exec $PYTHON -m uvicorn main:app --host 0.0.0.0 --port "$PORT" --reload
