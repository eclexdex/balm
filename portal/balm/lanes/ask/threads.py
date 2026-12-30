"""BALM Threads. Local, literal mention mapping, not a diagnosis or NLP confidence score.

Use the actual English medspaCy ConText rule data; implement a bounded, purpose-specific
reader for LOWER/IN, optional tokens and directional scope. No external models, server,
mutable cross-user cache or terminology database. Local exceptions are documented below.
"""
from __future__ import annotations

from collections import Counter
import json
import re
from . import echo
from .medspacy_en import RULES_JSON

CARDS = ('visit', 'records', 'case')
LABELS = {'FAMILY': 'family', 'HISTORICAL': 'historical', 'NEGATED_EXISTENCE': 'negated',
          'POSSIBLE_EXISTENCE': 'possible', 'HYPOTHETICAL': 'hypothetical'}
PRIORITY = ('family', 'hypothetical', 'possible', 'negated', 'historical')
MAX_HITS = 80
SCAN_LIMIT = 2_000_000
HIT_LIMIT = 500
# Keep question/exclamation punctuation in the displayed passage so a
# question cannot silently become a repeated declarative sentence.
_SPLIT = re.compile(r'(?<!\d)\.(?=\s|$)|(?<=\d)\.(?!\d)|[;\n]|(?<=[!?])|\b(?:but|however|whereas|although|yet|instead)\b|,\s*(?=(?:the )?(?:patient|pt|she|he|now|today|denies|reports)\b)',re.I)
_HEADERS = re.compile(r'^(?:document|date on the document|kind of document|added to BALM|file|date|place|clinician|status|case):',re.I)
_SECTIONS = re.compile(r'^(?:summary:\s*)?(family (?:history|hx)|fhx|past (?:medical )?history|pmh|assessment|plan|current|chief complaint|history of present illness|hpi|exam|medications|allergies)\s*:?\s*$',re.I)


def clean_term(value):
    if not isinstance(value,str) or len(value)>64 or not all(c.isprintable() for c in value):
        return ''
    word=' '.join(value.split())
    if len(word)<2 or len(word.split())>8 or not re.fullmatch(r"[\w][\w /'’+.-]*",word) or not any(c.isalpha() for c in word):
        return ''
    return word


def _literal(value):
    return r'\s+'.join(re.escape(t) for t in value.split())


def _pattern(rule):
    parts=[]
    seen_required=False
    for item in rule['pattern'] or [{'LOWER':rule['literal']}]:
        lower=item['LOWER'];options=[lower] if isinstance(lower,str) else lower['IN']
        # Each token starts on a lexical boundary. Apostrophe clitics may abut the previous word.
        term='(?:'+'|'.join(_literal(x) for x in sorted(options,key=len,reverse=True))+')'
        if seen_required:term=(r'\s*' if all(x.startswith(("'", "n't")) for x in options) else r'\s+')+term
        if item.get('OP')=='?':
            if not seen_required:term+=r'\s+'
            term='(?:'+term+')?'
        else:seen_required=True
        parts.append(term)
    return re.compile(r'(?<!\w)'+''.join(parts)+r'(?!\w)',re.I)


_PACK = json.loads(RULES_JSON)['context_rules']
_RULES = tuple((_pattern(r), LABELS[r['category']], r['direction'], r['literal']) for r in _PACK)
# BALM overrides for documentation vs diagnosis. Several upstream negatives are
# investigation orders ("evaluate for"), not documented absence. Suppress false
# negations from stability / contrast. Do not silently label these as positive.
_OVERRIDES = (
    # A non-denial is not a diagnosis. Suppress both triggers, not later qualifiers.
    (r"\b(?:(?:does|did|do|can)\s+not|cannot|(?:doesn|didn|don|can)['’]t|not)\s+deny(?:ing)?\b",'neutral','FORWARD'),
    (r'\b(?:is |was |seems )?unlikely\b','possible','BACKWARD'),
    (r"\b(?:can(?:not|['’]t| not)|could not|unable to|did not)\s+(?:exclude|rule out)\b", 'possible','FORWARD'),
    (r"\b(?:can(?:not|['’]t| not)|could not|has not|not)\s+(?:be |been )?(?:excluded|ruled out)\b",'possible','BACKWARD'),
    (r'\b(?:evaluate for|evaluation for|tested? for|test for|checked for|to exclude|concern for|suspect(?:ed)?|question of|probable|differential includes)\b','possible','FORWARD'),
    (r'\b(?:not only|no (?:significant )?(?:change|increase|worsening|improvement|progression) in|no longer taking|history of present illness)\b','neutral','FORWARD'),
    (r'\b(?:risk (?:for|of)|at risk (?:for|of)|in case of|if|watch for|monitor for)\b','hypothetical','FORWARD'),
    (r'\b(?:previously (?:diagnosed|treated)(?: with| for)?|prior history of|remote history of|past medical history|PMH|previous|previously|resolved)\b','historical','FORWARD'),
    (r'\b(?:(?:now |has |is |was )?resolved|in remission)\b','historical','BACKWARD'),
    (r'\b(?:family (?:history|hx)(?: of)?|FHx|maternal|paternal)\b','family','FORWARD'),
    (r'\b(?:in|affecting) (?:her |his |the |their |my )?(?:mother|father|brother|sister|family|parents|grandmother|grandfather)\b','family','BACKWARD'),
    (r'\b(?:(?:is |was |has been )?(?:ruled out|absent|excluded)|not seen|not present)\b','negated','BACKWARD'),
    (r'\b(?:negative for|no evidence of|no signs of|no history of|denies|without evidence of)\b','negated','FORWARD'),
)
_LOCAL=tuple((re.compile(p,re.I),c,d,'local') for p,c,d in _OVERRIDES)


def _marks(left,right,section=''):
    hits=[]
    if section: hits.append((section,'section heading'))
    for direction,text in [('FORWARD',left[-160:]),('BACKWARD',right[:98])]:
        candidates=[];stops={}
        for regex,category,d,rule in _LOCAL+_RULES:
            if d not in (direction,'TERMINATE'):continue
            for m in regex.finditer(text):
                if d=='TERMINATE':
                    if direction=='FORWARD':stops[category]=max(stops.get(category,-1),m.end())
                    else:stops[category]=min(stops.get(category,len(text)+1),m.start())
                    continue
                gap=text[m.end():] if d=='FORWARD' else text[:m.start()]
                if len(gap.split())>(9 if d=='FORWARD' else 3):continue
                if direction=='BACKWARD' and re.search(r'\b(and|or|with|for)\b|,',gap,re.I):continue
                if category=='family' and re.search(r'\b(?:patient|pt|person)\b',gap,re.I):continue
                if rule=='return' and not re.search(r'\b(?:if|should|for)\b',gap,re.I):continue
                candidates.append((m.start(),m.end(),category,m[0],rule=='local'))
        used=[]
        for a,b,category,cue,local in sorted(candidates,key=lambda x:(not x[4],x[0]-x[1],x[0])):
            if any(a<end and b>start for start,end in used):continue
            if direction=='FORWARD' and a<stops.get(category,-1):continue
            if direction=='BACKWARD' and b>stops.get(category,len(text)+1):continue
            used.append((a,b))
            if category!='neutral':hits.append((category,cue))
    flags=[flag for flag in PRIORITY if any(k==flag for k,_ in hits)]
    cues=list(dict.fromkeys(word for _,word in hits))[:5]
    return flags,cues


def mentions(text,term):
    """Slices, not HTML or UTF-16 offsets. Preserve exact source spelling."""
    pattern=re.compile(r'(?<!\w)'+_literal(term)+r'(?!\w)',re.I)
    section=''
    for line in text.splitlines():
        if _HEADERS.match(line.strip()):continue
        header=_SECTIONS.fullmatch(line.strip())
        if header:
            title=header[1].lower(); section=('family' if title.startswith(('family','fhx')) else 'historical' if title.startswith(('past','pmh')) else '')
            continue
        if not pattern.search(line):continue
        for chunk in _SPLIT.split(line):
            for m in pattern.finditer(chunk):
                left=chunk[:m.start()];right=chunk[m.end():]
                flags,cues=_marks(left,right,section)
                yield {'before':left[-175:],'match':m[0],'after':right[:150],
                       'cut_left':len(left)>175,'cut_right':len(right)>150,
                       'label':flags[0] if flags else 'unmarked','flags':flags,'cues':cues}


def collect(cp,term):
    records=[r for r in cp.records if r.card in CARDS and not r.ai]
    dated=sorted((r for r in records if r.date),key=lambda r:r.date,reverse=True)
    ordered=dated+[r for r in records if not r.date];hits=[];used=total=scanned=0;counts=Counter();partial=False
    # Only the displayed cohort is analyzed. Never return a second source ID,
    # a stable hash of text, or a relationship spanning separate requests.
    doc_ids = {}
    local_rows = []
    for r in ordered:
        if used+len(r.text)>SCAN_LIMIT or total>=HIT_LIMIT:
            partial=True;break
        used+=len(r.text);scanned+=1
        if len(r.text)>=120000:partial=True
        for item in mentions(r.text,term):
            total+=1;counts[item['label']]+=1
            if len(hits)<MAX_HITS:
                doc = str(doc_ids.setdefault(r.ref,len(doc_ids))) if r.ref else ''
                local_rows.append(dict(item,doc=doc))
                hits.append({**item,'date':r.date,'kind':r.kind,'title':r.title,'href':r.href,'card':r.card})
            if total>=HIT_LIMIT:partial=True;break
    return {'mentions':hits,'echo':echo.analyze(local_rows),'counts':dict(counts),'total':total,'scanned':scanned,
            'limited':partial or total>len(hits),'partial':partial,
            'coverage':[c for c in cp.searched() if c['card'] in CARDS]}


# Bounded second veto for common high-impact clinical terms. No free-form entity
# extraction: other terms remain available through the explicit trace lookup.
_TARGETS=re.compile(r'\b(?:asthma|diabetes|hypertension|anemia|anaemia|cancer|malignancy|pneumonia|migraine|stroke|seizures?|epilepsy|embolism|thrombosis|infection|fracture|arthritis|glaucoma|depression|heart failure|kidney disease|multiple sclerosis|atrial fibrillation|heart disease|dementia|melanoma|lymphoma|leukemia|allergy|allergies|neuropathy|lupus|heart attack|multiple myeloma|cardiomyopathy|sleep apnea|arrhythmia|pneumothorax|osteoporosis|hypothyroidism|hyperthyroidism|hepatitis|endometriosis|cirrhosis)\b',re.I)


def preserved(sentence,cited):
    notes=[e for e in cited if e.record.card in CARDS and not e.record.ai]
    return preserves_text(sentence, [e.text for e in notes])


def preserves_text(sentence, texts):
    if not texts:return True
    for term in {m[0].lower() for m in _TARGETS.finditer(sentence)}:
        source=[set(v['flags']) for text in texts for v in mentions(text,term)]
        if not source:continue
        for claim in mentions(sentence,term):
            have=set(claim['flags'])
            # A different date's affirmative mention must not cancel a qualifier.
            # Mixed evidence requires the writer to cite each statement separately.
            if have not in source or (not have and any(source)):
                return False
    return True
