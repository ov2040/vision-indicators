"""سحب ملفات الجهات الدولية واستخراج صف عُمان — تشغيل يدوي للمطابقة (لا يغيّر البيانات)."""
import csv, io, json, sys, urllib.request
import openpyxl

SOURCES = json.load(open('config/intl_files.json', encoding='utf-8'))

def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (ov2040 data check)'})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()

def short(v):
    return None if v is None else (round(v, 4) if isinstance(v, float) else str(v)[:60])

for s in SOURCES:
    print(f"\n===== {s['key']} | {s['url']}")
    try:
        raw = get(s['url'])
    except Exception as e:
        print('  تعذر التنزيل:', e); continue
    print('  الحجم:', len(raw))
    if s['url'].lower().endswith('.csv'):
        rows = list(csv.reader(io.StringIO(raw.decode('utf-8-sig', 'replace'))))
        head = rows[0]
        for r in rows[1:]:
            if any(x in ('OMN', 'Oman') for x in r[:4]):
                pairs = [(h, v) for h, v in zip(head, r) if v and any(k in h for k in s.get('cols', ['']))]
                print('  عُمان:', json.dumps(pairs, ensure_ascii=False)[:6000])
        continue
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    for ws in wb.worksheets:
        rows = [r for r in ws.iter_rows(max_col=120, values_only=True)]
        hits = [i for i, r in enumerate(rows) if any(isinstance(c, str) and (c.strip().lower() == 'oman' or c.strip() == 'OMN') for c in r)]
        if not hits:
            loose = [i for i, r in enumerate(rows) if any(isinstance(c, str) and 'oman' in c.lower() for c in r)]
            print(f'  -- ورقة بلا تطابق تام: {ws.title} ({len(rows)} صف) — تطابق جزئي: {[x+1 for x in loose][:5]}')
            for i in range(min(4, len(rows))): print(f'     صف {i+1}:', json.dumps([short(c) for c in rows[i]][:40], ensure_ascii=False)[:1500])
            continue
        print(f'  -- ورقة: {ws.title} ({len(rows)} صف) — صفوف عُمان: {[h+1 for h in hits][:5]}')
        for i in range(min(int(s.get('head_rows', 3)), len(rows))):
            print(f'     رأس {i+1}:', json.dumps([short(c) for c in rows[i]], ensure_ascii=False)[:3000])
        for h in hits[:int(s.get('max_hits', 3))]:
            print(f'     عُمان {h+1}:', json.dumps([short(c) for c in rows[h]], ensure_ascii=False)[:3000])
