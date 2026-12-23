"""Local UTF-8 article HTML. Preserve mixed inline text and heading order."""
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from .extraction_contracts import BaseDocumentExtractor
from .xml_extractor import coordinates, markup, table_data, text


class Tree(HTMLParser):
    void = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self):
        super().__init__()
        self.stack = [ET.Element('document')]

    def handle_starttag(self, tag, attrs):
        if tag in ('p','li','td','th','tr') and self.stack[-1].tag == tag:
            self.stack.pop()
        node = ET.SubElement(self.stack[-1], tag, {k:v or '' for k,v in attrs})
        if tag not in self.void:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack)-1,0,-1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        node = self.stack[-1]
        if len(node):
            node[-1].tail = (node[-1].tail or '') + data
        else:
            node.text = (node.text or '') + data


class HTMLDocumentExtractor(BaseDocumentExtractor):
    def extract(self, data):
        parser = Tree()
        parser.feed(data.decode('utf-8-sig'))
        parser.close()
        tree = parser.stack[0]
        paths = coordinates(tree)
        metadata = [n.attrib for n in tree.iter('meta')]
        authors = [n.get('content') for n in metadata if n.get('name') in ('author','citation_author')]
        main = next((tree.find('.//'+tag) for tag in ('article','main','body')
                     if tree.find('.//'+tag) is not None), tree)
        sections = []
        stack = []
        tables = []
        figures = []
        abstracts = []
        warnings = []
        for container in list(main.iter()):
            for n in list(container):
                if n.tag in ('nav','script','style','head') or n.get('role')=='navigation' or 'advertisement' in n.get('class','').split():
                    index = list(container).index(n)
                    if index:
                        container[index-1].tail = (container[index-1].tail or '')+(n.tail or '')
                    else:
                        container.text = (container.text or '')+(n.tail or '')
                    container.remove(n)
        title = text(main.find('.//h1')) or text(tree.find('.//title'))
        def visit(n):
            loc, position = paths[n]
            if n.tag=='table':
                grid = table_data(n,paths)
                tables.append(dict(location=loc,caption=text(n.find('caption')),grids=[grid],markup=markup(n)))
                if not grid['rows']:
                    warnings.append('Missing grid at '+loc)
                return
            if n.tag=='figure':
                figures.append(dict(location=loc,caption=text(n.find('figcaption')),markup=markup(n)))
                return
            if n.get('id')=='abstract' or 'abstract' in n.get('class','').split():
                abstracts.append(dict(location=loc,text=text(n),markup=markup(n)))
                return
            if n.tag in ('h1','h2','h3','h4','h5','h6'):
                level = int(n.tag[1])
                while stack and stack[-1][0]>=level:
                    stack.pop()
                sec = dict(section_id=loc,location=loc,order=position,title=text(n),
                           parent_id=stack[-1][1]['section_id'] if stack else None,paragraphs=[])
                sections.append(sec)
                stack.append((level,sec))
                return
            if n.tag in ('p','li') and n.find('.//p') is None and text(n).strip():
                if not stack:
                    first = dict(section_id=loc,order=position,location=loc,paragraphs=[])
                    sections.append(first)
                    stack.append((0,first))
                stack[-1][1]['paragraphs'].append(dict(text=text(n),order=position,location=loc,markup=markup(n)))
                return
            for child in n:
                visit(child)
        visit(main)
        return dict(title=title,authors=authors,abstract=abstracts,sections=sections,tables=tables,
                    figures=figures,metadata={'publication':metadata,'article_markup':markup(main)},
                    partial=bool(warnings),warnings=warnings)
