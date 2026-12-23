"""Isolated acquisition tests; no network requests or persistent artifacts."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.document_collection.clients import (
    ClinicalTrialsClient, PMCClient, Problem, Transport, validate_pdf
)
from src.document_collection.document_downloader import (
    DocumentDownloader, SELECTION, eligible, load_manifest
)


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.row = load_manifest(SELECTION)[0]
        self.mock = Mock()
        self.job = DocumentDownloader(root=self.root, transport=self.mock)
        self.key = self.row['document_id']
        r = self.row
        self.article = f"""<article><front><article-meta>
          <article-id pub-id-type="doi">{r['doi']}</article-id>
          <article-id pub-id-type="pmid">{r['pmid']}</article-id>
          <article-id pub-id-type="pmc">{r['pmcid'][3:]}</article-id>
          <title-group><article-title>{r['pmc_title']}</article-title></title-group>
          <permissions><license><license-p>{r['license_url']}</license-p></license></permissions>
        </article-meta></front><body>{' ' * 1100}</body></article>""".encode()
        self.metadata = dict(r, retracted=False, title=r['pubmed_title'])
        self.job.pubmed.fetch = Mock(return_value={r['pmid']:self.metadata})
        self.job.pmc.check = Mock(return_value=None)
        self.mock.get.return_value = self.article,'application/xml'

    def test_manifest_and_selection(self):
        self.assertEqual(len(self.job.rows),30)
        self.assertIs(self.job.client(self.row), self.job.pmc)
        self.assertIs(self.job.client(dict(document_type='Clinical Trial',original_format='json')),self.job.trials)
        for status in ['CANDIDATE','REJECTED','UNAVAILABLE','LICENCE_REVIEW_REQUIRED']:
            self.assertFalse(eligible(dict(self.row,record_status=status)))
        self.assertFalse(eligible(dict(self.row,license_verified=False)))
        self.assertFalse(eligible(dict(self.row,download_authorized=False)))

    def test_save_resume_and_manifest(self):
        self.job.run([self.key])
        path = self.job.destination(self.row)
        self.assertEqual(path.read_bytes(),self.article)
        second = DocumentDownloader(root=self.root,transport=self.mock)
        second.run([self.key])
        self.assertEqual(self.mock.get.call_count,1)
        saved = json.loads(second.log.read_text(encoding='utf8'))['records'][0]
        self.assertEqual(saved['status'],'DOWNLOADED')
        self.assertTrue(saved['last_action'].startswith('SKIPPED'))
        self.assertEqual(len(saved['sha256']),64)

    def test_unknown_file_preserved(self):
        path = self.job.destination(self.row)
        path.parent.mkdir(parents=True)
        path.write_bytes(b'unrelated')
        self.job.run([self.key])
        self.assertEqual(path.read_bytes(),b'unrelated')
        self.mock.get.assert_not_called()

    def test_retry_and_timeouts(self):
        opener = Mock(side_effect=TimeoutError())
        with self.assertRaises(Problem):
            Transport(opener,sleep=Mock()).get('https://example.org/test')
        self.assertEqual(opener.call_count,3)

    def test_http_errors(self):
        for code,count in [(404,1),(403,1),(503,3),(429,3)]:
            opener = Mock(side_effect=HTTPError('test',code,'error',{},None))
            with self.assertRaises(Problem):
                Transport(opener,sleep=Mock()).get('https://example.org/test')
            self.assertEqual(opener.call_count,count)

    def test_invalid_formats(self):
        with self.assertRaises(Problem):
            validate_pdf(b'<html>not a pdf</html>')
        with self.assertRaises(Problem):
            PMCClient.validate(self.row,b'<invalid>'+b' '*1024,'application/xml')
        with self.assertRaises(Problem):
            ClinicalTrialsClient.validate({},b'{','application/json')

    def test_identity_and_rights(self):
        for field in ['doi','pmid','pmcid','pmc_title','license_url']:
            with self.assertRaises(Problem) as failure:
                PMCClient.validate({**self.row,field:'different'},self.article,'application/xml')
            expected = 'LICENCE_BLOCKED' if field=='license_url' else 'IDENTITY_MISMATCH'
            self.assertEqual(failure.exception.status,expected)
        with self.assertRaises(Problem):
            ClinicalTrialsClient.validate({'nct_id':'NCT00000001'},b'{}','application/json')

    def test_blocked_never_requests(self):
        self.job.rows[0]['record_status'] = 'LICENCE_REVIEW_REQUIRED'
        self.job.run([self.key])
        self.job.pubmed.fetch.assert_not_called()
        self.mock.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
