"""Menu-driven, read-only manual checks. No stages run until explicitly selected."""
import argparse
import platform
import csv
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = ROOT / 'data/test'
BASE = ROOT / 'results/test/manual_runs'
CONFIG = ROOT / 'config/retrieval.test.yaml'
MODELS = ROOT / 'models/huggingface'
METHODS = ('BM25', 'SEMANTIC', 'GRAPH')
STAGES = ['Environment: verify test services and local artifacts (read only)',
          'Choose and validate a fictional profile', 'Enter your own clinical query',
          'Generate three queries with Gemini (external API)', 'Run ONE retriever',
          'Hybrid: run all three retrievers', 'Inspect duplicate groups',
          'Score and rank the reviewed evidence', 'Export and read back JSON and CSV',
          'Review session summary']


class Stop(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Stop(reason)


def read(path):
    return path.read_text(encoding='utf-8-sig')


def pretty(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False)


def confirm(question):
    return input(question + ' [y/N] ').strip().lower() == 'y'


def safe(value):
    # Block common direct identifiers before display, persistence or API use.
    from src.query_processing.patient_aware_query_generator import DIRECT_IDENTIFIER_KEYS
    if isinstance(value, dict):
        for key, item in value.items():
            require(key.lower().replace(' ', '_') not in DIRECT_IDENTIFIER_KEYS,
                    'Remove identifying fields. Use fictional clinical attributes only.')
            safe(item)
    elif isinstance(value, list):
        for item in value:
            safe(item)
    elif isinstance(value, str):
        require(not re.search(r'@|https?://|\b[0-9a-f]{8}-[0-9a-f-]{27,}|\d{8,}|(?:patient[ _]?id|name|password|api[ _]?key|mrn)\s*[:=]|[\x00-\x08\x0b-\x1f]',value,re.I),
                'Remove identifiers, URLs, credentials or control characters before continuing.')


def now():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


class Session:
    def __init__(self, folder):
        self.folder = folder
        self.log = folder/'execution.log'
        self.report = folder/'manual_test_summary.md'
        self.state = folder/'checkpoint.json'
        self.saved = json.loads(read(self.state)) if self.state.exists() else {}
        self.summary = self.saved.get('summary', {})
        self.services = {}
        self.context = self.generated = self.hybrid = self.dedup = self.ranked = None
        self.attempt = None
        self.ready = False
        self.resources = []

    def note(self, message):
        print(message)
        with self.log.open('a',encoding='utf8') as stream:
            stream.write(now() + ' ' + message + '\n')

    def artifact(self, name, data):
        path = self.attempt/name
        path.write_text(pretty(data)+'\n',encoding='utf8')
        self.note('Saved: '+str(path))

    def checkpoint(self):
        self.saved['summary'] = self.summary
        tmp = self.folder/'checkpoint.tmp'
        tmp.write_text(pretty(self.saved),encoding='utf8')
        tmp.replace(self.state)
        parts = ['# CuraMind manual test — synthetic only, not clinical evidence',
                 'Missing information is unknown. Scores do not indicate treatment suitability.',
                 'Session: '+str(self.folder)]
        for i, title in enumerate(STAGES[:9],1):
            parts.extend(['## '+str(i)+' — '+title, self.summary.get(str(i),'Skipped or not yet run for current inputs.')])
        parts.extend(['## Execution log and prior attempts',read(self.log) if self.log.exists() else 'Not started'])
        self.report.write_text('\n\n'.join(parts)+'\n',encoding='utf8')

    def clear_after(self, stage):
        for i in range(stage+1,10):
            self.summary.pop(str(i),None)
        for n,key in ((3,'query'),(4,'generated'),(6,'hybrid')):
            if n>stage:
                self.saved.pop(key,None)
        if stage<4:
            self.generated = None
        if stage<6:
            self.hybrid = None
        if stage<7:
            self.dedup = None
        if stage<8:
            self.ranked = None

    def close(self):
        for manager in self.resources:
            try:
                manager.close()
            except Exception:
                self.note('Warning: connection cleanup failed; restart before retry.')
        self.resources.clear()

    def probe(self,label,fn,help_text):
        try:
            result = fn()
            self.services[label] = result
            msg = 'READY'
        except Exception as exc:
            msg = 'UNAVAILABLE ('+type(exc).__name__+'): '+help_text
        self.note(label+': '+msg)
        self.summary['1'] += '\n- '+label+': '+msg

    def environment(self):
        self.close()
        self.services.clear()
        self.ready = False
        self.summary['1'] = 'Python '+platform.python_version()
        require(Path(sys.prefix).resolve()==(ROOT/'.venv').resolve(),'Start with the repository .venv Python interpreter.')
        self.note('Project venv: Python '+platform.python_version())
        from packaging.requirements import Requirement
        missing = []
        for line in read(ROOT/'requirements.txt').splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            req = Requirement(line)
            try:
                if importlib.metadata.version(req.name) not in req.specifier:
                    missing.append(req.name)
            except importlib.metadata.PackageNotFoundError:
                missing.append(req.name)
        require(not missing,'Install project requirements in .venv; missing or outdated: '+', '.join(missing))
        self.note('Required packages: installed versions satisfy requirements')
        from scripts.verify_test_infrastructure import test_environment
        from src.contracts import EvidenceChunk, load_yaml_config, HybridRetrievalOutput, QueryProcessingResult
        from src.knowledge_base.embedding_generator import EmbeddingGenerator
        from src.ranking.ranking_pipeline import RankingPipeline
        from src.output.result_exporter import ResultExporter
        self.settings = load_yaml_config(ROOT/'config/settings.yaml')
        self.env = test_environment()
        self.note('Test configuration: ignored by Git, test mode confirmed')
        chunks = [EvidenceChunk.model_validate_json(line) for line in read(DATA/'synthetic_chunks.jsonl').splitlines()]
        self.meta = {c.chunk_id:c.model_dump() for c in chunks}
        require(len(self.meta)==len(chunks)==25 and all(c.content.startswith('[SYNTHETIC TEST DATA') for c in chunks),
                'Check the 25 synthetic corpus records before using this runner.')
        self.pipeline = RankingPipeline()
        self.exporter = ResultExporter()
        self.encoder = EmbeddingGenerator()
        self.probe('Supabase',self.postgres,'Check test pin, TLS, Supabase CLI sign-in, database and synthetic corpus.')
        self.probe('GRAPH',self.graph,'Check the pinned Aura test instance, authentication, database and synthetic evidence links.')
        self.probe('BM25',self.bm25,'Check isolated index, mapping and test retrieval configuration. No rebuild performed.')
        self.probe('SEMANTIC',self.semantic,'Check Supabase and the pinned local model cache. No download performed.')
        self.probe('Gemini',self.gemini,'Configure the test API key and matching model locally. No generation during preflight.')
        self.note('Gemini check is configuration only. Semantic check verifies cached weights, not inference.')
        if 'profile' in self.saved:
            self.context = self.process(self.saved['profile'])
        if 'query' in self.saved:
            safe(self.saved['query'])
        if 'generated' in self.saved:
            self.generated = QueryProcessingResult.model_validate(self.saved['generated'])
            require(self.generated.original_query==self.saved['query'] and self.generated.patient_id is None,'Invalid checkpoint. Start a new session.')
        if 'hybrid' in self.saved:
            self.hybrid = HybridRetrievalOutput.model_validate(self.saved['hybrid'])
            self.verify_hits(self.hybrid.results)
        self.dedup = self.ranked = None
        self.ready = True
        if self.generated:
            self.note('Restored generated queries. Review stage 10. After resume, rerun stage 7 before ranking.')

    def postgres(self):
        from scripts.verify_test_infrastructure import check_project
        from scripts.initialize_test_databases import pg_target
        from scripts.populate_supabase_test_data import verify_target
        from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
        config = pg_target(self.env)
        check_project(self.env)
        class ReadOnly(PostgresConnectionManager):
            @contextmanager
            def get_connection(inner):
                with super().get_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute('SET TRANSACTION READ ONLY')
                        cur.execute('SET LOCAL search_path = public, extensions')
                    yield conn
        manager = ReadOnly(config)
        self.resources.append(manager)
        with manager.get_connection() as conn, conn.cursor() as cur:
            verify_target(conn,cur,config)
            cur.execute('SET LOCAL search_path = public, extensions')
            cur.execute('SELECT chunk_id FROM public.evidence_chunks')
            require({row[0] for row in cur.fetchall()}==set(self.meta),'Unexpected corpus')
            cur.execute('''SELECT c.chunk_id,c.document_id,c.content,v.embedding::text
                           FROM public.evidence_chunks c JOIN public.chunk_embeddings v USING(chunk_id)
                           WHERE c.chunk_id=ANY(%s)''',(list(self.meta),))
            vectors = {}
            for cid,doc,content,raw in cur.fetchall():
                require(doc==self.meta[cid]['document_id'] and content==self.meta[cid]['content'],'Corpus mismatch')
                vectors[cid] = self.encoder.validate_dimension(json.loads(raw))
            require(set(vectors)==set(self.meta),'Incomplete test vectors')
        self.vectors = vectors
        return DatabaseLoader(connection_manager=manager)

    def graph(self):
        from scripts.populate_neo4j_test_graph import confirmed_target
        from src.knowledge_base.graph_builder import GraphBuilder, Neo4jConnectionManager
        from src.retrieval.graph_retriever import GraphRetriever
        manager = Neo4jConnectionManager(confirmed_target(self.env,self.settings))
        self.resources.append(manager)
        manager.verify_connectivity()
        builder = GraphBuilder(connection_manager=manager)
        nodes = builder.execute_read('MATCH (c:EvidenceChunk) RETURN c.chunk_id AS id,c.document_id AS doc')
        require(len(nodes)==len(self.meta) and {n['id']:n['doc'] for n in nodes}=={k:v['document_id'] for k,v in self.meta.items()},'Graph ID mismatch')
        require(builder.execute_read('MATCH ()-[:SUPPORTED_BY]->(:EvidenceChunk) RETURN 1 AS ok LIMIT 1'),'No evidence links')
        return GraphRetriever(retrieval_config_path=CONFIG,graph_builder=builder)

    def bm25(self):
        from src.retrieval.bm25_retriever import BM25Retriever
        retriever = BM25Retriever(retrieval_config_path=CONFIG)
        directory = ROOT/'storage/test/bm25'
        require(retriever.index_path.resolve()==directory/'bm25_index.pkl' and retriever.mapping_path.resolve()==directory/'chunk_mapping.json','Not test paths')
        bundle = retriever._load_bundle()
        ids = bundle.mapping.index_to_chunk_id
        require(set(ids)==set(self.meta) and len(ids)==bundle.index.corpus_size==len(bundle.tokenized_corpus),'Mapping mismatch')
        for cid, tokens in zip(ids,bundle.tokenized_corpus):
            require(retriever.index_builder.tokenizer.tokenize(self.meta[cid]['content'])==tokens,'Token mismatch')
        return retriever

    def semantic(self):
        from scripts.populate_pgvector_test_data import MODEL, REVISION, WEIGHTS
        from src.retrieval.semantic_retriever import SemanticRetriever
        require(self.encoder.config.model_name==MODEL,'Model configuration changed')
        repo = MODELS/'hub'/('models--'+MODEL.replace('/','--'))
        require(read(repo/'refs/main').strip()==REVISION and not Path(MODEL).exists(),'Local revision mismatch')
        with (repo/'snapshots'/REVISION/'pytorch_model.bin').open('rb') as stream:
            require(hashlib.file_digest(stream,'sha256').hexdigest()==WEIGHTS,'Weight checksum mismatch')
        self.note('Cached model verified: '+MODEL)
        return SemanticRetriever(retrieval_config_path=CONFIG,embedding_generator=self.encoder,database_loader=self.services['Supabase'])

    def gemini(self):
        from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
        from src.query_processing.query_processor import QueryProcessor,TemporaryQueryStore
        key = self.env.get('GEMINI_API_KEY') or ''
        model = self.settings['llm']['model']
        require(key.strip() and not key.startswith(('your_','<')) and (self.env.get('GEMINI_MODEL') or model)==model,'Check test Gemini config')
        generator = PatientAwareQueryGenerator(api_key=key,model_name=model)
        return QueryProcessor(generator=generator,temp_store=TemporaryQueryStore('memory'))

    def process(self, obj):
        from src.patient_context.patient_loader import PatientInputLoader
        from src.patient_context.context_processor import PatientContextProcessor
        if obj is None:
            return None
        safe(obj)
        return PatientContextProcessor().process(PatientInputLoader().load_from_dict(obj))

    def display(self,context):
        if context is None:
            print('No patient context')
            return
        for key,value in context.model_dump(exclude_none=True,exclude={'patient_id'}).items():
            if isinstance(value,dict):
                value = {k:v for k,v in value.items() if v!={}}
            print(' ',key.replace('_',' '),':',json.dumps(value,ensure_ascii=False) if value else ('none' if key.startswith('missing') else 'not reported'))

    def patient(self):
        profiles = json.loads(read(DATA/'synthetic_patients.json'))
        for index,profile in enumerate(profiles,1):
            profile.pop('patient_id',None)
            demo = profile['demographics']
            demo.pop('name',None)
            demo.pop('additional_attributes',None)
            print('Synthetic profile',index)
            self.display(self.process(profile))
        choice = input('Profile 1-4, 5 no context, 6 fictional JSON: ').strip()
        require(choice in ('1','2','3','4','5','6'),'Choose a listed number.')
        if choice=='6':
            print('Example structure: {"demographics":{"age":55},"symptoms":{"text":"chest pressure"}}')
            raw = json.loads(input('One line of fictional JSON only, no identifiers: '))
            require(isinstance(raw,dict),'Expected a JSON object.')
            label = 'Custom fictional profile'
        elif choice=='5':
            raw = None
            label = 'No context'
        else:
            raw = profiles[int(choice)-1]
            label = 'Synthetic profile '+choice
        context = self.process(raw)
        self.display(context)
        require(confirm('Confirm this fictional selection?'),'Selection cancelled. Choose stage 2 to change.')
        self.clear_after(2)
        self.context = context
        self.saved['profile'] = raw
        self.summary['2'] = label+(' — validated' if raw is not None else ' — validation not applicable')

    def query(self):
        require('profile' in self.saved,'Choose stage 2 first.')
        print('Examples only:')
        for item in json.loads(read(DATA/'synthetic_queries.json')):
            print('-',item['original_query'])
        text = input('Type a fictional clinical question, without identifying information: ').strip()
        require(text,'Question cannot be empty.')
        safe(text)
        self.display(self.context)
        print('Question:',text)
        require(confirm('Confirm context and question?'),'Cancelled. Choose 2 or 3 to revise.')
        self.clear_after(3)
        self.saved['query'] = text
        self.summary['3'] = text

    def generate(self):
        from src.query_processing.patient_aware_query_generator import sanitize_patient_context_for_llm
        require('query' in self.saved and 'Gemini' in self.services,'Complete stage 3 and check Gemini configuration in stage 1.')
        proc = self.services['Gemini']
        text = self.saved['query']
        sanitized = sanitize_patient_context_for_llm(self.context)
        safe(sanitized)
        safe(text)
        print('Review the clinical data going to Gemini:',pretty(sanitized),text,sep='\n')
        require(confirm('Fictional, no identifying details? Send one request to Gemini now?'),'Gemini request cancelled.')
        result = proc.process_query(text,self.context,query_id='MANUAL_'+uuid4().hex[:12],persist_temp=False)
        record = result.model_dump(mode='json',exclude={'patient_id'})
        safe(record['selected_patient_attributes'])
        self.clear_after(4)
        self.generated = result
        self.saved['generated'] = record
        lines = []
        for method, value in self.queries().items():
            desc = {'BM25':'keywords for exact terms','SEMANTIC':'natural language for vector similarity','GRAPH':'entities and directed relationships'}[method]
            lines.append(method+' — '+desc+': '+pretty(value))
        self.summary['4'] = '\n\n'.join(lines)
        print(self.summary['4'])
        if proc.generator.last_grounding_warnings or proc.generator.last_dropped_attributes:
            self.note('Warning: Gemini grounding warnings or discarded attributes. Review before retrieval.')
        if result.graph_query.parameters:
            self.note('Warning: the graph retriever ignores optional parameters.')
        self.artifact('generated.json',result.to_retrieval_payload().model_dump(mode='json'))

    def queries(self):
        require(self.generated is not None,'Run stage 4 first.')
        return {'BM25':self.generated.bm25_query.model_dump(mode='json'),
                'SEMANTIC':self.generated.semantic_query,'GRAPH':self.generated.graph_query.model_dump(mode='json')}

    def verify_hits(self,hits):
        for h in hits:
            require(h.chunk_id in self.meta and h.document_id in (None,self.meta[h.chunk_id]['document_id'])
                    and h.query_id==self.generated.query_id,'Unexpected evidence or query ID. Stop and verify test stores.')

    def inspect_hits(self,hits):
        self.verify_hits(hits)
        records = []
        for h in hits:
            m = self.meta[h.chunk_id]
            print(h.retrieval_method,h.retrieval_rank,h.chunk_id,m['document_id'],h.retrieval_score,m['source'],m['source_url'])
            print(m['content'].split(']',1)[-1].strip()[:200])
            records.append({'hit':h.model_dump(mode='json'),'evidence':m})
        print('Hits:',len(hits))
        return records

    def trace(self,hits):
        if not hits:
            return []
        retriever = self.services['GRAPH']
        cypher, params = retriever.build_parameterized_cypher(self.generated.graph_query,retriever.top_k)
        # Inspect the same allow-listed matches before the retriever aggregates them.
        prefix, sep, _ = cypher.partition('WITH c, count(DISTINCT seed)')
        require(sep,'Graph query structure changed; review trace support.')
        params['ids'] = [h.chunk_id for h in hits]
        projection = ('startNode(r).name AS origin,type(r) AS relation,endNode(r).name AS target'
                      if 'rel_endpoints' in params else "seed.name AS origin,'SUPPORTED_BY' AS relation,c.chunk_id AS target")
        statement = prefix+'WITH * WHERE c.chunk_id IN $ids RETURN DISTINCT c.chunk_id AS chunk,seed.name AS matched,'+projection
        rows = retriever.graph_builder.execute_read(statement,params)
        print('Matched graph evidence:',pretty(rows))
        require({r['chunk'] for r in rows}==set(params['ids']),'Incomplete graph trace. Check test graph.')
        return rows

    def individual(self):
        queries = self.queries()
        choice = input('1 BM25 / 2 Semantic / 3 Graph: ').strip()
        require(choice in ('1','2','3'),'Choose one retriever.')
        method = METHODS[int(choice)-1]
        require(method in self.services,'Unavailable. Review stage 1 and retry.')
        print(method,pretty(queries[method]))
        require(confirm('Run this retriever only?'),'Cancelled.')
        started = time.perf_counter()
        hits = self.services[method].retrieve(self.generated.query_id,queries[method])
        elapsed = time.perf_counter()-started
        records = self.inspect_hits(hits)
        data = {'results':records,'seconds':elapsed}
        if method=='GRAPH':
            data['matches'] = self.trace(hits)
        self.artifact(method+'.json',data)
        self.summary['5'] = self.summary.get('5','')+f'\n- {method}: {len(hits)} hits in {elapsed:.3f}s'

    def combine(self):
        from src.retrieval.hybrid_retriever import HybridRetriever
        print(pretty(self.queries()))
        require(all(m in self.services for m in METHODS),'Check unavailable components in stage 1.')
        require(confirm('Run all three retrieval methods using these queries?'),'Cancelled.')
        engine = HybridRetriever(retrieval_config_path=CONFIG,bm25_retriever=self.services['BM25'],
            semantic_retriever=self.services['SEMANTIC'],graph_retriever=self.services['GRAPH'])
        start = time.perf_counter()
        result = engine.retrieve(self.generated)
        elapsed = time.perf_counter()-start
        records = self.inspect_hits(result.results)
        groups = defaultdict(list)
        counts = {}
        for method in METHODS:
            selected = [h for h in result.results if h.retrieval_method==method]
            counts[method] = len(selected)
            for h in selected:
                groups[h.chunk_id].append(method)
        result = result.model_copy(update={'failed_methods':{k:'failed' for k in result.failed_methods},'warnings':['Review retrieval configuration' for _ in result.warnings]})
        data = result.model_dump(mode='json')
        summary = {'counts':counts,'unique':len(groups),'overlap':{k:v for k,v in groups.items() if len(set(v))>1},
                   'succeeded':result.succeeded_methods,'failed':result.failed_methods,'warnings':result.warnings,
                   'seconds':elapsed,'method_ms':result.method_latency_ms}
        self.clear_after(6)
        self.hybrid = result
        self.saved['hybrid'] = data
        self.summary['6'] = pretty(summary)
        print(self.summary['6'])
        self.artifact('hybrid.json',{'summary':summary,'hits':records,'combined':groups})

    def deduplicate(self):
        require(self.hybrid is not None and 'Supabase' in self.services,'Complete hybrid retrieval and verify test vectors first.')
        result = self.pipeline.deduplicator.deduplicate(self.hybrid,embeddings_by_chunk_id=self.vectors,evidence_metadata=self.meta)
        groups = defaultdict(list)
        for hit in self.hybrid.results:
            groups[hit.chunk_id].append([hit.retrieval_method,hit.retrieval_score])
        data = {'before':len(self.hybrid.results),'exact':result.exact_duplicates_merged,
                'exact_groups':{k:v for k,v in groups.items() if len(v)>1},'near':result.near_duplicates_suppressed,
                'near_groups':[asdict(g) for g in result.duplicate_groups],'remaining':len(result.candidates),
                'retained':[c.model_dump(mode='json') for c in result.candidates]}
        print(pretty(data))
        self.artifact('deduplication.json',data)
        self.clear_after(7)
        self.dedup = result
        self.summary['7'] = 'Before: {before}; exact: {exact}; near: {near}; remaining: {remaining}'.format(**data)

    def rank(self):
        require(self.dedup is not None,'Review stage 7 first.')
        print('The existing ranking pipeline repeats deduplication with the same inputs. Patient matching uses clinical terms.')
        out = self.pipeline.rank(self.hybrid,evidence_metadata=self.meta,embeddings_by_chunk_id=self.vectors,
                                 query_context=self.generated,patient_context=self.context)
        require({d.candidate.chunk_id for d in out.ranked_details}=={c.chunk_id for c in self.dedup.candidates},'Reviewed candidates changed.')
        weights = self.pipeline.scorer.config.weights.model_dump()
        print('Base weights:',weights,'Missing criteria (—) are excluded; remaining weights are rescaled. No signals means zero.')
        table = ['Rank | Chunk ID | Document ID | Query | Patient | Graph | Quality | Recency | Final']
        records = []
        for d in out.ranked_details:
            r = d.ranking
            scores = ['—' if k in r.missing_criteria else str(getattr(r,k)) for k in weights]
            table.append(' | '.join([str(r.final_rank),r.chunk_id,d.candidate.document_id,*scores,str(r.final_score)]))
            records.append({'ranking':r.model_dump(mode='json'),'weights':d.effective_weights,
                            'candidate':d.candidate.model_dump(mode='json'),'evidence':self.meta[r.chunk_id]})
        print('\n'.join(table))
        self.artifact('ranking.json',records)
        self.clear_after(8)
        self.ranked = out
        self.summary['8'] = 'Base weights: '+pretty(weights)+'\n\n```\n'+'\n'.join(table)+'\n```'

    def export(self):
        from src.contracts import ExportBundle
        require(self.ranked is not None,'Run stage 8 first.')
        paths = self.exporter.export(self.ranked,formats=['json','csv'],output_dir=self.attempt)
        bundle = ExportBundle.model_validate_json(read(paths['json']))
        with paths['csv'].open(encoding='utf8',newline='') as stream:
            rows = list(csv.DictReader(stream,strict=True))
        expected = [(r.chunk_id,r.final_rank,r.final_score) for r in self.ranked.rankings]
        require(expected==[(i.chunk_id,i.final_rank,i.final_score) for i in bundle.results]
                ==[(r['chunk_id'],int(r['final_rank']),float(r['final_score'])) for r in rows],'Export read-back mismatch.')
        self.summary['9'] = f'{len(expected)} ranks verified.\n'+'\n'.join(str(p) for p in paths.values())
        self.note(self.summary['9'])

    def menu(self):
        actions = [self.environment,self.patient,self.query,self.generate,self.individual,self.combine,self.deduplicate,self.rank,self.export]
        print('Synthetic only. Never enter real patient data, identifiers or credentials.')
        print('Session:',self.folder,'\nLog:',self.log,'\nSummary:',self.report)
        print('Resume from the project directory with the same command plus --resume',self.folder.name)
        while True:
            print('\nChoose ONE stage. Repeat a number to rerun. Earlier outputs stay on disk.')
            for i,title in enumerate(STAGES,1):
                print(i,title)
            choice = input('Stage number, or q to pause: ').strip().lower()
            if choice=='q':
                return
            if choice=='10':
                self.checkpoint()
                print(read(self.report))
                continue
            if choice not in [str(i) for i in range(1,10)] or (choice!='1' and not self.ready):
                print('Select 1 to check the environment first.')
                continue
            i = int(choice)
            if not confirm('Start '+STAGES[i-1]+'?'):
                continue
            self.attempt = Path(tempfile.mkdtemp(prefix=f'{now()}_stage{i}_',dir=self.folder))
            self.note(f'Stage {i} requested')
            try:
                actions[i-1]()
                self.note(f'Stage {i} complete. Review before choosing the next number.')
            except Stop as exc:
                self.note('Paused: '+str(exc))
            except Exception as exc:
                advice = {1:'Check test configuration, ignored credentials, Python requirements and fixture files.',
                          2:'Check the seven-category JSON and data types.',3:'Check question text.',
                          4:'Check model access, quota and response validation before retrying.',
                          5:'Review stage 1 and the chosen query.',6:'Review service readiness and generated inputs.',
                          7:'Check synthetic IDs and vector alignment.',8:'Check evidence and patient metadata.',
                          9:'Check permissions, disk space and hard-link support.'}
                self.note(f'Stage {i} error: {type(exc).__name__}. '+advice[i])
            self.checkpoint()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume',help='Manual session folder name only')
    args = parser.parse_args()
    if not confirm('Open the manual menu and save synthetic-only checkpoints locally? No stages run automatically.'):
        return
    os.chdir(ROOT)
    os.environ.update(HF_HOME=str(MODELS),HF_HUB_OFFLINE='1',HF_HUB_DISABLE_IMPLICIT_TOKEN='1',
                      HF_HUB_DISABLE_TELEMETRY='1',PYTHON_DOTENV_DISABLED='1',TRANSFORMERS_OFFLINE='1')
    logging.disable(logging.CRITICAL)
    logging.getLogger('curamind').addHandler(logging.NullHandler())
    require(BASE.resolve()==BASE,'Refusing redirected test directory.')
    BASE.mkdir(parents=True,exist_ok=True)
    if args.resume:
        require(re.fullmatch(r'run_[A-Za-z0-9_-]+',args.resume),'Use the printed session name only.')
        folder = BASE/args.resume
        require(folder.resolve()==folder and (folder/'checkpoint.json').is_file() and not any(p.is_symlink() for p in folder.iterdir()),'Invalid session folder.')
    else:
        folder = Path(tempfile.mkdtemp(prefix='run_'+now()+'_',dir=BASE))
    session = Session(folder)
    try:
        session.menu()
    finally:
        session.close()
        session.checkpoint()


if __name__=='__main__':
    try:
        main()
    except (KeyboardInterrupt,EOFError):
        print('Paused.')
    except Stop as exc:
        print(str(exc))
    except Exception as exc:
        print('Stopped:',type(exc).__name__,'Check session path, permissions and environment. No automatic retry.')
