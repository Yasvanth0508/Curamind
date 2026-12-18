# CURAMIND – PROJECT FOLDER STRUCTURE

```text
CuraMind/
│
├── data/
│   ├── raw/
│   │   ├── guidelines/
│   │   ├── research_papers/
│   │   ├── systematic_reviews/
│   │   ├── rcts/
│   │   └── clinical_trials/
│   │
│   ├── processed/
│   │   ├── cleaned_documents/
│   │   └── evidence_chunks/
│   │
│   └── sample/
│       ├── sample_patient.json
│       └── sample_queries.json
│
├── storage/
│   ├── postgres/
│   │   └── schema.sql
│   │
│   ├── bm25/
│   │   ├── bm25_index.pkl
│   │   └── chunk_mapping.json
│   │
│   └── knowledge_graph/
│       └── graph_schema.cypher
│
├── src/
│   │
│   ├── collection/
│   │   ├── esc_collector.py
│   │   ├── pmc_collector.py
│   │   ├── cochrane_collector.py
│   │   ├── pubmed_collector.py
│   │   └── clinical_trials_collector.py
│   │
│   ├── preprocessing/
│   │   ├── document_loader.py
│   │   ├── text_extractor.py
│   │   ├── text_cleaner.py
│   │   ├── section_parser.py
│   │   ├── metadata_extractor.py
│   │   ├── chunk_generator.py
│   │   └── preprocessing_pipeline.py
│   │
│   ├── knowledge_base/
│   │   ├── database_loader.py
│   │   ├── embedding_generator.py
│   │   ├── bm25_builder.py
│   │   ├── entity_extractor.py
│   │   ├── relationship_extractor.py
│   │   ├── graph_builder.py
│   │   └── knowledge_base_pipeline.py
│   │
│   ├── patient_context/
│   │   ├── patient_loader.py
│   │   └── context_processor.py
│   │
│   ├── query_processing/
│   │   ├── query_processor.py
│   │   └── patient_aware_query_generator.py
│   │
│   ├── retrieval/
│   │   ├── bm25_retriever.py
│   │   ├── semantic_retriever.py
│   │   ├── graph_retriever.py
│   │   └── hybrid_retriever.py
│   │
│   ├── ranking/
│   │   ├── evidence_deduplicator.py
│   │   ├── relevance_scorer.py
│   │   └── ranking_pipeline.py
│   │
│   ├── evaluation/
│   │   ├── test_queries.json
│   │   ├── relevance_labels.json
│   │   ├── retrieval_evaluator.py
│   │   ├── ranking_evaluator.py
│   │   └── metrics.py
│   │
│   └── output/
│       └── result_exporter.py
│
├── scripts/
│   ├── collect_documents.py
│   ├── preprocess_documents.py
│   ├── build_knowledge_base.py
│   ├── run_retrieval.py
│   ├── rank_evidence.py
│   └── export_results.py
│
├── config/
│   ├── settings.yaml
│   ├── chunking.yaml
│   ├── retrieval.yaml
│   └── ranking.yaml
│
├── tests/
│   ├── test_preprocessing.py
│   ├── test_retrieval.py
│   ├── test_deduplication.py
│   └── test_ranking.py
│
├── results/
│   ├── retrieval_results/
│   ├── ranked_evidence/
│   └── evaluation_reports/
│
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```
