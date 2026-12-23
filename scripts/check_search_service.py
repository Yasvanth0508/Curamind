"""Live check of the search service (B05/B06). Uses confirmed test stores and Gemini; read-only."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.services.search_service import EvidenceSearchService


def main():
    service = EvidenceSearchService()
    t = time.perf_counter()
    report = service.readiness()
    print('ready', report['ready'], json.dumps(report['components']), round(time.perf_counter() - t, 1), 's', flush=True)
    assert report['ready'], report
    result = service.search('What evidence supports secondary prevention in coronary artery disease?',
                            {'medical_history': {'text': 'CAD and type 2 diabetes'}, 'medication_history': {'text': 'Aspirin'}}, 10)
    ids = [r['chunk_id'] for r in result['results']]
    assert ids and len(ids) == len(set(ids)) and [r['final_rank'] for r in result['results']] == list(range(1, len(ids) + 1))
    assert all(r['content'] == service.records[r['chunk_id']]['content'] for r in result['results'])
    print(result['state'], result['methods'], result['total_results'], result['elapsed_ms'], 'ms')
    print(result['results'][0]['chunk_id'], result['results'][0]['title'][:80])


if __name__ == '__main__':
    main()
