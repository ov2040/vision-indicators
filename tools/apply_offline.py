#!/usr/bin/env python3
"""Validate an authorised Excel change request against the latest dataset.
No deletion, no metadata overwrite, exact per-reading optimistic concurrency.
"""
import argparse, datetime as dt, json, math, pathlib, re
from offline_excel import signature

def apply(ds, patch, today=None):
    today=today or dt.datetime.now(dt.timezone(dt.timedelta(hours=4))).date()
    if patch.get('schema')!='OV2040-OFFLINE-1' or not re.fullmatch(r'[a-f0-9]{64}',str(patch.get('base',{}).get('sha256',''))):
        raise ValueError('Invalid offline request format')
    changes=patch.get('changes')
    if not isinstance(changes,list) or not 1<=len(changes)<=300: raise ValueError('Expected 1–300 change rows')
    inds={i['code']:i for i in ds['indicators']}
    reads={(r[0],r[1]):r for r in ds['readings']}
    if len(reads)!=len(ds['readings']): raise ValueError('Duplicate readings in production dataset')
    seen=set();applied=[]
    def num(v):return type(v) in (int,float) and math.isfinite(v)
    def text(v):return isinstance(v,str) and 0<len(v.strip())<=3000
    for ch in changes:
        c,y=ch.get('code'),ch.get('year'); k=(c,y);i=inds.get(c)
        if not i or type(y)!=int or not 2007<=y<=min(2040,today.year) or k in seen:raise ValueError(f'Invalid or duplicate key {k}')
        seen.add(k)
        if i.get('active')=='لا' or i.get('dup') or any(x.get('parent')==c for x in inds.values()) or signature(i)!=ch.get('signature'):
            raise ValueError(f'Indicator definition/status changed: {k}; obtain a new workbook')
        before,after=ch.get('before'),ch.get('after')
        if before is not None and (not isinstance(before,list) or len(before)!=9 or tuple(before[:2])!=k):raise ValueError(f'Invalid baseline {k}')
        if not isinstance(after,list) or len(after)!=9 or tuple(after[:2])!=k:raise ValueError(f'Invalid reading {k}')
        v,r,src,kind,brk,rel,note=after[2:]
        if (v is not None and not num(v)) or (r is not None and (not num(r) or r<1 or int(r)!=r)) or (v is None and r is None):raise ValueError(f'Invalid numeric value/rank {k}')
        if not text(src) or kind not in ('فعلية','تقديرية','أولية') or brk not in (None,'نعم') or rel not in ('عالية','متوسطة','منخفضة','غير مقيّمة') or (note is not None and not text(note)):raise ValueError(f'Invalid source/metadata {k}')
        date=dt.date.fromisoformat(ch['date'])
        if not dt.date(2020,1,1)<=date<=today:raise ValueError(f'Invalid entry date {k}')
        if before and any(before[j] is not None and after[j] is None for j in (2,3)):raise ValueError(f'Deletion not allowed {k}')
        current=reads.get(k)
        if current==after:continue # idempotent replay
        if current!=before:raise ValueError(f'Conflict on {k}: published reading changed; no data written')
        reads[k]=after;applied.append(ch)
    if not applied:return ds,0
    # Preserve all fields, cards, notes, paths and existing institution revision records.
    out={**ds,'readings':sorted(reads.values(),key=lambda r:(r[0],r[1])),'meta':{**ds.get('meta',{}),'built':today.isoformat()}}
    out['meta']['last_offline_sync']={'date':today.isoformat(),'count':len(applied),'base':patch['base']['sha256']}
    return out,len(applied)

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--dataset',required=True);ap.add_argument('--patch',required=True);ap.add_argument('--out',required=True);a=ap.parse_args()
    ds=json.loads(pathlib.Path(a.dataset).read_text(encoding='utf8'));patch=json.loads(pathlib.Path(a.patch).read_text(encoding='utf8'))
    out,n=apply(ds,patch)
    if n:pathlib.Path(a.out).write_text(json.dumps(out,ensure_ascii=False,indent=None)+'\n',encoding='utf8')
    print(f'{n} offline changes applied (no deletions)')
