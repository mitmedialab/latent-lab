# App Server

## Overview

The **App Server** is the core API backend for LatentLab, built with **FastAPI**. It handles data processing, AI-powered analysis, dataset management, and user authentication.

> **Note:** In every Docker deployment mode this service runs in its own container (`make run dev` and the other modes). The macOS desktop app (`electron-app/`, ADR-024) runs the same code natively inside a managed Python venv — there is no separate code path. Starting it by hand outside those two orchestrators is not a supported workflow.

## Key Features

- **Dataset Management**: Upload CSV files, Google Sheets, folders, and live folder monitoring
- **AI Integration**: OpenAI embeddings, chat completions, and semantic search
- **Visualization**: Thumbnail generation, atlas creation, and data visualization
- **Authentication**: JWT-based user authentication and access control
- **Storage**: Support for both local (S3-compatible, Versity Gateway) and cloud (GCP) storage

## API Structure

### Main Application (main.py)
Core FastAPI application with comprehensive endpoints:
- `/dataset/*` - Dataset CRUD operations and search
- `/upload/*` - File uploads and Google Sheets integration
- `/dataset/{id}/generate` - AI-powered data generation
- `/dataset/{id}/qa-search` - Natural language search
- Atlas, thumbnail and uploaded-file serving under each dataset's access rules (the object store is private, ADR-083)

### Modern API (v1)
```
/v1/auth/    # User authentication endpoints
```

## Directory Structure

```
app_server/
├── main.py                 # Main FastAPI application
├── api/v1/                # Modern API with authentication
├── utils/                  # Utility functions (slugs, CSV, fields)
├── format/                 # AI-powered field extraction
├── Dockerfile.local        # Development container
├── entrypoint.sh           # Container startup script
└── pyproject.toml          # Dependencies
```

## Setup and Commands

For environment setup, deployment instructions, and database operations, see the [main README](../README.md).

## Key Dependencies

- **FastAPI**: Web framework
- **SQLAlchemy**: Database ORM
- **OpenAI**: AI services
- **Pandas/NumPy**: Data processing
- **Pillow**: Image processing
- **Google Cloud**: Cloud storage and database
- **Versity Gateway**: Local S3-compatible object storage
