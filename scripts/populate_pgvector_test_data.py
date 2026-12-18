"""Populate only the 25 reviewed Batch 2.1 evidence vectors. Never update an existing vector."""
import hashlib
import json
import logging
import math
import os
import sys
import warnings
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    warnings.simplefilter('ignore')

from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import EvidenceChunk
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager, format_vector_literal
from src.knowledge_base.embedding_generator import EmbeddingGenerator

MODEL = 'pritamdeka/S-PubMedBert-MS-MARCO'
REVISION = '96786c7024f95c5aac7f2b9a18086c7b97b23036'
WEIGHTS = '65911292f1477515dd3ac71ddf8ac54f12495b8a3eab81b1ebe3b0c86cde70eb'
REPORTS = ROOT / 'results/test/reports'
REPORT = REPORTS / 'batch_2_2_pgvector_population_report.md'
require = corpus.require


def prepare_cache():
    # Only the pinned public release is allowed. Keep the local cache outside Git.
    os.environ.update(
        HF_HOME=str(ROOT / 'models/huggingface'),
        HF_HUB_DISABLE_IMPLICIT_TOKEN='1', HF_HUB_DISABLE_TELEMETRY='1',
        HF_HUB_DISABLE_PROGRESS_BARS='1', HF_HUB_DISABLE_XET='1',
        HF_HUB_DOWNLOAD_TIMEOUT='120', HF_HUB_DISABLE_SYMLINKS_WARNING='1',
    )
    from huggingface_hub import snapshot_download, try_to_load_from_cache

    weight = try_to_load_from_cache(MODEL, 'pytorch_model.bin')
    if not isinstance(weight, str):
        snapshot_download(MODEL, token=False, allow_patterns=['*.json', '*.txt', 'pytorch_model.bin'])
        weight = try_to_load_from_cache(MODEL, 'pytorch_model.bin')
    require(isinstance(weight, str) and Path(weight).parent.name == REVISION, 'Review model release before use')
    with Path(weight).open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == WEIGHTS, 'Weight digest mismatch')
    require(not Path(MODEL).exists(), 'Unexpected local model override')
    from huggingface_hub import constants
    os.environ['HF_HUB_OFFLINE'] = '1'
    constants.HF_HUB_OFFLINE = True


def validate_vector(vector, dimension):
    require(len(vector) == dimension, 'Wrong dimension')
    require(all(math.isfinite(x) for x in vector), 'Non-finite vector')
    norm = math.sqrt(math.fsum(x*x for x in vector))
    require(abs(norm - 1) < 1e-5, 'Vector not normalized')
    return norm


def snapshot(conn, cur, config, source, dimension, lock=False):
    if not lock:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    corpus.verify_target(conn, cur, config)
    cur.execute('SET LOCAL search_path = public, extensions')
    if lock:
        cur.execute('LOCK TABLE public.documents, public.evidence_chunks IN SHARE MODE')
        cur.execute('LOCK TABLE public.chunk_embeddings IN SHARE ROW EXCLUSIVE MODE')
    cur.execute("""SELECT e.extversion, a.atttypmod, a.attnotnull
                   FROM pg_extension e JOIN pg_type t ON t.typnamespace=e.extnamespace
                   JOIN pg_attribute a ON a.atttypid=t.oid
                   WHERE e.extname='vector' AND t.typname='vector'
                     AND a.attrelid='public.chunk_embeddings'::regclass
                     AND a.attname='embedding' AND NOT a.attisdropped""")
    extension = cur.fetchone()
    require(extension and extension[1:] == (dimension, True), 'Extension or vector column mismatch')
    cur.execute("""SELECT c.contype, a.attname, c.confrelid='public.evidence_chunks'::regclass,
                          ref.attname FROM pg_constraint c
                   JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
                   LEFT JOIN pg_attribute ref ON ref.attrelid=c.confrelid AND ref.attnum=c.confkey[1]
                   WHERE c.conrelid='public.chunk_embeddings'::regclass AND c.convalidated
                   AND cardinality(c.conkey)=1""")
    keys = cur.fetchall()
    require(('f', 'chunk_id', True, 'chunk_id') in keys and
            any(k[:2] == ('u', 'chunk_id') for k in keys), 'Missing vector key constraints')
    cur.execute("""SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal
                   AND tgrelid='public.chunk_embeddings'::regclass""")
    require(cur.fetchone() == (0,), 'Unexpected trigger on vector table')
    loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
    ids = list(source)
    rows = loader.get_chunks_by_ids(ids)
    require(len(rows) == len(ids) and {row['chunk_id'] for row in rows} == set(ids),
            'Missing or duplicate database chunks')
    chunks = {}
    for row in rows:
        key = row['chunk_id']
        require((key, row['document_id'], row['content']) == source[key], 'Evidence source mismatch')
        chunks[key] = EvidenceChunk.model_validate(dict(row))
    return loader, [chunks[key] for key in ids], extension[0]


def stored(cur, ids, dimension):
    cur.execute("""SELECT e.chunk_id, vector_dims(e.embedding), e.embedding::text, c.chunk_id
                   FROM public.chunk_embeddings e LEFT JOIN public.evidence_chunks c USING (chunk_id)
                   WHERE e.chunk_id=ANY(%s)""", (ids,))
    vectors = {}
    for key, width, raw, linked_key in cur.fetchall():
        require(key not in vectors and width == dimension and key == linked_key, 'Invalid stored reference')
        vector = json.loads(raw)
        validate_vector(vector, dimension)
        vectors[key] = vector
    return vectors


def fingerprints(vectors):
    return {key: hashlib.sha256(json.dumps(value).encode()).hexdigest() for key, value in vectors.items()}


def check_vectors(cur, ids, expected, dimension):
    actual = stored(cur, ids, dimension)
    require(actual.keys() == expected.keys() == set(ids), 'Incomplete vector coverage')
    for key in ids:
        require(max(abs(a-b) for a, b in zip(actual[key], expected[key], strict=True)) < 1e-7,
                'Stored vector differs from generated input')
    return actual


def run(report):
    env = test_environment()
    config = schema.pg_target(env)
    report['project'] = check_project(env)
    require(config.database == env['POSTGRES_DB'] == 'postgres', 'Unexpected database setting')
    generator = EmbeddingGenerator()
    cfg = generator.config
    require(cfg.model_name == MODEL and cfg.dimension == 768 and cfg.normalize_embeddings
            and cfg.distance_metric == 'cosine', 'Unexpected model configuration')
    dimension = cfg.dimension
    report.update(model=cfg.model_name, revision=REVISION, batch_size=cfg.batch_size,
                  normalization=cfg.normalize_embeddings, configured_device=cfg.device)
    _, source = corpus.load_corpus(report)
    previous = (REPORTS / 'batch_2_1_supabase_population_report.md').read_text(encoding='utf-8')
    require('**PASS' in previous and all(digest in previous for digest in report['source_sha256'].values()),
            'Batch 2.1 report does not match input files')
    evidence = source['evidence_chunks']
    ids = list(evidence)
    report['stage'] = 'read-only database preflight'
    with closing(PostgresConnectionManager(config)) as pool:
        with pool.get_connection() as conn, conn.cursor() as cur:
            _, chunks, version = snapshot(conn, cur, config, evidence, dimension)
            before = corpus.counts(cur)
            existing = stored(cur, ids, dimension)
        missing = [chunk for chunk in chunks if chunk.chunk_id not in existing]
        report.update(tls=True, database='postgres', pgvector=version, selected=len(ids),
                      existing=len(existing), missing=len(missing), before=before)
        if existing:
            # Only trust previously verified values for the same corpus and model.
            require(REPORT.is_file(), 'Cannot establish provenance of existing vectors')
            prior = REPORT.read_text(encoding='utf-8')
            require(REVISION in prior and report['source_sha256']['synthetic_chunks.jsonl'] in prior,
                    'Stored model or source identity unverified')
            conflicts = [key for key, digest in fingerprints(existing).items()
                         if f'{key} {digest}' not in prior]
            report['conflicts'] = conflicts
            require(not conflicts, 'Unknown or conflicting vector fingerprints; no overwrite')
        report['skipped'] = len(existing)
        generated = []
        if missing:
            report['stage'] = 'verify model cache'
            prepare_cache()
            report['stage'] = 'load model and encode'
            generated = generator.generate_chunk_embeddings(missing)
            require([r.chunk_id for r in generated] == [c.chunk_id for c in missing], 'Generation ID mismatch')
            for record in generated:
                validate_vector(record.embedding, dimension)
            report.update(device=str(generator._model.device), actual_dimension=len(generated[0].embedding))
        report['generated'] = len(generated)
        expected = {**existing, **{item.chunk_id: item.embedding for item in generated}}
        if generated:
            report['stage'] = 'recheck target and insert'
            require(check_project(env) == report['project'], 'Target changed')
            with pool.get_connection() as conn, conn.cursor() as cur:
                loader, _, _ = snapshot(conn, cur, config, evidence, dimension, lock=True)
                require(stored(cur, ids, dimension) == existing, 'Concurrent vector change; retry')
                require(corpus.counts(cur) == before, 'Concurrent table change; retry')
                inserted = loader.insert_chunk_embeddings(generated)
                require(inserted == len(generated), 'Loader count mismatch')
                check_vectors(cur, ids, expected, dimension)
                report['stage'] = 'commit'
            report['inserted'] = inserted
        report['stage'] = 'post-commit verification'
        with pool.get_connection() as conn, conn.cursor() as cur:
            snapshot(conn, cur, config, evidence, dimension)
            actual = check_vectors(cur, ids, expected, dimension)
            after = corpus.counts(cur)
            planned = dict(before)
            planned['chunk_embeddings'] += len(generated)
            require(after == planned, 'Unexpected change to table counts')
            norms = [validate_vector(v, dimension) for v in actual.values()]
            probe = generated[0].chunk_id if generated else ids[0]
            cur.execute("""SELECT chunk_id, embedding <=> %s::vector
                           FROM public.chunk_embeddings WHERE chunk_id=ANY(%s)""",
                        (format_vector_literal(expected[probe], dimension), ids))
            distances = dict(cur.fetchall())
            require(distances.keys() == set(ids) and abs(distances[probe]) < 1e-5,
                    'Cosine self-distance or reference check failed')
            require(all(math.isfinite(d) and 0 <= d <= 2 for d in distances.values()), 'Invalid cosine distance')
            report.update(verified=len(actual), after=after, norm_min=min(norms), norm_max=max(norms),
                          cosine_probe=probe, self_distance=distances[probe], cosine_count=len(distances),
                          similarity_min=1-max(distances.values()), similarity_max=1-min(distances.values()),
                          fingerprints=fingerprints(actual), stage='complete')


if __name__ == '__main__':
    summary = {'stage': 'target and source validation', 'inserted': 0, 'generated': 0}
    try:
        run(summary)
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, corpus.Stop) else type(exc).__name__
        if summary['stage'] == 'commit':
            summary['inserted'] = 'unknown'
        print(json.dumps(summary))
        raise SystemExit(1) from None
    print(json.dumps(summary))
