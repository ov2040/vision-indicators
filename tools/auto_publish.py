#!/usr/bin/env python3
"""النشر التلقائي للقراءات الدولية الجديدة من مصدر الجهة المُصدِرة.

القاعدة:
  يُنشر تلقائياً: قراءة سنة جديدة (بعد آخر سنة في التطبيق) من واجهة بيانات الجهة أو ملفها الرسمي، إذا نجحت الفحوص.
  يبقى باعتماد المسؤول: تعديل سنة سابقة، أو قفزة غير معتادة، أو اختلاف مقياس/منهجية، أو ترتيب غير منطقي.

الإشعار بعد النشر: python tools/auto_publish.py --notify /tmp/auto.json
"""
import csv, datetime, io, json, os, re, sys, urllib.error, urllib.parse, urllib.request

YEAR = re.compile(r'(?<!\d)20\d\d(?!\d)')
LABEL_AUTO = 'نُشر تلقائياً'


# ---------------------------------------------------------------- الفحوص
def jump_limit(series):
    """أكبر تغير سنوي مقبول: مرة ونصف أكبر تغير في آخر عشر سنوات، ولا يقل عن 2% من آخر قيمة."""
    ys = sorted(series)[-11:]
    if len(ys) < 3: return None
    steps = [abs(series[b] - series[a]) / (b - a) for a, b in zip(ys, ys[1:])]
    return max(1.5 * max(steps), 0.02 * abs(series[ys[-1]]))


def split(props, have, series, today, page=False):
    """يقسم المقترحات إلى (تلقائي، باعتماد). كل مقترح محجوز يحمل سببه في hold."""
    app = {y: float(r[2]) for y, r in have.items() if r[2] is not None}
    if not app: return [], props
    last = max(app)
    issuer = {y: float(v[0]) for y, v in series.items()}
    # السلسلة المرجعية: سلسلة الجهة نفسها إن كانت كاملة، وإلا قراءات التطبيق
    old_issuer = {y: v for y, v in issuer.items() if y <= last}
    ref = old_issuer if len(old_issuer) >= 3 else app
    lim = jump_limit(ref)
    auto, held, blocked = [], [], None
    if lim is None: blocked = 'السلسلة أقصر من أن تُفحص'
    elif last in issuer and abs(issuer[last] - app[last]) > lim:
        blocked = f'قيمة {last} عند الجهة تختلف كثيراً عن التطبيق: قد تكون المنهجية أو المقياس تغيّرا'
    prev_y, prev = max(ref), ref[max(ref)]
    for p in sorted(props, key=lambda p: p['year']):
        if p.get('old') is not None or p['year'] <= last:
            held.append(p); continue
        why = blocked
        if not why and page: why = 'قيمة مقروءة من صفحة الجهة، لا من ملف بيانات'
        if not why and p['year'] > today.year + 1: why = 'السنة غير منطقية'
        if not why and p.get('r') is not None and not 1 <= p['r'] <= 250: why = 'الترتيب غير منطقي'
        if not why and abs(p['v'] - prev) > lim * max(1, p['year'] - prev_y):
            why = f"قفزة غير معتادة: من {prev:g} إلى {p['v']:g}"
        if why:
            blocked = why; held.append({**p, 'hold': why})
        else:
            auto.append(p); prev_y, prev = p['year'], p['v']
    return auto, held


def shift_due(ind, today, step):
    """بعد نشر الإصدار: ينقل موعد الإصدار القادم بمقدار الدورية."""
    due = str(ind.get('rel_due') or '')
    if not re.fullmatch(r'\d{4}-\d{2}(-\d{2})?', due): return
    if datetime.date.fromisoformat((due + '-01')[:10]) > today + datetime.timedelta(days=75): return
    ind['rel_due'] = f'{int(due[:4]) + step}{due[4:]}'
    if ind.get('rel_next'):
        ind['rel_next'] = YEAR.sub(lambda m: str(int(m.group()) + step), ind['rel_next']).replace('(معلن)', '(متوقع)')


def publish(ds, code, props, src, url, today, step=1):
    ind = next(i for i in ds['indicators'] if i['code'] == code)
    prev = sorted((r for r in ds['readings'] if r[0] == code and r[2] is not None), key=lambda r: r[1])[-1]
    done = []
    for p in props:
        ds['readings'] = [r for r in ds['readings'] if not (r[0] == code and r[1] == p['year'])]
        ds['readings'].append([code, p['year'], p['v'], p['r'], f'{src}: {url}'[:400], 'فعلية', None, 'عالية',
                               f'نُشرت تلقائياً من مصدر الجهة ({today.isoformat()}).'])
        done.append({'code': code, 'name': ind['name'], 'unit': ind.get('unit'), 'dir': ind.get('dir'), 'dup': ind.get('dup'),
                     'year': p['year'], 'v': p['v'], 'r': p['r'], 'prev_year': prev[1], 'prev': prev[2], 'prev_r': prev[3],
                     'src': src, 'url': url})
        prev = ds['readings'][-1]
    ds['readings'].sort(key=lambda r: (str(r[0]), r[1]))
    shift_due(ind, today, step)
    return done


# ---------------------------------------------------------------- ملفات الجهات
def download(url):
    """محتوى الملف، أو None إن لم يصدر بعد (404)."""
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (ov2040 data check)'})
    try:
        with urllib.request.urlopen(req, timeout=180) as r: return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 404, 410): return None
        raise


def raw_sheets(raw):
    """قارئ احتياطي لملفات إكسل التي لا تتعرف عليها المكتبة (مثل ملف الشفافية الدولية): يقرأ جداولها مباشرة."""
    import zipfile, xml.etree.ElementTree as ET
    z = zipfile.ZipFile(io.BytesIO(raw)); names = z.namelist()
    text = lambda e: ''.join(t.text or '' for t in e.iter() if t.tag.endswith('}t'))
    shared = [text(e) for e in ET.fromstring(z.read('xl/sharedStrings.xml')).iterfind('{*}si')] if 'xl/sharedStrings.xml' in names else []
    out = {}
    for n in sorted(x for x in names if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', x)):
        rows = []
        for r in (e for e in ET.fromstring(z.read(n)).iter() if e.tag.endswith('}row')):
            row = {}
            for k, c in enumerate(e for e in r if e.tag.endswith('}c')):
                ref = re.match(r'[A-Z]+', c.get('r') or ''); col = k
                if ref:
                    col = 0
                    for ch in ref.group(): col = col * 26 + ord(ch) - 64
                    col -= 1
                v = next((e.text for e in c if e.tag.endswith('}v')), None); t = c.get('t')
                if t == 's' and v is not None: v = shared[int(v)]
                elif t == 'inlineStr': v = text(c)
                elif t in (None, 'n') and v not in (None, ''): v = float(v)
                if v not in (None, '') and col < 400: row[col] = v
            rows.append([row.get(k) for k in range(max(row) + 1)] if row else [])
        out[n] = rows
    return out


def sheets(raw):
    if raw[:2] != b'PK': return {}              # صفحة خطأ بدل ملف
    from python_calamine import CalamineWorkbook
    try: wb = CalamineWorkbook.from_filelike(io.BytesIO(raw))
    except Exception: return raw_sheets(raw)
    return {n: [[None if c == '' else c for c in r] for r in wb.get_sheet_by_name(n).to_python(skip_empty_area=False)] for n in wb.sheet_names}


norm = lambda s, y: re.sub(r'\s+', ' ', str(s).replace(str(y), '{y}').replace(str(y - 1), '{y-1}')).strip().lower()


def num(c):
    if isinstance(c, (int, float)) and not isinstance(c, bool): return float(c)
    m = re.fullmatch(r'\s*=?\s*(-?\d+(?:\.\d+)?)\s*=?\s*', str(c or ''))
    return float(m.group(1)) if m else None


is_oman = lambda r: any(isinstance(c, str) and c.strip().lower() in ('oman', 'omn') for c in r)
is_txt = lambda c: isinstance(c, str) and c.strip() and num(c) is None


def oman_cells(raw, y):
    """كل خلية رقمية في صفوف عُمان، معرّفة بـ(الورقة، وصف الصف، رأس العمود)، ومعها قيم العمود كله لحساب الترتيب."""
    out = {}
    for title, rows in sheets(raw).items():
        hit = [k for k, r in enumerate(rows) if is_oman(r)]
        if not hit: continue
        # صف الرؤوس: أكثر صف فيه نصوص أو سنوات ضمن أول 20 صفاً
        top = range(min(hit[0], 20))
        if not top: continue
        h = max(top, key=lambda k: (sum(1 for c in rows[k] if is_txt(c) or num(c) in (y, y - 1)), -k))
        for k in hit:
            # في الجداول ذات الصف الواحد لكل دولة لا حاجة لوصف الصف؛ وإلا فالوصف هو اسم المؤشر ورمزه
            sig = () if len(hit) == 1 else tuple(norm(c, y) for c in rows[k] if is_txt(c))
            for j, c in enumerate(rows[k]):
                v, name = num(c), rows[h][j] if j < len(rows[h]) else None
                if v is None or name is None: continue
                col = [num(r[j]) for r in rows[h + 1:] if j < len(r)] if len(hit) == 1 else None
                out.setdefault((norm(title, y), sig, norm(name, y)), []).append((v, col))
    return out


def edition_series(m, data, get=download):
    """إصدار سنوي في ملف إكسل. يتعلّم موضع القيمة والترتيب من الإصدار المعروف (المطابق لقراءة التطبيق)،
    ثم يقرأ الموضع نفسه من الإصدار الجديد. لا تُعاد قيمة إلا إن كان الموضع غير ملتبس."""
    y0, row = data.last(m['code'])
    m.pop('rank_note', None)
    for gap in m.get('gaps') or [int(m.get('step', 1))]:
        y1 = y0 + gap; url = m['url'].format(y=y1)
        if m.get('link'):                       # رابط الملف يتغير: يُقرأ من صفحة تنزيلات الإصدار
            page = get(url); hit = re.search(m['link'], (page or b'').decode('utf-8', 'replace'))
            if not hit: raw = None; continue
            url = urllib.parse.urljoin(url, hit.group(1))
        raw = get(url)
        if raw is not None and raw[:2] == b'PK': break
    if raw is None or raw[:2] != b'PK': print(f"    لم يصدر بعد: {url}"); return {}, url
    c1, dec = oman_cells(raw, y1), int(m.get('dec', 1))
    raw0 = get(m.get('prev_file') or m['url'].format(y=y0)) if not m.get('link') or m.get('prev_file') else None
    if raw0 is not None and raw0[:2] == b'PK':
        c0 = oman_cells(raw0, y0); to = lambda k: k
    else:                                       # الإصدار السابق غير متاح: المعايرة من عمود السنة السابقة داخل الملف الجديد
        c0 = {k: v for k, v in c1.items() if '{y-1}' in k[2]}; to = lambda k: (k[0], k[1], k[2].replace('{y-1}', '{y}'))

    def read(known, d, near=None):            # near: الترتيب يُبحث عنه في صف القيمة نفسه فقط
        tol = 0.06 if d else 0.001
        keys = [k for k, vs in c0.items() if len(vs) == 1 and abs(vs[0][0] - float(known)) <= tol and (near is None or k[:2] in near)]
        vals = {round(v, d) for k in keys for v, _ in c1.get(to(k), ())}
        if len(vals) != 1:
            raise RuntimeError(f'موضع القيمة ملتبس أو تغيّر شكل الملف (مطابقات المعايرة {[k[2][:40] for k in keys][:4]}، قيم {sorted(vals)[:6]}، رؤوس {[k[2][:25] for k in c1][:12]})')
        return vals.pop(), keys

    above = lambda cell: 1 + sum(1 for x in cell[1] if x is not None and x > cell[0]) if cell[1] else None
    v, keys = read(row[2], dec); r = None
    if row[3] is not None:
        try: r = int(read(row[3], 0, {k[:2] for k in keys})[0])
        except RuntimeError as e:
            print(f'    الترتيب: {str(e)[:150]}؛ المحسوب للإصدار السابق {[above(c0[k][0]) for k in keys]} مقابل {row[3]}')
            # لا عمود ترتيب: يُحسب من درجات الدول، بشرط أن يعطي الحساب نفسه ترتيب الإصدار السابق الصحيح
            for k in keys:
                new = c1.get(to(k))
                if new and above(c0[k][0]) == int(row[3]): r = above(new[0]); m['rank_note'] = '، والترتيب محسوب من درجات الدول'; break
    return {y1: (v, r)}, url


def undp_series(m, data, get=download):
    """السلسلة الكاملة لمؤشر التنمية البشرية: ملف الإصدار القادم إن صدر، وإلا الإصدار الحالي."""
    y0 = data.last(m['code'])[0]
    for ed in (y0 + 2, y0 + 1):                 # إصدار السنة ينشر بيانات السنة السابقة
        url = m['url'].format(y=ed, yy=ed % 100); raw = get(url)
        if raw is None or not raw.lstrip(b'\xef\xbb\xbf').lower().startswith(b'iso3'): continue
        row = next((r for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig', 'replace'))) if r.get('iso3') == 'OMN'), None)
        if not row: raise RuntimeError('صف عُمان غير موجود')
        s = {int(k[4:]): float(v) for k, v in row.items() if k and re.fullmatch(r'hdi_\d{4}', k) and num(v) is not None}
        first = min(y for y, r in data.read[m['code']].items() if r[2] is not None)
        return {y: (v, int(num(row[f'hdi_rank_{y}'])) if num(row.get(f'hdi_rank_{y}')) is not None else None)
                for y, v in s.items() if y >= first}, url
    raise RuntimeError('لم يُعثر على ملف السلسلة')


def selftest(cfg, data, get=download):
    """تجربة على ملفات حقيقية (في التشغيل التجريبي فقط): يستخرج آخر قراءة معروفة كأنها إصدار جديد، ويقارنها بالتطبيق."""
    for m in cfg.get('edition_file') or []:
        have = data.read.get(m['code'], {}); y1, row = data.last(m['code'])
        y0 = y1 - int(m.get('step', 1))
        if y0 not in have or m.get('no_test'): continue
        class Past:
            last = staticmethod(lambda code: (y0, have[y0]))
        try:
            v, r = edition_series({**m, 'gaps': [y1 - y0]}, Past, get)[0][y1]
            same = abs(v - row[2]) < 0.06 and (r is None or row[3] is None or r == int(row[3]))
            print(f"  اختبار {m['code']} {y1}: من الملف {v} (الترتيب {r}) — في التطبيق {row[2]} ({row[3]}) → {'مطابق' if same else 'غير مطابق'}")
        except Exception as e: print(f"  اختبار {m['code']} {y1}: لم ينجح ({type(e).__name__}: {e})")


def unctad_series(m, data, get=download):
    """الأونكتاد: ملف التنزيل المجمّع (7z) لجدول مؤشرات التركز؛ صادرات عُمان."""
    import tempfile, py7zr
    raw = get(m['url'])
    if raw is None or raw[:2] != b'7z': raise RuntimeError('ملف التنزيل المجمّع غير متاح')
    with tempfile.TemporaryDirectory() as d:
        with py7zr.SevenZipFile(io.BytesIO(raw)) as z: z.extractall(d)
        f = next(os.path.join(r, n) for r, _, ns in os.walk(d) for n in ns if n.lower().endswith('.csv'))
        rows = list(csv.DictReader(open(f, encoding='utf-8-sig', errors='replace')))
    col = lambda *w: next(k for k in rows[0] if all(x in k.lower() for x in w))
    y, e, fl = col('year'), col('economy', 'label'), col('flow', 'label')
    v = next(k for k in rows[0] if 'concentration' in k.lower() and not re.search('footnote|missing', k.lower()))
    first = min(data.read[m['code']])
    s = {int(r[y]): (round(float(r[v]), 3), None) for r in rows
         if r[e].strip() == 'Oman' and r[fl].strip().lower().startswith('export') and num(r[v]) is not None and int(r[y]) >= first}
    if not s: raise RuntimeError(f'صف عُمان غير موجود؛ الأعمدة {list(rows[0])[:12]}')
    return s, m['url']


def page_series(m, data, get=download):
    """قيمة عُمان من صفحتها في موقع الجهة. القيم لا تُنشر إلا باعتماد المسؤول."""
    raw = get(m['url'])
    if raw is None: raise RuntimeError('الصفحة غير متاحة')
    html = raw.decode('utf-8', 'replace')
    text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', re.sub(r'(?s)<(script|style).*?</\1>', ' ', html)))
    got = {k: re.search(m[k], html if k == 'year' else text) for k in ('year', 'value', 'rank')}
    miss = [k for k, x in got.items() if not x]
    if miss: raise RuntimeError(f'تغيّر شكل الصفحة (لم يُقرأ: {miss})')
    return {int(got['year'].group(1)): (float(got['value'].group(1)), int(got['rank'].group(1)))}, m['url']


# ---------------------------------------------------------------- الإشعار
def notice(done):
    shown = [d for d in done if not d.get('dup')] or done
    f = lambda v: '—' if v is None else f'{v:g}'
    def trend(d):
        if d['v'] == d['prev']: return 'ثابت'
        up = d['v'] > d['prev']
        return 'تحسّن' if up == ('انخفاض' not in (d.get('dir') or '')) else 'تراجع'
    rows = '\n'.join(f"| {d['name']} | {f(d['prev'])} ({d['prev_year']}) | **{f(d['v'])}** ({d['year']}) | {f(d['prev_r'])} ← {f(d['r'])} | {trend(d)} |" for d in shown)
    names = '، '.join(dict.fromkeys(d['name'] for d in shown))
    srcs = '\n'.join(dict.fromkeys(f"- {d['src']}: {d['url']}" for d in shown))
    title = f"تحدّث في التطبيق: {names}"[:240]
    body = ("قراءة جديدة سُحبت من مصدر الجهة ونُشرت في التطبيق وملف الإكسل.\n\n"
            "| المؤشر | السابقة | الجديدة | الترتيب (السابق ← الجديد) | الاتجاه |\n|---|---|---|---|---|\n" + rows +
            f"\n\n**المصدر**\n{srcs}\n\nللتصحيح: اكتب تعليقاً بالصيغة `/اعتماد الرمز السنة القيمة الترتيب` (الرموز: {'، '.join(dict.fromkeys(d['code'] for d in done))}).")
    who = [w for w in re.split(r'[,\s]+', os.environ.get('NOTIFY_USERS', '')) if re.fullmatch(r'[A-Za-z0-9-]+', w)]
    if who: body += '\n\n' + ' '.join('@' + w for w in who)
    return title, body


def main():
    from update_requests import http_json
    done = json.load(open(sys.argv[2], encoding='utf-8')) if len(sys.argv) > 2 and os.path.exists(sys.argv[2]) else []
    if not done: print('لا قراءات منشورة.'); return
    repo, token = os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_TOKEN']
    title, body = notice(done)
    labels = {l['name'] for l in http_json(f'https://api.github.com/repos/{repo}/labels?per_page=100', token)}
    if LABEL_AUTO not in labels:
        http_json(f'https://api.github.com/repos/{repo}/labels', token, 'POST', {'name': LABEL_AUTO, 'color': '2da44e', 'description': 'قراءة جديدة نُشرت من مصدر الجهة'})
    print(http_json(f'https://api.github.com/repos/{repo}/issues', token, 'POST', {'title': title, 'body': body, 'labels': [LABEL_AUTO]}).get('html_url'))


if __name__ == '__main__': main()
