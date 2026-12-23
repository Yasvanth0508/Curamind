"""JATS mixed content, preserving element coordinates and inline markup."""
from collections import Counter
import xml.etree.ElementTree as ET
from .extraction_contracts import BaseDocumentExtractor


def text(node):
    if node is None:
        return None
    return ''.join(node.itertext())


def markup(node):
    # Tails belong to the enclosing flow; raw bytes remain authoritative.
    tail = node.tail
    node.tail = None
    try:
        return ET.tostring(node, encoding='unicode')
    finally:
        node.tail = tail


def coordinates(node):
    paths = {}
    def visit(element, path):
        paths[element] = (path, len(paths)+1)
        counts = Counter()
        for child in element:
            counts[child.tag] += 1
            visit(child, f'{path}/{child.tag}[{counts[child.tag]}]')
    visit(node, '/'+node.tag+'[1]')
    return paths


def table_data(table, paths):
    rows = []
    for tr in table.iter('tr'):
        cells = []
        for cell in tr:
            if cell.tag in ('td','th'):
                cells.append(dict(kind=cell.tag, text=text(cell), attributes=cell.attrib,
                                  markup=markup(cell), location=paths[cell][0]))
        rows.append(dict(location=paths[tr][0], cells=cells))
    return dict(location=paths[table][0], rows=rows, attributes=table.attrib)



LANG = '{http://www.w3.org/XML/1998/namespace}lang'


def select_english(root, approved_license=None, strict=True):
    """Choose one JATS edition, never mix translated and original bodies."""
    def language(n):
        return n.get(LANG,'').lower().split('-')[0]

    alternatives = root.findall("sub-article[@article-type='translation']")
    candidates = [n for n in alternatives if language(n)=='en']
    chosen = root
    if language(root)!='en' and (strict or language(root)):
        if len(candidates)!=1:
            raise ValueError('LANGUAGE_REVIEW_REQUIRED: no unique English edition')
        chosen = candidates[0]
    translated = chosen is not root
    meta = chosen.find('front-stub' if translated else 'front/article-meta')
    body = chosen.find('body')
    if meta is None or body is None or not body.findall('.//p'):
        raise ValueError('LANGUAGE_REVIEW_REQUIRED: incomplete edition')
    doi = meta.findtext("article-id[@pub-id-type='doi']")
    if translated:
        urls = [v.text for v in root.findall('front/article-meta/permissions/license/{*}license_ref')]
        if not approved_license or approved_license not in urls or chosen.findall('.//permissions'):
            raise ValueError('LANGUAGE_REVIEW_REQUIRED: verify translation rights')
        if not doi or not text(meta.find('title-group/article-title')):
            raise ValueError('LANGUAGE_REVIEW_REQUIRED: incomplete translation metadata')
    decision = dict(preferred='en', available=sorted({language(n) for n in [root,*alternatives]}),
                    primary=language(root), selected=language(chosen), translated=translated,
                    selected_doi=doi, edition_id=chosen.get('id'),
                    source_path=coordinates(root)[chosen][0], license_url=approved_license,
                    rights_basis='article-level licence' if translated else 'approved primary')
    return chosen,meta,decision


def language_screen(data,row):
    if row['original_format']!='xml':
        return dict(status='LANGUAGE_REVIEW_REQUIRED',preferred='en')
    try:
        if b'<!ENTITY' in data.upper():
            raise ValueError('Unsafe XML')
        _,_,decision = select_english(ET.fromstring(data),row.get('license_url'))
        return dict(status='SELECTED',**decision)
    except (ET.ParseError,ValueError):
        return dict(status='LANGUAGE_REVIEW_REQUIRED',preferred='en')


class XMLDocumentExtractor(BaseDocumentExtractor):
    def extract(self, data, *, approved_license=None, strict=False):
        if b'<!ENTITY' in data.upper():
            raise ValueError('Entity declarations not supported')
        article = ET.fromstring(data)
        for node in article.iter():
            if node.tag.startswith('{') and 'MathML' not in node.tag:
                node.tag = node.tag.split('}',1)[1]
        body = article.find('body')
        meta = article.find('front/article-meta')
        if article.tag != 'article' or body is None or meta is None:
            raise ValueError('Expected JATS article')
        paths = coordinates(article)
        primary = article
        primary_meta = meta
        article,meta,decision = select_english(primary,approved_license,strict)
        body = article.find('body')
        warnings = []
        sections = []
        tables = []
        figures = []
        extra = []
        partial = False

        def detail(node):
            return dict(location=paths[node][0], text=text(node), markup=markup(node),
                        attributes=node.attrib)

        def section(node, parent):
            path, order = paths[node]
            return dict(section_id=path, location=path, order=order,
                        source_id=node.get('id'), title=text(node.find('title')),
                        parent_id=parent['section_id'] if parent else None, paragraphs=[])

        def flow(node, current):
            for child in node:
                path, order = paths[child]
                if child.tag=='sec':
                    nested = section(child, current if current is not preamble else None)
                    sections.append(nested)
                    flow(child,nested)
                elif child.tag=='p':
                    # Embedded block children have their own records. Keep the full inline
                    # markup to preserve exact placement of list markers, breaks and math.
                    pieces = [child.text or '']
                    embedded = {'table-wrap','fig','list','boxed-text','supplementary-material'}
                    for part in child:
                        if part.tag not in embedded:
                            pieces.append(text(part))
                        pieces.append(part.tail or '')
                    value = ''.join(pieces)
                    if value.strip():
                        current['paragraphs'].append(dict(text=value, order=order,
                                                          location=path, markup=markup(child)))
                    elif not any(n.tag in embedded for n in child):
                        warnings.append('No selectable paragraph text at '+path)
                    for part in child:
                        if part.tag in ('list','boxed-text'):
                            flow(part,current)
                elif child.tag in ('list','list-item','boxed-text','disp-quote'):
                    flow(child,current)
                elif child.tag not in ('title','label','table-wrap','fig'):
                    extra.append(detail(child))

        preamble = section(body,None)
        flow(body,preamble)
        if preamble['paragraphs']:
            sections.insert(0,preamble)
        for item in sections:
            if not item['paragraphs']:
                node = next(n for n in body.iter('sec') if paths[n][0]==item['location'])
                if not any(n.tag not in ('label','title') for n in node):
                    warnings.append('Source section has heading only: '+item['location'])
        # Index floats in front, body and back separately from article prose.
        regions = [node for node in article if node.tag in ('front','front-stub','body','back','floats-group')]
        for region in regions:
            for wrap in region.iter('table-wrap'):
                grids = [table_data(t,paths) for t in wrap.iter('table')]
                loc = paths[wrap][0]
                if not grids or any(not grid['rows'] for grid in grids):
                    warnings.append('Unresolved table grid: '+loc)
                    partial = True
                tables.append(dict(location=loc, source_id=wrap.get('id'), label=text(wrap.find('label')),
                                   caption=text(wrap.find('caption')), grids=grids,
                                   footnotes=[detail(n) for n in wrap.findall('table-wrap-foot')],
                                   markup=markup(wrap)))
            for fig in region.iter('fig'):
                figures.append(dict(location=paths[fig][0], source_id=fig.get('id'),
                                    label=text(fig.find('label')),caption=text(fig.find('caption')),
                                    graphics=[g.attrib for g in fig.iter('graphic')],markup=markup(fig)))
        refs = []
        for ref in article.findall('back//ref'):
            refs.append(dict(**detail(ref), identifiers=[dict(kind=n.get('pub-id-type'), value=text(n))
                                                         for n in ref.iter('pub-id')]))
        authors = []
        for author in meta.findall('contrib-group/contrib'):
            if author.get('contrib-type','author')=='author':
                authors.append(dict(**detail(author),surname=text(author.find('.//surname')),
                                    given_names=text(author.find('.//given-names')),
                                    collective_name=text(author.find('collab')),
                                    affiliations=[n.get('rid') for n in author.findall('xref[@ref-type="aff"]')]))
        ancillary = []
        for sub in article.findall('sub-article'):
            ancillary.append(dict(kind=sub.get('article-type'),location=paths[sub][0],markup=markup(sub)))
        return dict(
            title=text(meta.find('title-group/article-title')), authors=authors,
            affiliations=[detail(n) for n in meta.iter('aff')],
            abstract=[detail(n) for n in meta if n.tag=='abstract' and n.get(LANG,'en').lower().split('-')[0]=='en'],
            keywords=[detail(n) for n in meta.iter('kwd')], sections=sections,
            tables=tables, figures=figures, references=refs, warnings=warnings, partial=partial,
            metadata=dict(
                identifiers=[detail(n) for n in meta.findall('article-id')],
                language_selection=decision,
                journal=text(primary.find('front/journal-meta/journal-title-group/journal-title')),
                publication_dates=[detail(n) for n in primary_meta.findall('pub-date')],
                first_page=text(primary_meta.find('fpage')),last_page=text(primary_meta.find('lpage')),
                language=article.get('{http://www.w3.org/XML/1998/namespace}lang'),
                inline_citations=[detail(n) for n in body.iter('xref') if n.get('ref-type')=='bibr'],
                additional_blocks=extra, ancillary=ancillary,
                back_matter=[detail(n) for n in article.findall('back/*') if n.tag!='ref-list'],
                body_structure=markup(body),front_structure=markup(meta if article is not primary else primary.find('front'))
            )
        )
