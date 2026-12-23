"""Select evidence without altering the structured clinical source."""
from collections import Counter, defaultdict
import re

ADMIN = re.compile(r'author contributions?|funding|conflicts? of interests?( statement)?|disclosures?|acknowledg(e)?ments?|copyright',re.I)


def exclusion(section, paragraph):
    heading = (section['title'] or '').strip()
    value = paragraph['text'].strip()
    if ADMIN.fullmatch(heading):
        return 'administrative'
    if value.startswith('See the editorial comment for this article'):
        return 'editorial pointer'
    if re.fullmatch(r'Below is the link to the electronic supplementary material\.?',value,re.I):
        return 'supplementary link'
    if re.fullmatch(r'The authors? declare[s]? no conflicts? of interest\.?',value,re.I):
        return 'disclosure'
    return None


def select(doc):
    removed = []
    sections = []
    for section in doc['sections']:
        paragraphs = section['paragraphs']
        toc = (not section['title'] and len(paragraphs)>10 and
               all('/list[1]/list-item' in p['location'] for p in paragraphs) and
               sum(bool(re.search(r'\s\d{1,3}$',p['text'])) for p in paragraphs)>len(paragraphs)*0.65 and
               any(re.match(r'(?i)^references\s+\d+$',p['text']) for p in paragraphs))
        kept = []
        for p in paragraphs:
            reason = 'contents list' if toc else exclusion(section,p)
            if reason:
                removed.append(dict(location=p['location'],reason=reason))
            else:
                kept.append(p)
        sections.append(dict(section,paragraphs=kept))
    return dict(doc,sections=sections),removed


def screen(chunks,refs):
    exact = defaultdict(list)
    postings = defaultdict(list)
    shingles = {}
    near = []
    language = []
    for c in chunks:
        cid = c['chunk_id']
        text = ' '.join(c['content'].casefold().split())
        exact[text].append(cid)
        if len(re.findall(r'\b(?:não|dos|para|uma|pacientes|tratamento|doença|avaliação|recomendação|com|das|risco)\b',text))>=3:
            language.append(cid)
        # Ignore repeated captions, headers and notes in the similarity screen.
        if refs[cid]['kind']=='table':
            continue
        words = text.split()
        if len(words)<10:
            continue
        grams = set(zip(words,words[1:],words[2:]))
        matches = Counter(k for gram in grams for k in postings[gram])
        for other,n in sorted(matches.items()):
            score = n/(len(grams)+len(shingles[other])-n)
            if score>=0.8:
                near.append([other,cid,round(score,4)])
        for gram in grams:
            postings[gram].append(cid)
        shingles[cid] = grams
    return [v for v in exact.values() if len(v)>1],near,language
