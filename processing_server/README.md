# Processing Server

## Overview

The **Processing Server** is the computational backbone of LatentLab, responsible for dataset processing, AI analysis, and real-time monitoring. It handles data ingestion, embedding generation, clustering, and communicates with the app server via WebSocket.

> **Note:** In every Docker deployment mode this service runs in its own container (`make run dev` and the other modes). The macOS desktop app (`electron-app/`, ADR-024) runs the same code natively inside a managed Python venv — there is no separate code path. Starting it by hand outside those two orchestrators is not a supported workflow.

## Key Features

- **Dataset Processing**: Complete pipeline for data ingestion and transformation
- **AI Integration**: OpenAI embeddings and topic extraction
- **Parallel Processing**: Concurrent dataset processing with progress tracking
- **Live Folder Monitoring**: Real-time file system watching
- **Clustering & Reduction**: K-means or HDBSCAN clustering and UMAP dimensionality reduction
- **Top-Down Topic Extraction**: Cluster-first topic labeling as alternative to per-item extraction
- **WebSocket Communication**: Real-time progress updates

## Core Components

### Main Application (main.py)
- WebSocket server for real-time communication
- File system monitoring for live datasets
- Processing coordination and progress updates

### Dataset Processor (dataset_processor.py)
- 12-step processing pipeline with two modes:
  - **Bottom-up** (default): Per-item LLM topic extraction, then K-means clustering
  - **Top-down**: Embeddings → UMAP → HDBSCAN clustering → LLM labels per cluster (O(k) instead of O(n) LLM calls)
- Embedding generation, clustering, and dimensionality reduction

### Parallel Processor (parallel_processor.py)
- Concurrent processing management
- Status tracking and performance metrics
- Error handling and resource management

## Directory Structure

```
processing_server/
├── main.py                 # WebSocket server and coordination
├── dataset_processor.py    # Complete processing pipeline
├── parallel_processor.py   # Parallel processing management
├── utils/                  # Processing utilities
├── config/                 # Configuration files
├── logs/                   # Processing logs
├── thumbnails/             # Generated thumbnails
├── datasets/               # Dataset storage
└── pyproject.toml          # Dependencies
```

## Topic Extraction Modes

### Bottom-Up (default)

Per-item LLM calls extract 3 topics each (O(n) calls), topics are deduplicated, embedded separately, and placed via UMAP transform. Set `TOPIC_MODE=bottom_up` or leave unconfigured.

### Top-Down

Cluster embeddings first with HDBSCAN, sample representative items per cluster, and LLM-label them (O(k) calls). Topics are placed at cluster centroid positions in 2D space. Set `TOPIC_MODE=top_down` and `CLUSTERING_METHOD=hdbscan` in your `.env` or in `dataset.settings`.

**Top-down pipeline order:**
1. Generate embeddings
2. Store objects to DB
3. UMAP dimensionality reduction
4. HDBSCAN clustering on high-dimensional embeddings
5. Sample representative items per cluster, LLM-label each cluster
6. Store topics at cluster centroid 2D coordinates
7. Generate thumbnails
8. Finalize

**Configuration** (via `dataset.settings` JSON or environment variables):

| Setting | Default | Description |
|---------|---------|-------------|
| `topic_mode` | `bottom_up` | `bottom_up` or `top_down` |
| `clustering_method` | `kmeans` | `kmeans` or `hdbscan` |
| `hdbscan_min_cluster_size_pct` | `5` | Min cluster size as % of dataset (min 5 absolute) |
| `hdbscan_min_samples` | `5` | HDBSCAN min_samples parameter |
| `cluster_selection_method` | `eom` | HDBSCAN cluster selection: `eom` or `leaf` |
| `topdown_sample_size` | `10` | Items sampled per cluster for LLM labeling |

## Key Dependencies

- **OpenAI**: Text embeddings and content analysis
- **scikit-learn**: K-means clustering and ML utilities
- **HDBSCAN**: Density-based clustering for top-down topic extraction
- **UMAP**: Dimensionality reduction
- **WebSockets**: Real-time communication
- **Watchdog**: File system monitoring

## Setup and Commands

For environment setup, deployment instructions, and container management, see the [main README](../README.md). 