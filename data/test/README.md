# Synthetic coronary artery disease fixtures · Batch 1.3

**Software tests only. Not suitable for medical decision-making, clinical evaluation,
or estimating treatment effects.** All people, titles, records and events are invented.
The terms and relationships are examples of language for testing, not clinical claims.
No publication is cited. URLs use the reserved `example.invalid` domain and DOIs are null.

## Files and joins

| File | Records | Format and purpose |
| --- | ---: | --- |
| `synthetic_documents.json` | 10 | Array of `DocumentMetadata` objects, years 2017–2026. |
| `synthetic_chunks.jsonl` | 25 | One `EvidenceChunk` per physical line with copied parent metadata. |
| `synthetic_patients.json` | 4 | Array of `StructuredPatientContext` objects. Pass one object at a time to `PatientInputLoader`. |
| `synthetic_queries.json` | 8 | Array of raw `ClinicalQuery` inputs. Join on `patient_id`. |

The files are UTF-8. Document IDs run from `CAD_DOC_001` through `CAD_DOC_010`.
Append `_CHUNK_001`, `_CHUNK_002`, etc. to the parent ID, restarting at one for each document.
A synthetic warning begins each title and chunk. The escaped newline after the content
warning keeps its word “NOT” separate from the candidate relationship sentence.
Do not mix these IDs with the sample or production corpus; identifiers may overlap.

Patient IDs are fictional UUIDv4 values. Query IDs 1–8 are positive integer fixture keys,
not runtime query strings or allocated database IDs. Do not assume they match future
`BIGSERIAL` values. No generated queries, results, rank labels or embeddings are included.

## Corpus balance

| Document type | Document suffixes | Documents | Chunks |
| --- | --- | ---: | ---: |
| Clinical Guideline | 001, 006 | 2 | 5 |
| Original Research | 002, 007 | 2 | 5 |
| Systematic Review | 003, 008 | 2 | 5 |
| RCT | 004, 009 | 2 | 5 |
| Clinical Trial | 005, 010 | 2 | 5 |

## Input scenarios

| Query | Synthetic profile | Scenario |
| ---: | --- | --- |
| 1 | Lumen One | Literal CAD, exertion, chest pain and angina keywords. |
| 2 | Orbit Two | Paraphrase: pressure on a slope that eases when walking stops. |
| 3 | Quill Three | Disease and symptom relationship: chronic coronary syndrome and angina. |
| 4 | Quill Three | Medication versus treatment; concurrent aspirin and clopidogrel exposure. |
| 5 | Orbit Two | Smoking and family history as distinct risk factors. |
| 6 | Lumen One | ECG and coronary angiography across diagnostic passages. |
| 7 | Orbit Two | Combined keyword, semantic and patient context signals, including diabetes and hypertension. |
| 8 | Prism Four | Sparse history with only a symptom narrative. |

Lumen has all seven categories populated, explicit true and false values and mixed text
and attributes. Orbit has no medication or diagnostic entries. Both supply height and
weight for later BMI processing. Quill has null age, omitted gender and weight, and
attributes-only symptoms. Prism omits clinical demographics and has five empty clinical
categories. Every profile has a fictional name and `additional_attributes.synthetic`.
No BMI is supplied. An empty object, missing key or null is unknown, never a negative finding.

## Passage design and limits

Using `document:chunk` shorthand, `001:001` and `007:001` differ in the landing description;
`003:001` and `009:001` differ in the final wording about unreported smoking history.
These are deliberate near-duplicate candidates. In contrast, `001:001` and `001:002`
cover exertional symptoms and ECG respectively; the same parent does not imply duplication.

The following passages explicitly state candidate links, not expected extraction results:
`001:001` disease–symptom, `004:001` disease–medication, `005:001` disease–treatment,
`003:001` disease–risk factor, `006:001` disease–test, `005:003` treatment–outcome,
and `004:003` concurrent medications. Concurrent exposure is not proof of a pharmacological
interaction. Use the source chunk as provenance; never infer a relationship solely from
co-occurrence. These passages span all seven medical entity types.

The small, balanced corpus and repeated warning text can influence similarity. Document
categories do not establish evidence quality. There are no gold relevance judgments or
clinical performance benchmarks. Validate locally from the repository root with
`python scripts/validate_test_dataset.py`. Validation reads fixtures only and does not
contact any service or run retrieval, deduplication or ranking.
