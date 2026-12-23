# CuraMind 7A — minimal corpus correction plan

Scope: approved Option B corpus only. Baseline from Module 7: 30 documents, 1,616 chunks and 1,616 vectors in Supabase test. Recheck before applying. No full reset or schema changes.

## 1. Correct collection and extraction (Modules 1–4)
Record available languages, selected language and XML source path. Prefer English original, else verified licensed official English translation. For CAD_DOC_101 verify the deposited English S1 translation, including recommendation tables and attribution. Extract only that version; retain the Portuguese original and DOI. Hold unsupported languages for review. Preserve raw files and selection history.

## 2. Build and validate a separate candidate (Modules 5–6)
Exclude contents lists, standalone disclosures, editorial pointers and supplementary links before chunking. Enforce eligibility at ingestion, not just in warnings. Recheck the 17 advisory exclusions by source and content, never by old ID alone. Preserve short clinical recommendations. Detect full-content duplicates; review near matches and preserve distinct source citations. Keep repeated headers for distinct rows: CAD_DOC_107 Table 1 must cover rows 1–40 once. Keep segment metadata outside embedding text. Audit all languages, provenance, IDs and token counts (350 including special tokens). Retain unresolved complex tables for review. Freeze the eligible corpus for all downstream stores.

## 3. Dry-run and approve the database difference
Confirm the test project and schema. Back up scoped documents, chunks, vectors and manifests; verify restoration. Compare the prior snapshot, live rows and candidate by document, chunk ID, exact text hash and provenance. Record old-to-new mappings for shifted IDs. Stop on drift, unrelated keys or dependent historical references. Report unchanged, added, changed and obsolete IDs. Require approval of the exact removal list before writes.

## 4. Synchronize and verify (Module 7)
Stage changed/new vectors using the existing normalized 768-dimensional model. Reuse verified identical text/model vectors. Recheck snapshot in one transaction, upsert documents, chunks and matching vectors; remove only approved obsolete embeddings before their obsolete chunks. Never repurpose referenced IDs. Roll back on mismatch. Verify exact candidate membership, text hashes, one valid vector per chunk, no orphans or excluded material, English retrieval and table rows. Repeat dry-run must show zero writes. Publish manifests only after success. Stop before Module 8.
