"""Lossless property-row import and conservative research prioritization.

Workbook cells are observations supplied by the agent, not verified unit inventory.
No formula is evaluated and no website or workbook relationship is fetched.
"""
import hashlib
import json
import posixpath
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

REGISTRY_PATH = Path(__file__).resolve().parents[1]/'data/property-registry.json'
# Reviewed leasing URLs keyed by property ID and the original workbook URL.
WEBSITE_CORRECTIONS = {
    ('prop_d20a38afb866d80959ed', 'https://www.63elake.com/'): 'https://63elake.com/',
}
MAIN='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NS={'m':MAIN}
HEADERS={'name':'Property Name','location_label':'Neighborhood','website':'Website','address':'Google Address','maps':'Google Maps Link'}


def normalized(value):
    return re.sub(r'[^\w]', '', unicodedata.normalize('NFKC',value or '').casefold())


def safe_url(value):
    if not isinstance(value,str) or not value.strip(): return None
    value=value.strip()
    if re.search(r'[\x00-\x20\x7f\\]',value): return None
    try:
        p=urlsplit(value)
        if p.scheme.lower() not in ('https','http') or not p.hostname or p.username is not None or p.password is not None: return None
        p.port  # Reject malformed port values.
        if any(k.casefold() in ('token','access_token','session','sessionid','auth','api_key') for k,_ in parse_qsl(p.query,keep_blank_values=True)): return None
        return value
    except ValueError:
        return None


def canonical_url(value):
    if not safe_url(value): return None
    p=urlsplit(value.strip())
    query=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True)
           if not k.casefold().startswith('utm_') and k.casefold() not in ('gclid','fbclid','msclkid')]
    return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path or '/',urlencode(query),p.fragment))


def _xml(z,path):
    raw=z.read(path)
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Workbook XML contains an unsupported document declaration.')
    return ET.fromstring(raw)


def _target(base,target):
    path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(base),target))
    if path.startswith('../') or path in ('..','.'):
        raise ValueError('Workbook contains an invalid internal relationship.')
    return path


def _relationships(z,base):
    relpath=posixpath.join(posixpath.dirname(base),'_rels',posixpath.basename(base)+'.rels')
    if relpath not in z.namelist(): return {}
    return {x.attrib['Id']:dict(x.attrib) for x in _xml(z,relpath)}


def _cell(c,strings):
    value=c.find('m:v',NS)
    text=value.text if value is not None else None
    kind=c.attrib.get('t')
    if kind=='s' and text is not None: text=strings[int(text)]
    elif kind=='inlineStr':
        text=''.join(t.text or '' for t in c.findall('.//m:t',NS))
    formula=c.find('m:f',NS)
    return {'value':text,'type':kind,'formula':formula.text if formula is not None else None}


def _literal_formula_url(formula):
    # Read a literal HYPERLINK target only. Never execute spreadsheet formulas.
    m=re.fullmatch(r'=?\s*HYPERLINK\(\s*"((?:[^"]|"")*)"\s*[,;].*\)\s*',formula or '',re.I|re.S)
    return m[1].replace('""','"') if m else None


def _link(c,hyperlink):
    text=c['value'] if c else None
    sources=[text,hyperlink,_literal_formula_url(c['formula']) if c else None]
    urls=list(dict.fromkeys(x.strip() for x in sources if safe_url(x)))
    canonical={canonical_url(u) for u in urls}
    return (urls[0] if len(canonical)==1 else None), urls, len(canonical)>1


def import_workbook(source):
    source=Path(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    properties=[]; sheets=[]; headers_seen={}; duplicates={}
    with ZipFile(source) as z:
        if sum(x.file_size for x in z.infolist())>64*1024*1024 or any(x.file_size>16*1024*1024 for x in z.infolist()):
            raise ValueError('Workbook exceeds the supported uncompressed size.')
        strings=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            strings=[''.join(t.text or '' for t in si.findall('.//m:t',NS)) for si in _xml(z,'xl/sharedStrings.xml')]
        workbook='xl/workbook.xml'
        rels=_relationships(z,workbook)
        for sheet in _xml(z,workbook).find('m:sheets',NS):
            sheet_name=sheet.attrib['name']
            relation=rels[sheet.attrib['{'+REL+'}id']]
            if relation.get('TargetMode')=='External': raise ValueError('External worksheets are unsupported.')
            path=_target(workbook,relation['Target'])
            root=_xml(z,path)
            sheet_rels=_relationships(z,path)
            links={}
            for h in root.findall('m:hyperlinks/m:hyperlink',NS):
                r=sheet_rels.get(h.attrib.get('{'+REL+'}id'),{})
                if r.get('TargetMode')=='External':
                    ref=h.attrib['ref']
                    if ':' in ref: raise ValueError('Range hyperlinks require an explicit column mapping.')
                    links[ref]=r.get('Target')
            rows=[]
            for row in root.findall('m:sheetData/m:row',NS):
                cells={re.sub(r'\d','',c.attrib['r']):_cell(c,strings) for c in row.findall('m:c',NS)}
                if any(c['value'] is not None or c['formula'] or links.get(f'{col}{row.attrib["r"]}') for col,c in cells.items()):
                    rows.append((int(row.attrib['r']),cells))
            if not rows: continue
            header_row,header=rows[0]
            columns={key:next((col for col,c in header.items() if normalized(c['value'])==normalized(label)),None) for key,label in HEADERS.items()}
            if not columns['name'] or not columns['website']:
                raise ValueError(f'Worksheet {sheet_name!r} needs a Property Name and Website header. No rows were silently skipped.')
            headers_seen[sheet_name]={col:c['value'] for col,c in header.items()}
            sheets.append({'name':sheet_name,'header_row':header_row,'data_rows':len(rows)-1})
            for row_number,cells in rows[1:]:
                flags=[]
                def cell(key): return cells.get(columns.get(key))
                def value(key):
                    c=cell(key)
                    return c['value'].strip() if c and isinstance(c['value'],str) and c['value'].strip() else None
                def hyperlink(key): return links.get(f'{columns.get(key)}{row_number}')
                name=value('name'); label=value('location_label'); address=value('address')
                website,website_candidates,conflict=_link(cell('website'),hyperlink('website'))
                maps,map_candidates,map_conflict=_link(cell('maps'),hyperlink('maps'))
                if not name: flags.append('missing_property_name')
                if not label: flags.append('missing_location_label')
                if not address: flags.append('missing_address')
                if conflict: flags.append('conflicting_website_links')
                if not website:
                    flags.append('website_discovery_needed' if not value('website') and not website_candidates else 'website_review_needed')
                if not maps: flags.append('maps_link_missing_or_invalid')
                if map_conflict: flags.append('conflicting_maps_links')
                if any(c['formula'] for c in cells.values()): flags.append('formula_preserved_not_evaluated')
                city=state=None
                if address:
                    match=re.search(r',\s*([^,]+),\s*([A-Z]{2})\s+\d{5}(?:-\d{4})?(?:,|$)',address,re.I)
                    if match: city=match[1].strip();state=match[2].upper()
                identity=normalized(name)+'|'+(normalized(address) or canonical_url(website) or normalized(label))
                base='prop_'+hashlib.sha256(identity.encode()).hexdigest()[:20]
                ordinal=duplicates.get(base,0)+1;duplicates[base]=ordinal
                pid=base if ordinal==1 else f'{base}_{ordinal}'
                corrected_website = WEBSITE_CORRECTIONS.get((pid, canonical_url(website)))
                if corrected_website:
                    website = corrected_website
                    website_candidates = [website]
                properties.append({
                    'id':pid,'name':name,'location_label':label,'city_from_address':city,'state_from_address':state,'address':address,
                    'website_url':website,'website_canonical':canonical_url(website),'website_candidates':website_candidates,
                    'maps_url':maps,'status':'unverified_property','inventory_status':'not_inspected',
                    'flags':flags,'duplicate_group':base,
                    'source':{'sheet':sheet_name,'row':row_number,'cells':cells,
                              'hyperlinks':{col:links[f'{col}{row_number}'] for col in cells if f'{col}{row_number}' in links}},
                })
    if not properties: raise ValueError('No property rows found.')
    labels=Counter(p['location_label'] for p in properties if p['location_label'])
    report={
        'source_row_count':sum(s['data_rows'] for s in sheets),'imported_property_records':len(properties),
        'location_label_count':len(labels),'location_counts':dict(sorted(labels.items())),
        'missing_website_cells':sum(not (p['source']['cells'].get(next((col for col,label in headers_seen[p['source']['sheet']].items() if normalized(label)==normalized('Website')),None),{}).get('value')) for p in properties),
        'usable_website_count':sum(bool(p['website_url']) for p in properties),
        'website_discovery_needed':sum('website_discovery_needed' in p['flags'] for p in properties),
        'website_review_needed':sum('website_review_needed' in p['flags'] for p in properties),
        'missing_location_labels':sum(not p['location_label'] for p in properties),
        'missing_addresses':sum(not p['address'] for p in properties),
        'duplicate_identity_groups':sum(n>1 for n in duplicates.values()),
        'formula_rows':sum('formula_preserved_not_evaluated' in p['flags'] for p in properties),
        'flags':dict(sorted(Counter(flag for p in properties for flag in p['flags']).items())),
        'limitations':['All rows are property records, not individual units.','Spreadsheet labels may be neighborhoods or municipalities.','Property identity, site ownership, inventory, pricing, and availability have not been verified online.','Duplicate source rows are retained with stable identity groups; shared websites do not merge properties.'],
    }
    assert report['source_row_count']==len(properties)
    return {'schema_version':'1.0.0','kind':'property_registry','imported_at':datetime.now(timezone.utc).isoformat(),
            'source':{'filename':source.name,'sha256':digest,'sheets':sheets,'headers':headers_seen},'report':report,'properties':properties}


def write_registry(registry,out=REGISTRY_PATH):
    out=Path(out);out.parent.mkdir(parents=True,exist_ok=True)
    temporary=out.with_suffix('.tmp')
    temporary.write_text(json.dumps(registry,indent=2,ensure_ascii=False)+'\n')
    temporary.replace(out)


@lru_cache(maxsize=2)
def _load(path,mtime,size):
    d=json.loads(Path(path).read_text())
    if d.get('kind')!='property_registry' or d.get('schema_version')!='1.0.0': raise ValueError('Unsupported property registry.')
    if len(d['properties'])!=d['report']['imported_property_records']: raise ValueError('Property registry count mismatch.')
    if len({p['id'] for p in d['properties']})!=len(d['properties']): raise ValueError('Property registry has duplicate IDs.')
    return d


def load_registry(path=REGISTRY_PATH):
    p=Path(path);stat=p.stat()
    return _load(str(p),stat.st_mtime_ns,stat.st_size)


def property_queue(registry,focus=(),offset=0,limit=12):
    wanted={normalized(s) for s in focus if normalized(s)}
    def location_keys(p):
        # Match on neighborhood / municipality labels only — never city_from_address.
        # Using city would treat focus "Chicago" (or collisions) as every building in town.
        label=p.get('location_label') or ''
        parts=[label,*label.split('/')] if label else []
        return {normalized(x) for x in parts if x and x.strip()}
    def priority(p):
        if not wanted: return 'research_queue'
        if location_keys(p)&wanted: return 'focus_location'
        if not p['location_label']: return 'location_needs_review'
        return 'other_location'
    order={'focus_location':0,'location_needs_review':1,'other_location':2,'research_queue':0}
    # Missing websites don't reduce location priority. Discovery is an independent task.
    rows=sorted(registry['properties'],key=lambda p:(order[priority(p)],normalized(p['name']),p['id']))
    counts=Counter(priority(p) for p in rows)
    items=[]
    for p in rows[offset:offset+limit]:
        items.append({k:p[k] for k in ['id','name','location_label','city_from_address','state_from_address','address','website_url','website_candidates','maps_url','status','inventory_status','flags']}|{
            'priority':priority(p),'source_sheet':p['source']['sheet'],'source_row':p['source']['row'],
            'lat':p.get('lat'),'lng':p.get('lng'),
            'next_action':'verify_site_identity_and_inspect_inventory' if p['website_url'] else ('reconcile_website_candidates' if p['website_candidates'] else 'verify_identity_and_find_website'),
        })
    return {'total_retained':len(rows),'focus_count':counts['focus_location'],'unknown_location_count':counts['location_needs_review'],
            'other_location_count':counts['other_location'],'unmatched_focus_labels':[s for s in focus if not any(normalized(s) in location_keys(p) for p in rows)],
            'excluded_count':0,'offset':offset,'limit':limit,'next_offset':offset+limit if offset+limit<len(rows) else None,
            'properties':items,'notes':['Location labels prioritize research; no property is excluded by this queue.','Missing sites remain discovery tasks. These are buildings to research, not verified available units.']}
