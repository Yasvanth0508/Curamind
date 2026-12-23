# CuraMind implementation plan and current progress

This is a status map of the original 16 phases, not an instruction to execute every step. **Implemented** means the indicated path exists and is exercised where stated. **Partial** identifies a specific missing or unverified boundary. **Pending** is future work. Evidence is local to the audited working tree; see [repository map](Folder-Structure.md) for files not in the baseline commit.

## Foundation

| Phase | Status | Evidence and limits |
|---|---|---|
| 1. Environment | Implemented for the recorded test setup | Configuration, environment templates, runtime manifests and unit tests exist. Fresh install and portability are UNVERIFIED. |
| 2. GitHub | Partial | Local Git baseline and functional-testing branch exist. Some runners are untracked; remote parity and a final release are UNVERIFIED. |
| 3. Shared contracts | Implemented for current interfaces | [Models and validation](Shared-Contracts.md), SQL and graph DDL exist. Interface definitions are not storage writes. |

## Part 1 — planned, not implemented

These are goals only. No collection, parser, cleaning, sectioning or initial evidence chunk generator is delivered here. No planned token limit, overlap, extraction library or content licence is an active implementation setting.

| Phase | Intended deliverable | Status |
|---|---|---|
| 4. Collection | Obtain permitted CAD guidelines, original studies, reviews, RCTs and trial records with traceable origins. Candidate sources include ESC, PMC, Cochrane, PubMed and ClinicalTrials.gov. | Pending; access rights and coverage UNVERIFIED |
| 5. Extraction and cleaning | Extract readable text, preserve clinically meaningful context and map to the source. | Pending |
| 6. Structure | Identify sections and evidence boundaries. | Pending |
| 7. Metadata and chunking | Deliver validated `DocumentMetadata` and `EvidenceChunk` records joined by stable IDs in `PreprocessedCorpusBatch`. | Pending; only the receiving contracts and fixtures exist |

A future handoff should verify uniqueness, document links, source metadata and text integrity before any writes. The synthetic corpus exercises Part 2 without depending on this future work.

## Part 2 — delivered scope and remaining work

| Phase | Status | Implemented | Remaining / UNVERIFIED |
|---|---|---|---|
| 8. Knowledge base | Partial | Separate test scripts populate prepared metadata, chunks, vectors, BM25 and evidence-linked graph. `KnowledgeBasePipeline.run` also provides a generic ingestion interface. | Unattended ingestion of real documents, equivalence to the reviewed test graph and atomic multi-store updates are not established. |
| 9. Patient context | Partial | Seven-category validation, raw-input preservation, conditional BMI calculation, empty-category and missing-demographic tracking. | General medical terminology/unit normalization, arbitrary-field privacy protection and patient persistence. |
| 10. Clinical queries | Implemented for synthetic use | `QueryProcessor` and the configured Gemini generator produce validated lexical, semantic and graph representations. | Intent preservation for every prompt, comprehensive grounding and clinical safety are UNVERIFIED. |
| 11. Retrieval | Implemented for test stores | Independent and parallel hybrid searches with per-method results and failure handling. | No general graph parameter filtering, synonym resolution or calibrated semantic cutoff. |
| 12. Deduplication | Implemented with conservative scope | ID fusion, text plus cosine checks and suppression references. | Broader paraphrase recall and clinical equivalence are UNVERIFIED. |
| 13. Ranking | Implemented in memory | Five configured criteria, availability-aware weighting, deterministic ordering and source details. | Persistent ranking history, full SQL missingness representation and clinical calibration. |
| 14. Export | Implemented for JSON and CSV | Validated bundles, staged writes, collision protection and format checks. | Not a complete archive of effective weights or duplicate groups. Hard-link support required. |
| 15. Evaluation | Partial | Functional checks, synthetic scenarios and timing observations. | Dedicated evaluation suite with adjudicated labels, representative benchmarks and clinical validation pending. |
| 16. Integration and release | Partial | Interactive and automated test orchestration; prior live synthetic runs reached both exports. | Production packaging, deployment, real-data verification and release approval UNVERIFIED. |

## Interpreting prior tests

The local Part 2 audit records three complete live synthetic scenarios. Its 117 passes include 52 separate ranking checks, not just one invocation of the audit CLI. Four checks constructing temporary indexes or corpus vectors were skipped. The Batch 3.6 failure is historical: the malformed-input regression now exists and was covered by the later audit. These results are not a new run, evidence of real-world accuracy or a substitute for Part 1. See [execution instructions](../README.md) and [module behavior](Module-Wise-Split.md).


## Module 13 — synthetic integration validation

Six live synthetic Gemini scenarios completed through JSON and CSV. BM25 and semantic contributed 60 results each; 18 exact merges left 102 scenario-level results. Requested Neo4j relationships returned zero hits. Separate entity-only probes returned 10 per scenario, not used for ranking. Do not infer clinical links. Review sparse edges and Gemini type mismatches (hypertension and type 2 diabetes classified as Disease rather than RiskFactor). No clinical accuracy claim.
