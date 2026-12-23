# CuraMind · Part 1 integration contracts

**Receiving implementation:** `part2-functional-testing` at `d9057d4` plus local changes, including the edited [contracts](../src/contracts.py). Line references describe this working tree. **READY** means the named interface exists in source, not that a live ingestion succeeded. **Policy** means a proposed Part 1 check, not a new Part 2 requirement. See the [readiness audit](Part2-Readiness-Audit.md) for execution limits and the full storage inventory.

## 1. The boundary — READY

The caller supplies **one `PreprocessedCorpusBatch`**, not a path, a list of strings, separate arrays passed as positional arguments, or four prebuilt stores. Collection → extraction → cleaning/sectioning → chunking are upstream work. Only their boundary models exist. The in-memory batch is authoritative; separate UTF-8 files are a reproducible transport.

| Point | Existing interface | What crosses the boundary |
|---|---|---|
| Collection | `CollectedDocumentRecord` (contracts:577) | Required `metadata: DocumentMetadata`, `raw_file_path: str` (nonblank), `file_format: str` matching `^(pdf\|html\|xml\|json)$`. No file, MIME, hash, licence or parser check. Not passed to ingestion. |
| Metadata | `read_json_models(path, DocumentMetadata)` (797) | JSON array preferred; a single object is wrapped in a list. Returns `list[DocumentMetadata]`. |
| Chunks | `KnowledgeBasePipeline.load_chunks_from_jsonl(jsonl_path: Path \| str)` (61) | Static wrapper for `read_jsonl_models(path, EvidenceChunk)` (826). One JSON object per nonblank line, no array wrapper. Returns `list[EvidenceChunk]`, not a batch. |
| Assembly | `PreprocessedCorpusBatch(documents=docs, chunks=chunks)` (585) | Both lists required, no defaults. Also accepts nested objects through `model_validate`. Validates children and rejects each chunk whose `document_id` is absent from the set of document IDs. |
| Execution | `KnowledgeBasePipeline.run(batch)` (95) | Expects an already validated instance; no parsing, preflight, schema creation or dry-run switch. Returns `KnowledgeBaseSummary` only on full completion. |

`write_json_models` (814) writes a formatted JSON array; `write_jsonl_models` (847) writes one `model_dump_json()` per line. Both create parents and can overwrite; use fresh destinations only. Readers wrap file/JSON errors as `DataExchangeError` and Pydantic failures as `ContractValidationError` (JSONL includes validation line number). Direct model construction can raise `ValidationError`; ID helpers raise `IDConsistencyError`. Do not assume all exceptions are wrapped.

**Minimal illustrative wire data** (invented, not an approved source). First the metadata file:

```json
[{"document_id":"CAD_DOC_031","title":"Example CAD glossary","document_type":"Original Research","source":"Example archive","publication_year":2024,"doi":null,"source_url":"https://example.org/illustration/31"}]
```

Then one physical JSONL line:

```jsonl
{"chunk_id":"CAD_DOC_031_CHUNK_001","document_id":"CAD_DOC_031","content":"The glossary lists coronary artery disease and chest pain."}
```

This demonstrates shape only. Enrich the real chunk as below; do not fabricate a token count or a relationship from this example.

## 2. Corpus fields — READY

[ContractBaseModel](../src/contracts.py#L227) strips strings, validates assignment, uses enum values and permits population by name. No global strict mode or extra-field prohibition: Pydantic's default extra handling ignores unknown keys on these models. Emit native JSON types; compare input keys before validation. Do not store provenance in undeclared fields. `DocumentType` (114) accepts exactly **Clinical Guideline**, **Original Research**, **Systematic Review**, **RCT**, **Clinical Trial** (case-sensitive). A literal `null` is not an omitted nonnullable default.

### DocumentMetadata (contracts:243–275)

| Field | Type | Required / default | Validation | Actual use |
|---|---|---|---|---|
| `document_id` | `str` | Yes / none | ≤50, document pattern below | SQL PK, parent join, batch membership and all chunk prefixes. |
| `title` | `str` | Yes / none | Nonblank after trim | Document column, both SQL read paths; ranked detail and export via metadata. |
| `document_type` | `DocumentType` | Yes / none | Exact value above | Document column, both reads, selects quality rubric; not a quality score by itself. Exported. |
| `source` | `str` | No / `"Unknown"` | Nonblank, ≤100 | Document column, both reads, attribution and possible quality indicator source in scorer; exported. Supply real attribution. |
| `publication_year` | `int` | Yes / none | 1901–2100 inclusive | Stored, read, ranked for recency and exported. Current scorer rejects years after 2026. |
| `doi` | `str` or null | No / `None` | ≤255; no syntax, uniqueness or nonblank check in model | SQL unique if non-null, selected by `get_chunks_by_ids`, not `similarity_search`; ranked detail, not current export item. |
| `source_url` | `str` | Yes / none | Nonblank, starts with literal `http://` or `https://`; no host/reachability validation | Document column, both reads, citation in export. |
| `created_at` | `datetime` or null | No / `None` | Pydantic datetime, no timezone rule | Exchange only; loader omits it on insert and update. SQL default supplies insert timestamp. |

### EvidenceChunk (contracts:277–326)

All twelve fields are below. Only the first three are persisted in `evidence_chunks`. Optional fields all default to `None` and accept null; no automatic parent metadata copy or parity check.

| Field | Type | Required / default | Validation | Actual use |
|---|---|---|---|---|
| `chunk_id` | `str` | Yes / none | ≤80, chunk pattern, correct parent prefix | SQL PK, vector key, ordered lexical mapping, graph evidence, deduplication, ranking and export. |
| `document_id` | `str` | Yes / none | ≤50, document pattern, exact prefix before `_CHUNK_` | SQL FK, graph node and edge provenance, citation link. |
| `content` | `str` | Yes / none | Nonblank; `AliasChoices("content", "text")` in that order. Canonical output `content`. | SQL text; sole textual input to embedding, BM25 and both rule extractors. Also text comparison, relevance and export via metadata. |
| `document_type` | `DocumentType` or null | No / `None` | Exact enum | Rubric selection, detail and export when metadata supplied. |
| `source` | `str` or null | No / `None` | ≤100, no nonblank check | Attribution, detail, export. |
| `title` | `str` or null | No / `None` | No minimum length | Detail and export. |
| `section` | `str` or null | No / `None` | No minimum length | `RankedEvidenceDetail.section` only if supplied; no SQL column or current export field. |
| `publication_year` | `int` or null | No / `None` | 1901–2100 | Recency, detail, export; same scorer restriction. |
| `doi` | `str` or null | No / `None` | ≤255 | Detail if supplied; no chunk-level SQL or export field. |
| `source_url` | `str` or null | No / `None` | No URL validator on chunk | Attribution and export; copy validated document URL. |
| `chunk_index` | `NonNegativeInt` or null | No / `None` | Integer ≥0, not checked against suffix | Exchange/order audit only; no consumer in ingestion. |
| `token_count` | `PositiveInt` or null | No / `None` | Integer >0, no upper bound, tokenizer or recount | Exchange/QC only. Does not prevent encoder truncation. |

### IDs and preflight — PARTIALLY READY

[Patterns and helpers](../src/contracts.py#L175): `^CAD_DOC_\d{3,}$`, `^CAD_DOC_\d{3,}_CHUNK_\d{3,}$`. `format_document_id(index)` requires a positive ordinal, pads to at least three digits, but does not check the final document length. `format_chunk_id(document_id, chunk_index)` checks parent pattern, positive ordinal and final length ≤80. The patterns alone permit `000`. `extract_document_id_from_chunk_id` validates then splits; `validate_chunk_belongs_to_document` checks the prefix, not the entire syntax.

**Policy:** reserve stable positive document numbers in a versioned source manifest, independent of file enumeration. Emit ASCII decimal IDs. Use one-based per-document suffixes; for the optional field use zero-based `chunk_index`, so the first chunk is `_CHUNK_001` with index `0`, as in [sample chunks](../data/sample/sample_chunks.jsonl). [Synthetic validation](../scripts/validate_test_dataset.py#L86) checks consecutive suffixes; the synthetic chunks omit this optional field. Never pass zero to the formatter. Reject renumbering on an existing target; changed text or segmentation requires a reviewed new snapshot. Sample and synthetic IDs overlap.

`PreprocessedCorpusBatch` does **not** require nonempty lists, unique IDs or DOIs, a chunk for every parent, sequential suffixes, matching copied metadata or lexical/encoder suitability. Reject those defects before any write. Reject conflicting `text` and `content`, invalid URLs, NUL characters and blank source evidence. Copy the six bibliographic fields shared with the parent exactly. Use null for missing DOI, detect normalized DOI collisions, and review the year against ranking configuration. Validate the serialized round trip rather than mutating lists after validation.

## 3. What the pipeline generates — READY interfaces

These are **not** additional Part 1 payload files. Except where noted, fields are required and have no defaults. `Sequence` is the method input, `list` the generated result.

| Contract | Exact fields and constraints | Relationship / consumer |
|---|---|---|
| `ChunkEmbeddingRecord` (contracts:513) | `embedding_id: PositiveInt` or null defaults `None`; `chunk_id: str` ≤80 with chunk regex; `embedding: list[float]` nonempty. | One per chunk in generator order. Model alone does not enforce 768, finiteness or unit norm. SQL assigns ID. |
| `BM25ChunkMapping` (528) | `index_to_chunk_id: list[str]`, required, regex per ID and no duplicate; no explicit max length or nonempty list rule. | Position in tokenized corpus and score array → chunk key. Builder rejects empty input. |
| `GraphEntityNode` (546) | `label: Neo4jNodeLabel`, nonblank `entity_id: str`, `name: str`. | Generic DTO, label enum includes `EvidenceChunk`; **not** the entity write interface. |
| `GraphEvidenceLink` (554) | `entity_label: Neo4jNodeLabel`, nonblank `entity_id: str`, `chunk_id: str` ≤80, `document_id: str` ≤50. Validates both patterns and parent. | Built inside `upsert_entities`, one support link per entity/chunk mention. |
| `ExtractedEntity` ([entity extractor:52](../src/knowledge_base/entity_extractor.py#L52)) | Nonblank `entity_id: str`, `name: str`; `label: MedicalEntityType`; `chunk_id: str` ≤80; `document_id: str` ≤50; `source_method: str = "pattern"`. | Seven medical labels only. IDs copied from chunk; no pattern/parent validator here. Multiple chunks can mention one entity. |
| `ExtractedRelationship` ([relationship extractor:244](../src/knowledge_base/relationship_extractor.py#L244)) | `source_label`, `target_label`: `MedicalEntityType`; nonblank `source_id`, `target_id`: `str`; `relationship_type: Neo4jRelationshipType`; `chunk_id: str` ≤80; `document_id: str` ≤50; nonblank `supporting_sentence: str`; nonblank `validation_method: str = "sentence_cue_rule_v1"`; `validation_status: Literal["validated"] = "validated"`. | Rejects `SUPPORTED_BY` and wrong directed endpoint labels. ID lengths only for provenance; text containment, ID existence, parent and linguistic truth are not model checks. |

### Relational and vector write contracts

[DatabaseLoader](../src/knowledge_base/database_loader.py#L248) expects schema already applied. Each call returns submitted row count, not newly inserted rows. See [schema](../storage/postgres/schema.sql) and [audit](Part2-Readiness-Audit.md) for types, constraints and transaction boundaries.

| Call | Insert / update on conflict |
|---|---|
| `insert_documents(documents: Sequence[DocumentMetadata]) -> int` | `documents` keyed by `document_id`; sets `title, document_type, source, publication_year, doi, source_url`. No DOI conflict resolution across IDs. |
| `insert_evidence_chunks(chunks: Sequence[EvidenceChunk]) -> int` | `evidence_chunks` keyed by `chunk_id`; sets `document_id, content`. |
| `insert_chunk_embeddings(embeddings: Sequence[ChunkEmbeddingRecord]) -> int` | `chunk_embeddings` keyed by unique `chunk_id`; sets `embedding`. `format_vector_literal` checks dimension and renders bracketed floats to eight decimals, cast with `%s::vector`. |

[EmbeddingGenerator](../src/knowledge_base/embedding_generator.py#L51) lazily caches `SentenceTransformer(config.model_name, device=device)`; `auto` maps to `None`. [Settings](../config/settings.yaml): **`pritamdeka/S-PubMedBert-MS-MARCO`**, 768 dimensions, cosine, `normalize_embeddings: true`, batch size 32. No added title, task prefix or tokenization by Part 1. `generate_chunk_embeddings(chunks)` → `encode_texts([chunk.content, …])` → `list[ChunkEmbeddingRecord]` zipped in order. Strips each string, empty sequence returns `[]`, blank entry raises `ValueError`. One encode call with internal batches, progress disabled; injected encoder receives the whole stripped list and bypasses model options. Wrong vector count, width or nonfinite values raise `StorageAlignmentError`; no generator unit-norm assertion. [SemanticRetriever](../src/retrieval/semantic_retriever.py) uses `generate_embedding` → same `encode_texts`, checks configured metric, calls `similarity_search`. Ensure identical model revision and tokenizer for both; vectors contain no model version.

**Policy:** the local snapshot `96786c7024f95c5aac7f2b9a18086c7b97b23036` has `sentence_bert_config.json` max sequence length 350, versus BERT positional capacity 512; `tokenizer.json` uses uncased WordPiece and single-sequence `[CLS] … [SEP]`; pooling config is 768-wide mean pooling. These are local cache observations, not a hard-coded generator limit. Check the actual loaded tokenizer and model cap before release. Count final stripped text without truncation, **including specials** for `token_count`; at this snapshot allow at most 350 total, 348 body pieces with two specials. Keep clinical punctuation, qualifiers, doses and case in stored text. Never substitute word/BM25 counts.

### BM25 write and read contracts

[BM25IndexBuilder](../src/knowledge_base/bm25_builder.py#L122) `build_index(chunks: Sequence[EvidenceChunk]) -> BM25ArtifactBundle` constructs the positional mapping first, then `BM25Tokenizer.tokenize(content)` per chunk and `rank_bm25.BM25Okapi` with `k1=1.5`, `b=0.75`. Lowercase, replace `[^\w\s-]` with spaces, collapse whitespace, split and keep length ≥2. Hyphens and underscores survive; punctuation can split decimals. No stemming, stop-word list or model tokenizer. Reject chunks without usable alphanumeric terms upstream.

`save_index(bundle, index_path=None, mapping_path=None) -> tuple[Path, Path]` writes a pickle dictionary with `bm25` (index) and `tokenized_corpus` (`list[list[str]]`), then JSON `{"index_to_chunk_id":["CAD_DOC_031_CHUNK_001"]}` in identical order. Defaults from `settings.bm25`: `storage/bm25/bm25_index.pkl` and `storage/bm25/chunk_mapping.json`. `load_index` checks lengths and validates mapping; equal lengths cannot detect permutations. Trusted artifacts only. `update_index` merges by ID and rebuilds; `run` never calls it. [BM25Retriever](../src/retrieval/bm25_retriever.py) reads its own `retrieval.bm25` paths, reuses builder tokenization and additionally excludes query tokens without alphanumerics. It checks score/corpus/mapping lengths, uses positive scores only, sorts descending then by ID, normalizes by the top score and derives parent from ID. Refresh cached bundles on snapshot changes.

### Graph writes — READY interfaces, PARTIALLY READY clinical coverage

[RuleBasedEntityExtractor](../src/knowledge_base/entity_extractor.py#L86) implements `extract(chunk: EvidenceChunk) -> list[ExtractedEntity]`; `BaseEntityExtractor.extract_batch(chunks)` concatenates per-chunk lists. Literal, escaped word-boundary search in lowercased content; default terms are listed in full. No stemming, abbreviation expansion or assertion filter on mentions.

| `MedicalEntityType` value | ID property / prefix | Default terms |
|---|---|---|
| Disease | `disease_id` / DIS | coronary artery disease, chronic coronary syndrome, myocardial infarction, hypertension, diabetes mellitus, heart failure |
| Symptom | `symptom_id` / SYM | chest pain, angina, breathlessness, dyspnea, palpitations |
| Medication | `medication_id` / MED | aspirin, clopidogrel, statin, atorvastatin, beta-blocker, ace inhibitor |
| Treatment | `treatment_id` / TRT | percutaneous coronary intervention, coronary artery bypass grafting, revascularization, antiplatelet therapy |
| RiskFactor | `risk_id` / RSK | smoking, hyperlipidemia, high cholesterol, obesity, family history |
| DiagnosticTest | `test_id` / TST | ecg, electrocardiogram, echocardiography, coronary angiography, troponin |
| ClinicalOutcome | `outcome_id` / OUT | major adverse cardiovascular events, mortality, stroke, bleeding |

Canonical display is title case for terms longer than three characters, uppercase otherwise. `generate_entity_id` strips, lowercases and collapses whitespace, hashes `label.value:normalized_name` as UTF-8 with SHA-1, and appends the first ten uppercase hex characters to the prefix and underscore. IDs are deduplicated per chunk, not across the batch. Different synonyms can have different IDs. No offsets. The optional `use_scispacy=True` loads the YAML model through `spacy.load`, but never calls it on text or consumes predictions.

[RuleBasedRelationshipExtractor.extract(entities, chunk)](../src/knowledge_base/relationship_extractor.py#L338) returns `list[ExtractedRelationship]`. It filters by chunk ID, groups by label, splits on `(?<=[.!?])\s+|\n+`, finds case-insensitive whole-name spans and tests both mention orders with direction-specific cues **between** nonoverlapping entities. Requires distinct IDs. Examples below are selected from `RELATIONSHIP_CUE_SPECS`, not the entire pattern language.

| Type | Stored direction | Cue examples |
|---|---|---|
| `HAS_SYMPTOM` | Disease → Symptom | presents with; symptom of (reverse text) |
| `TREATED_BY` | Disease → Medication | treated with; prescribed for (reverse) |
| `HAS_TREATMENT` | Disease → Treatment | managed with; indicated for (reverse) |
| `ASSOCIATED_WITH` | Disease → RiskFactor | linked to; risk factor for (reverse) |
| `DIAGNOSED_BY` | Disease → DiagnosticTest | diagnosed by, evaluated with, assessed by |
| `HAS_OUTCOME` | Treatment → ClinicalOutcome | reduces, improves, leads to |
| `INTERACTS_WITH` | Medication → Medication | interacts with, co-administered with, combined with |
| `SUPPORTED_BY` | Each medical label → EvidenceChunk | No clinical cue; created by the builder from a mention. |

Rejects contrast between terms (`however`, `whereas`, `unlike`, `except`, `on the other hand`), negation (`not`, `without`, `ruled out`, `contraindicated`, etc.) or speculation (`may`, `might`, `uncertain`, `if`, etc.) in a window extending 35 characters before the earlier span and 25 after the later one within the sentence. These are regex guards, not clinical scope analysis. Keeps the first passing trimmed sentence per source/type/target per chunk; interaction deduplication uses an unordered pair. Avoid hard line breaks inside sentences, preserve real boundaries and never strip negation. A negative mention can still yield a support link.

[GraphBuilder](../src/knowledge_base/graph_builder.py#L216) uses parameterized values and enum-validated labels/types. With the [Cypher schema](../storage/knowledge_graph/graph_schema.cypher):

1. `upsert_evidence_chunk_nodes(Sequence[EvidenceChunk]) -> int` merges `(:EvidenceChunk {chunk_id})`, sets `document_id`, no text/vector or Document node.
2. `upsert_entities(Sequence[ExtractedEntity]) -> int` merges each medical node by the property above, sets `name`, validates `GraphEvidenceLink`, matches endpoints and merges `(:MedicalLabel)-[:SUPPORTED_BY {document_id}]->(:EvidenceChunk)` where `MedicalLabel` stands for the actual label. `source_method` is not stored.
3. `upsert_relationships(Sequence[ExtractedRelationship]) -> int` matches both label-specific IDs, merges a directed edge by endpoints, type, `chunk_id` and `document_id`, sets `supporting_sentence`, `validation_method`, `validation_status`. No evidence text on the node. All three methods return input lengths, even if a `MATCH` yields nothing.

## 4. Call order and downstream metadata — PARTIALLY READY

[KnowledgeBasePipeline](../src/knowledge_base/knowledge_base_pipeline.py#L40) accepts optional `database_loader`, `embedding_generator`, `bm25_builder`, `entity_extractor`, `relationship_extractor`, `graph_builder`, `settings_path`. Defaults use the classes above. `run` calls the three methods listed in the [audit](Part2-Readiness-Audit.md) in relational/vector → persisted BM25 → graph order. It returns the frozen dataclass `KnowledgeBaseSummary(documents_loaded: int, chunks_loaded: int, embeddings_loaded: int, bm25_indexed_chunks: int, graph_entities_loaded: int, graph_relationships_loaded: int)`. No per-item report or artifact paths. Counts are insufficient to verify success.

Retrievers return identifiers, ranks and scores, **not** full text. `RankingPipeline.rank` accepts `evidence_metadata: dict[str, dict[str, Any]]` keyed by `chunk_id`; construct it from enriched model dumps as in the [manual runner](../scripts/manual_functional_test.py), or join `DatabaseLoader.get_chunks_by_ids` by key, not row order. Joined rows contain `chunk_id, document_id, content, title, document_type, source, publication_year, doi, source_url`, not `section`, offsets, quality annotations or vectors. Preserve those separately. `embeddings_by_chunk_id` assists deduplication; patient-vector relevance specifically reads `meta["embedding"]` with `patient_embedding`. Neither is an extra batch field.

[RelevanceScorer](../src/ranking/relevance_scorer.py#L315) can use a sourced `quality_indicator` or rubric-mapped `quality_indicators`/top-level fields and `update_year`. These are **not** fields of either corpus model. Keep verified optional annotations keyed externally; otherwise leave unavailable. [RankingPipeline](../src/ranking/ranking_pipeline.py#L84) retains DOI and section in details. [ResultExporter](../src/output/result_exporter.py#L132) emits IDs, title, type, source, year, URL and content plus query, retrieval and scoring information, not DOI, section, source paths or token counts. Keep the manifest and source map for citation audits.
