# CuraMind

**Knowledge Graph-Centric Patient-Aware Clinical Evidence Retrieval and Decision Support**

## Overview

CuraMind is a clinical evidence retrieval and decision support system focused on **Coronary Artery Disease (CAD)**. It collects and structures peer-reviewed medical literature, builds a tri-modal medical knowledge base (PostgreSQL + `pgvector`, `rank_bm25`, and Neo4j Knowledge Graph), incorporates patient clinical context into query reformulation, retrieves hybrid evidence, removes duplicates, and ranks evidence using a multi-criteria weighted scoring model with full source traceability.

> **System Boundary:** CuraMind is designed strictly for clinical evidence retrieval and decision support. It does not perform autonomous diagnosis, prescribe treatments, or replace clinical judgment.

## Objectives

- Collect CAD clinical evidence across five categories: Clinical Practice Guidelines (ESC), Original Research Papers (PMC), Systematic Reviews (Cochrane Library), RCT Publications (PubMed/PMC), and Clinical Trial Records (ClinicalTrials.gov).
- Preprocess and chunk clinical documents with section awareness and source metadata preservation.
- Construct three complementary retrieval stores sharing common `document_id` and `chunk_id` identifiers:
  - Relational & Vector Store: **PostgreSQL + `pgvector`**
  - Lexical Keyword Index: **`rank_bm25`**
  - Medical Knowledge Graph: **Neo4j**
- Process structured patient clinical context across 7 clinical categories and generate patient-aware queries tailored for each retrieval method.
- Deduplicate exact and near-duplicate evidence chunks, apply patient-aware weighted ranking, export results (JSON/CSV), and evaluate retrieval and ranking performance.

## Technology Stack

- **Language & Runtime:** Python 3.13, `venv`, `PyYAML`, `python-dotenv`
- **Relational & Vector Storage:** PostgreSQL (Supabase/local) with `pgvector`
- **Keyword Retrieval:** `rank_bm25`
- **Knowledge Graph:** Neo4j Community Edition, Cypher
- **NLP, Embeddings & LLM (Upcoming Phases):** ScispaCy, BioBERT-based Sentence-Transformers, Gemini 2.5 Flash-Lite API, Pydantic, Scikit-learn, `tiktoken`
- **Document Extraction (Upcoming Phases):** PyMuPDF, BeautifulSoup4, ElementTree

## Project Structure (Phase 1 Initial Layout)

```text
CuraMind/
├── Docs/               # Architecture, DB design, roadmap, and module split docs
├── config/             # Central YAML configuration files
│   └── settings.yaml
├── data/
│   ├── raw/            # Raw collected clinical documents
│   ├── processed/      # Cleaned documents and evidence chunks
│   └── sample/         # Sample patient profiles and queries
├── storage/            # DB schemas, BM25 indexes, and Cypher graph schemas
├── src/                # Python source modules and shared utilities
│   ├── __init__.py
│   └── logging_config.py
├── scripts/            # CLI execution scripts
├── tests/              # Automated unit and integration tests
├── results/            # Retrieval, ranking, and evaluation outputs
├── .env.example        # Environment variable template
├── .gitignore
├── requirements.txt
└── README.md
```

## Environment Setup

### 1. Prerequisites

- Python 3.10+ (verified with Python 3.13.7)
- Git

### 2. Create and Activate Virtual Environment

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your local/cloud credentials:

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**

```bash
cp .env.example .env
```

## Installing Dependencies

With `.venv` activated, upgrade `pip` (optional) and install the project dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```
