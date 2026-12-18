"""Batch 2.3: build and verify only the isolated BM25 test artifacts."""
import hashlib
import json
import logging
import math
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import EvidenceChunk, RetrievalError
from src.knowledge_base.bm25_builder import BM25Config, BM25IndexBuilder
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
from src.retrieval.bm25_retriever import BM25Retriever

TEST_DIR = ROOT / 'storage/test/bm25'
REPORTS = ROOT / 'results/test/reports'
FILES = ('bm25_index.pkl', 'chunk_mapping.json')
require = corpus.require


def test_builder():
    defaults = BM25Config.from_settings()
    config = replace(defaults, index_path=TEST_DIR / FILES[0], mapping_path=TEST_DIR / FILES[1])
    require(TEST_DIR.resolve() == TEST_DIR, 'Unexpected test storage redirect')
    require(all(path.resolve().parent != TEST_DIR for path in (defaults.index_path, defaults.mapping_path)),
            'Test directory overlaps configured application paths')
    return BM25IndexBuilder(config=config)


def load_test_retriever():
    """Batch 3 override: inject both verified local artifacts rather than using default paths."""
    builder = test_builder()
    bundle = builder.load_index()
    retriever = BM25Retriever(index_builder=builder, bundle=bundle)
    retriever.index_path = builder.config.index_path
    retriever.mapping_path = builder.config.mapping_path
    return retriever


def read_source(summary):
    env = test_environment()
    require((ROOT / env['TEST_STORAGE_DIR']).resolve() == TEST_DIR.parent, 'Unexpected test storage')
    config = schema.pg_target(env)
    summary['project'] = check_project(env)
    _, expected = corpus.load_corpus(summary)
    digest = summary['source_sha256']['synthetic_chunks.jsonl']
    for name in ('batch_2_1_supabase_population_report.md', 'batch_2_2_pgvector_population_report.md'):
        report = (REPORTS / name).read_text(encoding='utf-8')
        require('**PASS' in report and digest in report, 'Prerequisite report or dataset mismatch')
    source = expected['evidence_chunks']
    ids = sorted(source)
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            corpus.verify_target(conn, cur, config)
            cur.execute("SHOW transaction_read_only")
            require(cur.fetchone() == ('on',), 'Read-only mode required')
            loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
            rows = loader.get_chunks_by_ids(ids)
            require(len(rows) == len(ids) and {row['chunk_id'] for row in rows} == set(ids),
                    'Missing, unexpected or repeated Supabase chunk IDs')
            cur.execute('SELECT count(DISTINCT chunk_id) FROM public.chunk_embeddings WHERE chunk_id=ANY(%s)',
                        (ids,))
            summary['linked_embeddings'] = cur.fetchone()[0]
            require(summary['linked_embeddings'] == len(ids), 'Batch 2.2 coverage is incomplete')
    chunks = []
    for row in sorted(rows, key=lambda item: item['chunk_id']):
        key = row['chunk_id']
        require((key, row['document_id'], row['content']) == source[key], 'Source mismatch')
        chunk = EvidenceChunk.model_validate(dict(row))
        require(chunk.content == row['content'], 'Validation changed the original text')
        chunks.append(chunk)
    summary.update(tls=True, database='postgres', read_only=True, selected=len(chunks))
    return chunks


def verify_bundle(builder, bundle, chunks):
    ids = [chunk.chunk_id for chunk in chunks]
    require(bundle.mapping.index_to_chunk_id == ids and len(set(ids)) == len(ids),
            'Invalid mapping or order')
    require(bundle.index.corpus_size == len(bundle.tokenized_corpus) == len(ids), 'Corpus size mismatch')
    for chunk, tokens in zip(chunks, bundle.tokenized_corpus, strict=True):
        require(tokens and builder.tokenizer.tokenize(chunk.content) == tokens, 'Tokenized corpus mismatch')
    require(bundle.index.k1 == builder.config.k1 and bundle.index.b == builder.config.b,
            'BM25 parameter mismatch')


def file_hashes(folder):
    require(folder.is_dir() and folder.resolve() == folder and not folder.is_symlink(),
            'Unsafe artifact directory')
    require({item.name for item in folder.iterdir()} == set(FILES), 'Unexpected or incomplete artifact set')
    digests = {}
    for name in FILES:
        artifact = folder / name
        require(artifact.is_file() and not artifact.is_symlink(), 'Unexpected artifact type')
        digests[name] = hashlib.sha256(artifact.read_bytes()).hexdigest()
    return digests


def publish(builder, chunks, summary):
    # Stage outside the final directory but on the same volume. Only load pickles
    # matching bytes generated locally in this run; do not overwrite unknown files.
    with TemporaryDirectory(prefix='.bm25-stage-', dir=TEST_DIR.parent) as workspace:
        stage = Path(workspace) / 'candidate'
        initial = builder.build_index(chunks)
        verify_bundle(builder, initial, chunks)
        builder.save_index(initial, stage / FILES[0], stage / FILES[1])
        hashes = file_hashes(stage)
        candidate = builder.load_index(stage / FILES[0], stage / FILES[1])
        verify_bundle(builder, candidate, chunks)
        second = builder.build_index(chunks)
        comparison = Path(workspace) / 'comparison'
        builder.save_index(second, comparison / FILES[0], comparison / FILES[1])
        require(file_hashes(comparison) == hashes, 'Serialized rebuild differs')
        direct_checks(builder, candidate)
        if TEST_DIR.exists():
            require(file_hashes(TEST_DIR) == hashes, 'Existing artifacts differ; left unchanged')
            summary['publication'] = 'reused identical pair'
        else:
            stage.rename(TEST_DIR)
            summary['publication'] = 'published verified pair'
        require(file_hashes(TEST_DIR) == hashes, 'Unexpected artifact change')
        summary.update(sha256=hashes, reproducible=True)
    saved = builder.load_index()
    verify_bundle(builder, saved, chunks)
    summary.update(indexed=saved.index.corpus_size, mapped=len(saved.mapping.index_to_chunk_id),
                   token_count=sum(map(len, saved.tokenized_corpus)), reloaded=True)
    return saved


def direct_checks(builder, bundle):
    # Use the original token validation and rank_bm25 scoring/top-N API, not retrieve().
    adapter = BM25Retriever(index_builder=builder, bundle=bundle)
    ids = bundle.mapping.index_to_chunk_id
    positions = list(range(len(ids)))
    results = []
    for query in ('chest pain', 'aspirin clopidogrel', 'coronary angiography', 'smoking'):
        tokens = adapter._prepare_tokens([query])
        scores = bundle.index.get_scores(tokens)
        require(len(scores) == len(ids) and all(math.isfinite(x) for x in scores), 'Invalid scores')
        hits = []
        for k in (1, 3):
            top = bundle.index.get_top_n(tokens, positions, n=k)
            require(len(top) == len(set(top)) == k, 'Invalid top-K count')
            require([scores[pos] for pos in top] == sorted(scores, reverse=True)[:k], 'Top-K score mismatch')
        for pos in top:
            if scores[pos] > 0:
                require(set(tokens).intersection(bundle.tokenized_corpus[pos]), 'Keyword position mismatch')
                hits.append({'position': pos, 'chunk_id': ids[pos], 'score': float(scores[pos])})
        require(hits, 'No positive verification hit')
        results.append({'query': query, 'hits': hits})
    for invalid in ([], ['  '], ['!!!'], None):
        try:
            adapter._prepare_tokens(invalid)
        except RetrievalError:
            continue
        raise corpus.Stop('Invalid query accepted')
    unknown = adapter._prepare_tokens(['zznotincorpuszz'])
    require(all(score == 0 for score in bundle.index.get_scores(unknown)), 'Unexpected unknown-term match')
    return results


def build(summary):
    chunks = read_source(summary)
    summary['stage'] = 'build and publish'
    builder = test_builder()
    summary['parameters'] = {key: getattr(builder.config, key) for key in
                             ('k1', 'b', 'lowercase', 'remove_punctuation', 'min_token_length')}
    bundle = publish(builder, chunks, summary)
    summary['stage'] = 'verify reloaded artifact and test override'
    summary['searches'] = direct_checks(builder, bundle)
    override = load_test_retriever()
    verify_bundle(builder, override._load_bundle(), chunks)
    summary.update(override=True, invalid_rejected=4, unknown_term_matches=0, top_k=[1, 3], stage='complete')


if __name__ == '__main__':
    result = {'stage': 'verify source'}
    try:
        build(result)
    except Exception as exc:
        result['error'] = str(exc) if isinstance(exc, corpus.Stop) else type(exc).__name__
        print(json.dumps(result))
        raise SystemExit(1) from None
    print(json.dumps(result))
