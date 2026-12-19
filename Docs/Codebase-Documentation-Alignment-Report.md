# CuraMind — codebase/documentation alignment

## 1. Audit overview

Repository: `Yasvanth0508/Curamind`, branch `part2-functional-testing`, baseline `3530981` **plus local changes**. The working tree, not the roadmap or remote branch, determines current behavior. The comparison below was prepared before editing the guides. Paths are repository-relative; section numbers in the comparison refer to the former documents. No service calls or new tests are required for this documentation review. UNVERIFIED means the inspected code or saved evidence cannot establish the claim.

## 2. Actual implementation summary

Part 1 is **planned, not implemented**. Part 2 has Python library modules plus interactive and scripted synthetic workflows. Patient input and Gemini produce typed requests; lexical, pgvector and graph results flow through hybrid retrieval, duplicate handling, weighted scoring, sorting and validated JSON/CSV. Storage population is separate. See the [module matrix](Module-Wise-Split.md), [runtime requirements](../README.md), [storage reference](DB-design.md) and [contracts](Shared-Contracts.md).

## 3. Documentation mismatch analysis

| Documentation File | Documented Information | Actual Codebase Behavior | Mismatch | Required Documentation Change |
|---|---|---|---|---|
| README.md | Overview: collects and structures published literature | No collection or preprocessing packages; `src/contracts.py` defines `CollectedDocumentRecord` and `PreprocessedCorpusBatch` only as exchange boundaries. | Planned described as live | Start at prepared synthetic evidence. |
| README.md | Stack: Gemini 2.5 and embeddings upcoming | `config/settings.yaml` → `llm.model`, `embedding.model_name`; `PatientAwareQueryGenerator.generate` and `EmbeddingGenerator.encode_texts` are live. | Obsolete stack | State actual models and optional NLP. |
| README.md | Setup stops after generic dotenv and pip | `scripts/verify_test_infrastructure.py:test_environment`, `check_project`; `scripts/manual_functional_test.py:Session.environment`; `scripts/audit_part2.py:foundation`. | No documented runnable test path | Separate local tests, prerequisites, write-capable setup and live commands. |
| README.md | Broad Python 3.10+ claim | `scripts/manual_functional_test.py:Session.semantic` calls `hashlib.file_digest` (Python 3.11+); previous audit used 3.13.7. | All versions UNVERIFIED | Use observed runtime; do not promise universal compatibility. |
| Docs/Folder-Structure.md | Lists collectors, preprocessing, evaluation and speculative CLIs | Recursive inventory of `src/`, `tests/`, `scripts/` and `config/`; no such implementations. | Design tree presented as checkout | Replace with verified tree and distinguish generated/ignored paths. |
| Docs/Folder-Structure.md | Only two samples, regular BM25 storage | Six files in `data/sample/`; synthetic fixtures in `data/test/`; `config/retrieval.test.yaml` selects `storage/test/bm25/`. | Missing fixtures and path override | Show test and default locations separately. |
| Docs/DB-design.md | §1.3 VECTOR(N) | `storage/postgres/schema.sql`: `chunk_embeddings.embedding VECTOR(768)`; cosine HNSW. | Unresolved dimension | Document actual column and extension. |
| Docs/DB-design.md | §1.4–1.8 automated patient/result persistence and gender mapping | `src/knowledge_base/database_loader.py:DatabaseLoader` supplies corpus upserts, generic SQL and reads, not dedicated patient/query/rank persistence. | DDL confused with runtime | Separate schema capability, runtime fields and non-persisted data. |
| Docs/DB-design.md | Graph constraints and links presented as one layer | `storage/knowledge_graph/graph_schema.cypher` defines uniqueness and indexes; `scripts/initialize_test_databases.py` adds existence requirements; `GraphBuilder.upsert_entities` links evidence. | Incomplete enforcement boundaries | Show directed edges, support keys and schema vs initialization. |
| Docs/DB-design.md | Quality alone accounts for missingness | `EvidenceRanking.missing_criteria` and `RelevanceScorer.get_effective_weights` handle multiple absent signals. SQL has no list column. | Persistence mismatch | Describe runtime mask and SQL limitation. |
| Docs/Implementation-plam.md | Phases 4–7 specify tools and deliverable modules | No Part 1 implementation; `data/test/README.md` describes invented fixtures. | Plan vs delivered work unclear | Keep targets, mark pending. |
| Docs/Implementation-plam.md | Phase 8 assumes general ingestion equivalent to test population | `KnowledgeBasePipeline.run` performs writes; `scripts/populate_neo4j_test_graph.py:prepare` additionally applies reviewed exclusions. | Integration evidence overstated | Separate tested staged loading from generic path. |
| Docs/Implementation-plam.md | Phase 9 describes term and unit normalization and storage | `src/patient_context/context_processor.py:PatientContextProcessor.process` calculates absent BMI and merges missing indicators. | Unsupported capabilities | Document exact processing limits. |
| Docs/Implementation-plam.md | Phases 15–16: evaluation and release | `scripts/audit_part2.py:execute` runs synthetic scenarios; fixtures have no gold labels. | Release and clinical accuracy UNVERIFIED | Distinguish functional coverage from evaluation. |
| Docs/Module-Wise-Split.md | Modules 1–3 assume real sources and SciSpaCy extraction | `src/knowledge_base/entity_extractor.py:RuleBasedEntityExtractor` uses a rule vocabulary; optional spaCy model load. | Wrong runtime dependency | Document optional hook and actual ingestion path. |
| Docs/Module-Wise-Split.md | Module 5: generic identifier protection and older Gemini model | `sanitize_patient_context_for_llm` filters explicit fields, not arbitrary prose; `QueryProcessor.retrieval_session` handles temporary queries. | Privacy overstatement | Explain field scope, review and retained checkpoints. |
| Docs/Module-Wise-Split.md | Module 6: general graph search and fusion | `GraphRetriever.build_parameterized_cypher`, `HybridRetriever.retrieve_async`: one hop, ignored parameters, concatenated hits. | Missing constraints and partial failure semantics | Document modes, scores, errors and traceability. |
| Docs/Module-Wise-Split.md | Module 7: similarity, global normalization and source-type quality | `EvidenceDeduplicator._texts_agree`, `RelevanceScorer.score_candidate`, `RankingPipeline.rank` require text guard, explicit quality and missing-aware scores. | Incorrect criteria and ordering | List fallback, tie and weight rules. |
| Docs/Module-Wise-Split.md | Module 8: general JSON and CSV export | `src/output/result_exporter.py:ResultExporter._publish` validates staged files and publishes via hard links. | Safety and omissions absent | Explain no-overwrite and format differences. |
| Docs/Shared-Contracts.md | Document source required; year greater than 1900 | `src/contracts.py:DocumentMetadata` defaults source to Unknown and caps year at 2100. | Validation mismatch | Provide declarations and separate DDL constraints. |
| Docs/Shared-Contracts.md | Patient bundle vs runtime input; temporary queries only | `PatientInputLoader._check_top_level_structure` rejects legacy shape; `Session.checkpoint` retains local data. | Wrong input/lifetime | Show seven-category request and distinct storage models. |
| Docs/Shared-Contracts.md | Quality-only redistribution and old handoff | `EvidenceRanking.serialize_ranking`, `ExportedRankedEvidenceItem`, `ExportBundle` preserve missing flags; `ResultExporter` writes nulls or blanks. | Field and serialization gaps | Document score masks and serialization exclusions. |
| data/test/README.md | Fixture names, counts, examples and limits | `scripts/validate_test_dataset.py:validate` and four fixture files; profiles intentionally synthetic. | No substantive mismatch | Retain fixture guide. |
| requirements.txt; requirements-optional.txt | Runtime and optional dependencies | Imports and package metadata checked against source; optional SciSpaCy environment UNVERIFIED. | Manifests are not usage guides | Keep both unchanged; document purpose in README. |
| results/test/ (24 Markdown artifacts) | Earlier batch and session records | Dated local evidence, including historical failure G6 and later regression in `tests/test_deduplication.py`. | Not current specifications | Preserve records; explain superseded facts below. |

### Coverage and historical evidence

33 existing project documentation and manifest files were inspected: seven maintained Markdown guides (including the fixture README), two dependency manifests and 24 generated Markdown records. No project RST files were found. The new report is additional. Source review used 53 Python files under `src/`, `scripts/` and `tests/`, including local changes, plus SQL, Cypher, YAML, fixture shapes, environment templates and ignore rules. Third-party environments, cached vocabularies, Git internals, service state and credentials are not project documentation. The existing result artifacts are evidence of their own runs, not editable product specifications.

| Historical group | Interpretation |
|---|---|
| Batch 1 and 2 reports | Readiness then population. A pre-population empty-store requirement is inappropriate for the later consistency check. The local population reports contain fingerprints needed by the audit. |
| Batch 3.1–3.5 | Method, generation and hybrid evidence. Prior configurations and responses are not guaranteed current. Some scenarios use saved output or controlled failures. |
| Batch 3.6 | Historical malformed-input failure. Later `EvidenceDeduplicator._coerce_results` and `tests/test_deduplication.py` address that case. The original report remains unchanged. |
| Batch 3.7–3.8 and final audit | Historical ranking and export checks and live synthetic runs. The final validation summary reports 117 passes including separate checks, not an automatic count for every rerun. |
| Session summaries, replay copies and score ledgers | Individual runs and ancillary outputs, not new independent test counts. No direct patient identifiers copied from the manual logs. |

## 4. Documentation changes

| File | Changes |
|---|---|
| [README](../README.md) | Replaced current collection claims with the prepared-input boundary; added prerequisites, offline checks, isolated interactive and live commands, model versions and limitations. |
| [DB design](DB-design.md) | Reconciled all eight definitions, keys, widths, nullability, vector type and indexes; added relational diagram and directed graph reference. Removed claims of automatic patient mapping and writes. |
| [Folder structure](Folder-Structure.md) | Replaced the proposed tree with a working-tree inventory and script side effects; labeled local-only resources and separated generated defaults. |
| [Implementation plan](Implementation-plam.md) | Retained all 16 phase objectives as a status map. Removed speculative files and tooling as operational prerequisites. |
| [Module split](Module-Wise-Split.md) | Replaced the linear future-state workflow with separate ingestion, test provisioning and live request paths; documented actual classes, scoring and limits. |
| [Shared contracts](Shared-Contracts.md) | Replaced incomplete field lists and obsolete handoffs with declarations, serialization behavior, examples from synthetic records and explicit storage distinctions. |
| This audit | Added the code-to-claim comparison, scope, verification results and unresolved gaps. |

## 5. Remaining implementation gaps

- **Part 1: planned, not implemented.** No collection, content extraction, preprocessing or initial chunk generation. This is not a Part 2 defect.
- **Deployment and reproducibility:** four local scripts, the test index pair, prior evidence reports, model cache and service access are not provided by a clean baseline checkout. The generic ingestion path is not the same as the reviewed population scripts. Automated installation and running on other operating systems are UNVERIFIED.
- **Runtime vs database:** prepared corpus writes exist, but there is no dedicated patient, clinical query, retrieval-result or ranking persistence flow. The SQL shape cannot encode all per-criterion missingness or deduplication provenance. Do not write placeholders as observations.
- **Input and query limits:** no general clinical or unit normalization, no comprehensive redaction of arbitrary text, no guarantee that model output preserves all intent. `QueryProcessor` skips processing already-typed contexts. Generated parameters are not applied by `GraphRetriever`; supported edges are single-hop only.
- **Evidence limits:** the lexical and graph vocabulary, zero semantic threshold, near-duplicate checks and term-based patient scoring need evaluation on representative evidence. No dedicated gold-label evaluation or clinical validation. Detailed exports omit some provenance available upstream; hard-link publication is filesystem-dependent.
- **Operational caution:** `scripts/audit_part2.py` checks for the literal `--preflight` flag rather than parsing a full CLI. An unrecognized flag alone does not select a safe dry run. Preflight checks credentials and services, not live Gemini generation; inspect the service statuses. Do not use arbitrary flags to probe it. No implementation change made.

## 6. Final consistency verification

| Check | Evidence and scope |
|---|---|
| File and link checks | Verified the 84 listed source/guide/schema/fixture and local file paths. Relative Markdown targets resolve. Both default non-test BM25 targets are configuration references, explicitly not existing artifacts. |
| Models and interfaces | Checked named class/method references against Python ASTs. Matched 55 public Pydantic or dataclass field blocks to declarations. The three JSON examples passed `model_validate_json` against `StructuredPatientContext`, `GeneratedQueryPayload` and `ExportedRankedEvidenceItem` in the project environment. |
| Database | Compared eight SQL table bodies, six explicit SQL indexes, eight Neo4j unique ID properties, eight graph index declarations and directed edge definitions against the local schema sources. This is not a new connectivity test. |
| Environment and commands | Checked documented variable names against templates and reviewed precedence in the actual loaders. Checked runner paths, main guards, dependencies, menu and preflight behavior. Did not install packages, start sessions or rerun cloud tests. |
| Architecture | Traced manual and audit orchestration through input, generation, retrieval, metadata, repeated deduplication, scoring and export. Reviewed Mermaid relationships as text; rendering in a particular viewer is UNVERIFIED. |
| Change isolation | Six existing Markdown guides updated and this report added. Baseline non-document fingerprints and prior artifacts checked for changes. Private configuration excluded from content inspection; modification timestamp unchanged. No credentials included. No source, test, dependency, configuration or DDL edits; no Git commit or push. |

## 7. Final verdict

**ALIGNED WITH DOCUMENTED GAPS** — the maintained guides describe the current local implementation, not a deployment guarantee. The limitations above remain implementation or environment issues, not features supplied by this documentation update.
