"""Registry records remain structured; no generated clinical narrative."""
import json
import re
from .extraction_contracts import BaseDocumentExtractor


class JSONDocumentExtractor(BaseDocumentExtractor):
    def extract(self, data):
        record = json.loads(data)
        protocol = record['protocolSection']
        identity = protocol['identificationModule']
        if not re.fullmatch(r'NCT[0-9]{8}', identity['nctId']):
            raise ValueError('Invalid registry identifier')
        title = identity.get('officialTitle') or identity.get('briefTitle')
        if not title and not protocol.get('descriptionModule') and not record.get('resultsSection'):
            raise ValueError('No usable registry content')
        return dict(title=title, registry=record, metadata={'location':'/protocolSection'})
