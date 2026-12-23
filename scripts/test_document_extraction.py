"""Offline fixtures and an isolated verified source copy; no live services."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.document_collection.document_extractor import (
    DocumentExtractor, XMLDocumentExtractor, PDFDocumentExtractor,
    HTMLDocumentExtractor, JSONDocumentExtractor, ExtractionIssue, encoded
)


class ParserTests(unittest.TestCase):
    def test_jats(self):
        data = """<article><front><article-meta><title-group><article-title>CAD</article-title></title-group>
        <abstract><p>Trial</p></abstract></article-meta></front><body><sec id="a"><title>A</title>
        <p>  LDL ≤ 70 mg/dL, 5% <italic>vs</italic> β  </p><sec id="b"><title>B</title><p>Two</p></sec>
        <p>Three</p><table-wrap><caption><p>Values</p></caption><table><tr><th>Rate</th><td>3%</td></tr></table>
        <table-wrap-foot><fn><p>Note</p></fn></table-wrap-foot></table-wrap>
        <fig><caption><p>Figure</p></caption></fig></sec></body></article>"""
        parsed = XMLDocumentExtractor().extract(data.encode())
        first, second = parsed['sections']
        self.assertEqual(second['parent_id'],first['section_id'])
        self.assertEqual(first['paragraphs'][0]['text'],'  LDL ≤ 70 mg/dL, 5% vs β  ')
        self.assertLess(second['order'],first['paragraphs'][1]['order'])
        table = parsed['tables'][0]
        self.assertEqual(table['grids'][0]['rows'][0]['cells'][1]['text'],'3%')
        self.assertEqual(table['caption'],'Values')
        self.assertEqual(table['footnotes'][0]['text'],'Note')
        self.assertEqual(parsed['figures'][0]['caption'],'Figure')

    def test_bad_xml(self):
        with self.assertRaises(ET.ParseError):
            XMLDocumentExtractor().extract(b'<article>')

    def test_html(self):
        data = b'<article><h1>CAD</h1><nav><p>Menu</p></nav><h2>Trial</h2><p>Dose <b>5</b> mg</p></article>'
        parsed = HTMLDocumentExtractor().extract(data)
        self.assertEqual(parsed['title'],'CAD')
        self.assertEqual(parsed['sections'][1]['paragraphs'][0]['text'],'Dose 5 mg')
        self.assertNotIn('Menu',str(parsed))

    def test_registry(self):
        record = {'protocolSection':{'identificationModule':{'nctId':'NCT00000001','officialTitle':'Sample'}}}
        for results in (False,True):
            if results:
                record['resultsSection'] = {'outcomeMeasuresModule':{'outcomeMeasures':[]}}
            parsed = JSONDocumentExtractor().extract(encoded(record))
            self.assertEqual(parsed['registry'],record)

    def test_bad_json(self):
        with self.assertRaises(ValueError):
            JSONDocumentExtractor().extract(b'{')

    def test_pdf_pages(self):
        with pymupdf.open() as doc:
            for label in ['First page','Last page']:
                page = doc.new_page()
                page.insert_text((80,90),label)
            result = PDFDocumentExtractor().extract(doc.tobytes())
            blocks = [section['paragraphs'][0] for section in result['sections']]
            self.assertEqual([p['page'] for p in blocks],[1,2])
            self.assertEqual([p['text'] for p in blocks],['First page','Last page'])

    def test_pdf_no_text(self):
        for scanned in (False,True):
            with pymupdf.open() as doc:
                page = doc.new_page()
                if scanned:
                    pix = pymupdf.Pixmap(pymupdf.csRGB,pymupdf.IRect(0,0,20,20),False)
                    pix.clear_with(100)
                    page.insert_image(pymupdf.Rect(15,15,150,150),pixmap=pix)
                with self.assertRaises(ExtractionIssue) as issue:
                    PDFDocumentExtractor().extract(doc.tobytes())
                self.assertEqual(issue.exception.status,'NEEDS_OCR_REVIEW')

    def test_invalid_pdf(self):
        with self.assertRaises(ValueError):
            PDFDocumentExtractor().extract(b'not a PDF')


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        metadata = Path('data/corpus/metadata')
        (self.root/metadata).mkdir(parents=True)
        for name in ('document_manifest.option_b.json','download_manifest.json'):
            shutil.copyfile(ROOT/metadata/name,self.root/metadata/name)
        self.job = DocumentExtractor(self.root)
        self.key = 'CAD_DOC_102'
        self.path = Path(self.job.entries[self.key]['saved_path'])

    def test_unknown(self):
        self.job.selected[self.key]['original_format']='bad'
        self.assertEqual(self.job.run([self.key]),{'UNSUPPORTED_FORMAT':1})

    def test_missing(self):
        self.assertEqual(self.job.run([self.key]),{'SOURCE_INVALID':1})

    def test_wrong_checksum(self):
        target = self.root/self.path
        target.parent.mkdir(parents=True)
        target.write_bytes(b'bad fixture')
        self.assertEqual(self.job.run([self.key]),{'SOURCE_INVALID':1})
        self.assertFalse(self.job.output.exists())

    def test_resume_and_provenance(self):
        target = self.root/self.path
        target.parent.mkdir(parents=True)
        shutil.copyfile(ROOT/self.path,target)
        self.job.run([self.key])
        output = self.job.output/(self.key+'.json')
        original = output.read_bytes()
        entry = json.loads(original)
        self.assertEqual(entry['document_id'],self.key)
        self.assertEqual(entry['original_sha256'],hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(entry['source_identifiers']['pmid'],self.job.selected[self.key]['pmid'])
        second = DocumentExtractor(self.root)
        second.run([self.key])
        self.assertEqual(second.records[self.key]['last_action'],'SKIPPED_VALID')
        self.assertEqual(output.read_bytes(),original)
        second.run([self.key],force=True)
        self.assertEqual(second.records[self.key]['last_action'],'REPROCESSED')


if __name__=='__main__':
    unittest.main()
