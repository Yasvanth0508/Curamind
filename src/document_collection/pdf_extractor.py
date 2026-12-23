"""Block-wise PDF adapter. No OCR, column concatenation or inferred page numbers."""
import re
from .extraction_contracts import BaseDocumentExtractor, ExtractionIssue


class PDFDocumentExtractor(BaseDocumentExtractor):
    def extract(self, data):
        import pymupdf
        if not data.startswith(b'%PDF-'):
            raise ValueError('Invalid PDF')
        sections = []
        warnings = []
        tables = []
        figures = []
        order = 0
        with pymupdf.open(stream=data,filetype='pdf') as doc:
            if doc.needs_pass or doc.is_repaired or not doc.page_count:
                raise ValueError('Encrypted, damaged or empty PDF')
            meta = dict(doc.metadata)
            meta['page_count'] = doc.page_count
            for page in doc:
                number = page.number+1
                page_ref = f'page:{number}'
                blocks = page.get_text('dict',flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']
                section = None
                try:
                    for index, table in enumerate(page.find_tables().tables,1):
                        grid = table.extract()
                        if grid:
                            tables.append(dict(location=f'{page_ref}/table:{index}',page=number,
                                               bbox=list(table.bbox),grids=[{'rows':grid}]))
                except Exception:
                    warnings.append('Table detection failed on '+page_ref)
                for index,block in enumerate(blocks,1):
                    lines = block.get('lines',[])
                    value = '\n'.join(''.join(s['text'] for s in line['spans']) for line in lines)
                    if not value.strip():
                        continue
                    loc = f'{page_ref}/block:{index}'
                    order += 1
                    is_heading = len(lines)==1 and any(s['flags'] & 16 for s in lines[0]['spans'])
                    if section is None or is_heading:
                        section = dict(section_id=loc,order=order,location=loc,
                                       title=value if is_heading else None,paragraphs=[])
                        sections.append(section)
                    paragraph = dict(text=value,location=loc,page=number,order=order,bbox=block['bbox'])
                    section['paragraphs'].append(paragraph)
                    if re.match(r'^\s*(?:Fig\.?|Figure)\s*\d+',value,re.I):
                        figures.append(dict(location=loc,page=number,caption=value))
                if section is None:
                    warnings.append('No selectable text on '+page_ref)
        if not sections:
            raise ExtractionIssue('NEEDS_OCR_REVIEW','No selectable text in PDF')
        return dict(title=meta.get('title') or None,authors=[meta['author']] if meta.get('author') else [],
                    metadata=meta,sections=sections,tables=tables,figures=figures,
                    warnings=warnings,partial=bool(warnings))
