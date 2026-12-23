"""Official metadata and acquisition clients. Never log response bodies or request credentials."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from http.client import HTTPException
from urllib import error, parse, request

AWS = 'https://pmc-oa-opendata.s3.amazonaws.com/'
OAI = 'https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/'
EFETCH = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi'
CT = 'https://clinicaltrials.gov/api/v2/studies/'
XML_TYPES = {'application/xml', 'text/xml', 'application/jats+xml'}
MAX = 32 * 1024 * 1024


class Problem(Exception):
    def __init__(self, reason, status='DOWNLOAD_FAILED'):
        super().__init__(reason)
        self.status = status


def require(test, reason, status='IDENTITY_MISMATCH'):
    if not test:
        raise Problem(reason, status)


def permission(test, reason):
    require(test, reason, 'LICENCE_BLOCKED')


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Transport:
    def __init__(self, opener=None, sleep=time.sleep, timeout=45):
        self.open = opener or request.build_opener(NoRedirect()).open
        self.sleep = sleep
        self.timeout = timeout
        self.last = {}

    def get(self, url):
        host = parse.urlsplit(url).hostname
        service = 'ncbi' if host.endswith('.ncbi.nlm.nih.gov') else host
        gap = 0.55 if service == 'ncbi' else 0.4
        for attempt in range(3):
            wait = self.last.get(service, 0) + gap - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            self.last[service] = time.monotonic()
            req = request.Request(url, headers={'User-Agent': 'CuraMindAcademicAcquisition/1.0'})
            delay = 2 ** attempt
            try:
                with self.open(req, timeout=self.timeout) as response:
                    if response.status != 200:
                        raise Problem('Unexpected HTTP response')
                    data = response.read(MAX + 1)
                    size = response.headers.get('Content-Length')
                    if not data or len(data) > MAX or (size and int(size) != len(data)):
                        raise Problem('Invalid response length')
                    return data, response.headers.get_content_type()
            except error.HTTPError as exc:
                exc.close()
                if exc.code in (404, 410):
                    raise Problem('Missing source', 'SOURCE_UNAVAILABLE') from None
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise Problem(f'HTTP {exc.code}; retrieval stopped') from None
                retry = exc.headers.get('Retry-After') if exc.headers else None
                if retry and (not retry.isdigit() or int(retry) > 60):
                    raise Problem('Server requested later retry') from None
                delay = max(delay, int(retry or 0))
            except (OSError, HTTPException):
                pass
            if attempt < 2:
                self.sleep(delay)
        raise Problem('Network retries exhausted')


def normalized(value):
    return ''.join(ch for ch in unicodedata.normalize('NFKD', value.casefold()) if ch.isalnum())


def field(element):
    return ''.join(element.itertext()).strip() if element is not None else ''


def xml(data):
    if b'<!ENTITY' in data.upper():
        raise Problem('Unexpected XML entity declaration')
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise Problem('Malformed XML') from None


def json_object(data):
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError):
        raise Problem('Invalid JSON') from None
    if not isinstance(obj, dict):
        raise Problem('Expected JSON object')
    return obj


def validate_pdf(data):
    # Signature alone is not authorization or an identity check.
    if not (data.startswith(b'%PDF-') and b'%%EOF' in data[-1024:]):
        raise Problem('Invalid PDF signature')


class PubMedClient:
    def __init__(self, transport):
        self.transport = transport

    def fetch(self, pmids):
        params = dict(db='pubmed', id=','.join(pmids), retmode='xml', tool='CuraMindAcademic')
        for name, variable in [('api_key','NCBI_API_KEY'), ('email','NCBI_EMAIL')]:
            if os.getenv(variable):
                params[name] = os.environ[variable]
        data, mime = self.transport.get(EFETCH + '?' + parse.urlencode(params))
        if mime not in XML_TYPES:
            raise Problem('Unexpected PubMed MIME')
        items = {}
        for record in xml(data).findall('PubmedArticle'):
            article = record.find('MedlineCitation/Article')
            ids = {n.get('IdType'): n.text for n in record.findall('PubmedData/ArticleIdList/ArticleId')}
            pmid = record.findtext('MedlineCitation/PMID')
            authors = []
            for author in article.findall('AuthorList/Author'):
                authors.append(author.findtext('CollectiveName') or ' '.join(filter(None, [
                    author.findtext('ForeName') or author.findtext('Initials'),
                    author.findtext('LastName'), author.findtext('Suffix')
                ])))
            items[pmid] = dict(
                pmid=pmid, doi=ids.get('doi'), pmcid=ids.get('pmc'),
                title=field(article.find('ArticleTitle')), authors=authors,
                journal=article.findtext('Journal/Title'),
                publication_date={n.tag:n.text for n in article.findall('Journal/JournalIssue/PubDate/*')},
                abstract=' '.join(field(n) for n in article.findall('Abstract/AbstractText')) or None,
                retracted=any(n.text=='Retracted Publication' for n in article.findall('.//PublicationType'))
            )
        return items

    @staticmethod
    def validate(row, entry):
        require(entry and not entry['retracted'], 'PubMed record missing or retracted')
        for key in ('doi','pmid','pmcid'):
            require(str(entry[key]).lower() == row[key].lower(), 'PubMed mismatch: ' + key)
        require(normalized(entry['title']) == normalized(row['pubmed_title']), 'PubMed title mismatch')


def rights(row, front):
    permissions = front.findall('.//{*}article-meta/{*}permissions/{*}license')
    links = set()
    for node in permissions:
        for part in node.iter():
            for value in [part.text or '', *part.attrib.values()]:
                links.update(re.findall(r'creativecommons\.org/licenses/([a-z-]+/[0-9.]+)', value))
    permission(len(links)==1 and 'https://creativecommons.org/licenses/'+next(iter(links))+'/' == row['license_url'],
               'Missing, conflicting or changed article licence')


class PMCClient:
    def __init__(self, transport):
        self.transport = transport

    def check(self, row):
        pmc = row['pmcid']
        version = pmc + '.1'
        meta = AWS + 'metadata/' + version + '.json'
        endpoint = AWS + version + '/' + version + '.xml'
        notice = OAI + '?verb=GetRecord&identifier=oai:pubmedcentral.nih.gov:' + pmc[3:] + '&metadataPrefix=pmc_fm'
        require(row['automated_retrieval_url'] == endpoint and row['oa_metadata_url'] == meta
                and row['license_evidence_url'] == notice, 'Unapproved source URL')
        data, _ = self.transport.get(meta)
        m = json_object(data)
        require(m.get('pmcid') == pmc and str(m.get('pmid')) == row['pmid']
                and str(m.get('doi')).lower() == row['doi'].lower(), 'PMC identifiers differ')
        require(normalized(m.get('title','')) == normalized(row['pmc_title']), 'PMC title differs')
        permission(m.get('is_pmc_openaccess') is True and m.get('is_retracted') is False,
                   'OA status or retraction check failed')
        permission(m.get('license_code') in ('CC BY','CC BY-NC') and
                   m['license_code']+' 4.0' == row['license_name'], 'OA licence code differs')
        object_url = parse.urlsplit(m.get('xml_url',''))
        require(object_url.netloc == 'pmc-oa-opendata' and AWS+object_url.path.lstrip('/') == endpoint,
                'PMC object selection mismatch')
        header, _ = self.transport.get(notice)
        front = xml(header)
        doi = front.findtext('.//{*}article-meta/{*}article-id[@pub-id-type="doi"]')
        require(str(doi).lower() == row['doi'].lower(), 'PMC licence record DOI differs')
        rights(row,front)
        return parse.parse_qs(object_url.query).get('md5',[None])[0]

    @staticmethod
    def validate(row, data, mime):
        # PMC Cloud may serve JATS as generic binary. Never infer XML from that MIME alone.
        if mime not in XML_TYPES | {'binary/octet-stream','application/octet-stream'} or len(data)<1000:
            raise Problem('Unexpected JATS MIME or length')
        root = xml(data)
        require(root.tag.split('}')[-1]=='article' and root.find('{*}body') is not None,
                'Not a full JATS article')
        front = root.find('{*}front')
        require(front is not None, 'Missing article front matter')
        ids = {n.get('pub-id-type'):n.text for n in front.findall('{*}article-meta/{*}article-id')}
        require(str(ids.get('doi')).lower()==row['doi'].lower(), 'JATS DOI mismatch')
        require(ids.get('pmid')==row['pmid'], 'JATS PMID mismatch')
        pmcid = ids.get('pmcid') or ids.get('pmc') or ids.get('pmcaid')
        require(str(pmcid).removeprefix('PMC')==row['pmcid'][3:], 'JATS PMCID mismatch')
        current = field(front.find('{*}article-meta/{*}title-group/{*}article-title'))
        require(normalized(current)==normalized(row['pmc_title']), 'JATS title mismatch')
        rights(row,front)

    def fetch(self, row):
        expected = self.check(row)
        data, mime = self.transport.get(row['automated_retrieval_url'])
        if expected and hashlib.md5(data, usedforsecurity=False).hexdigest() != expected:
            raise Problem('PMC object checksum mismatch')
        self.validate(row,data,mime)
        return data,mime


class ClinicalTrialsClient:
    """Future explicitly cleared registry inputs only. Option B contains none."""
    def __init__(self, transport):
        self.transport = transport

    @staticmethod
    def validate(row,data,mime):
        if mime != 'application/json':
            raise Problem('Unexpected trial MIME')
        trial = json_object(data)
        protocol = trial.get('protocolSection',{})
        ident = protocol.get('identificationModule',{})
        require(ident.get('nctId') == row['nct_id'], 'NCT mismatch')
        require(normalized(ident.get('officialTitle','')) == normalized(row['title']), 'Study title differs')
        require(protocol.get('statusModule') and protocol.get('conditionsModule'), 'Incomplete trial')

    def fetch(self,row):
        permission(row.get('license_verified') is True and row.get('academic_processing_allowed') is True
                   and row.get('third_party_cleared') is True, 'Registry reuse not verified')
        require(row['api_url']==CT+row['nct_id'], 'Unexpected registry URL')
        data,mime = self.transport.get(row['api_url'])
        self.validate(row,data,mime)
        return data,mime
