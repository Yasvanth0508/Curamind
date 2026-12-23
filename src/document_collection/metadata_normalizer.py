"""Source metadata reconciliation. No missing values are imputed."""
import re
import datetime
import xml.etree.ElementTree as ET
from src.contracts import DocumentMetadata


class DocumentMetadataNormalizer:
    types = {
        'Guidelines and consensus': 'Clinical Guideline',
        'Systematic reviews': 'Systematic Review',
        'RCT publications': 'RCT',
        'Observational research': 'Original Research',
        'ClinicalTrials.gov records': 'Clinical Trial'
    }

    @staticmethod
    def date(entry):
        # Read only the preserved publication-date metadata, not the source article.
        node = ET.fromstring(entry['markup'])
        parts = [node.findtext(key) for key in ('year','month','day')]
        if not parts[0] or not parts[0].isdigit() or (parts[2] and not parts[1]):
            return None
        year, month, day = [int(part or 1) for part in parts]
        value = datetime.date(year,month,day).isoformat()
        return value[:10 if parts[2] else 7 if parts[1] else 4]

    def normalize(self, doc, row, clean):
        flags = []
        fields = dict(doc['metadata']['document_metadata']).copy()
        for key in ('document_id','title','source','publication_year','document_type','doi','source_url'):
            if fields.get(key) != row.get(key):
                flags.append('Metadata discrepancy: '+key)
            if key != 'title' and doc.get(key) != fields.get(key):
                flags.append('Extracted field differs: '+key)
        for key in ('title','source','source_url'):
            if not fields.get(key):
                raise ValueError('Required attribution missing: '+key)
            fields[key] = clean(fields[key])
        title_basis = 'matching source title'
        if doc.get('title') and clean(doc['title']) != fields['title']:
            dash = str.maketrans('‐‑–','---')
            translations = []
            for part in doc['metadata'].get('ancillary',[]):
                if part.get('kind') == 'translation':
                    title = ET.fromstring(part['markup']).find('front-stub/title-group/article-title')
                    if title is not None:
                        translations.append(clean(''.join(title.itertext())))
            if clean(doc['title']).translate(dash) == fields['title'].translate(dash):
                title_basis = 'typographic dash variant; both retained'
            elif (doc['metadata'].get('language_selection',{}).get('translated') and
                  doc['metadata']['language_selection']['selected']=='en'):
                fields['title'] = clean(doc['title'])
                title_basis = 'Official English edition; original title retained in selection'
            elif fields['title'] in translations:
                title_basis = 'selection matches embedded JATS translation; primary title retained'
            else:
                flags.append('Source and selection titles differ; preserve both')
        if fields.get('doi'):
            fields['doi'] = re.sub(r'^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)', '',fields['doi'].strip(),flags=re.I)
            if not re.fullmatch(r'10\.\d{4,9}/[^\s]+',fields['doi']):
                flags.append('Unrecognized DOI syntax')
        if self.types.get(row['category']) != fields['document_type']:
            flags.append('Category and contract type disagree')
        dates = []
        for entry in doc['metadata'].get('publication_dates',[]):
            try:
                iso = self.date(entry)
            except (ValueError,ET.ParseError,KeyError):
                iso = None
            if not iso:
                flags.append('Unparsed source date retained')
            dates.append({'iso':iso,'attributes':entry.get('attributes'),'location':entry.get('location')})
        years = {int(d['iso'][:4]) for d in dates if d['iso']}
        if years and fields['publication_year'] not in years:
            flags.append('Publication year not found among supplied dates')
        validated = DocumentMetadata.model_validate(fields).model_dump(mode='json')
        subtype = row.get('study_design')
        collection = dict(category=row['category'], subtype=subtype, dates=dates,
                          identifiers=doc['source_identifiers'], associated_trial_id=row.get('associated_trial_id'),
                          formal_guideline=row.get('formal_guideline'),api_url=row.get('api_url'),
                          api_retrieval_date=row.get('api_retrieval_date'),attribution=row.get('attribution'))
        collection['title_basis'] = title_basis
        if subtype == 'Expert consensus':
            collection['formal_guideline'] = False
            collection['type_note'] = 'Expert consensus only. The contract enum is an umbrella, not a guideline designation.'
            collection['guideline_rubric_allowed'] = False
            if row.get('formal_guideline') is not False or 'expert consensus' not in fields['title'].casefold():
                flags.append('Unconfirmed consensus subtype')
        return validated, collection, flags
