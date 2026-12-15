#!/usr/bin/env python3
"""النشر التلقائي للقراءات الدولية الجديدة من مصدر الجهة المُصدِرة.

القاعدة:
  يُنشر تلقائياً: قراءة سنة جديدة (بعد آخر سنة في التطبيق) من واجهة بيانات الجهة أو ملفها الرسمي، إذا نجحت الفحوص.
  يبقى باعتماد المسؤول: تعديل سنة سابقة، أو قفزة غير معتادة، أو اختلاف مقياس/منهجية، أو ترتيب غير منطقي.

الإشعار بعد النشر: python tools/auto_publish.py --notify /tmp/auto.json
"""
import csv, datetime, io, json, os, re, sys, urllib.error, urllib.request

YEAR = re.compile(r'(?<!\d)20\d\d(?!\d)')
LABEL_AUTO = 'نُشر تلقائياً'


# ---------------------------------------------------------------- الفحوص
def jump_limit(series):
    """أكبر تغير سنوي مقبول: مرة ونصف أكبر تغير في آخر عشر سنوات، ولا يقل عن 2% من آخر قيمة."""
    ys = sorted(series)[-11:]
    if len(ys) < 3: return None
    steps = [abs(series[b] - series[a]) / (b - a) for a, b in zip(ys, ys[1:])]
    return max(1.5 * max(steps), 0.02 * abs(series[ys[-1]]))


def split(props, have, series, today):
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


def sheets(raw):
    if raw[:2] != b'PK': return None            # صفحة خطأ بدل ملف
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    return {ws.title: [list(r) for r in ws.iter_rows(max_col=200, values_only=True)] for ws in wb.worksheets}


norm = lambda s, y: re.sub(r'\s+', ' ', str(s).replace(str(y), '{y}').replace(str(y - 1), '{y-1}')).strip().lower()
is_num = lambda c: isinstance(c, (int, float)) and not isinstance(c, bool)


def num(c):
    if is_num(c): return float(c)
    m = re.fullmatch(r'\s*=?\s*(-?\d+(?:\.\d+)?)\s*=?\s*', str(c or ''))
    return float(m.group(1)) if m else None


def oman_cells(raw, y):
    """كل خلية رقمية في صفوف عُمان، معرّفة بـ(الورقة، وصف الصف، رأس العمود)."""
    out = {}
    for title, rows in (sheets(raw) or {}).items():
        hit = [k for k, r in enumerate(rows) if any(isinstance(c, str) and c.strip().lower() in ('oman', 'omn') for c in r)]
        if not hit: continue
        head = rows[:min(hit[0], 8)]
        for k in hit:
            sig = tuple(norm(c, y) for c in rows[k] if isinstance(c, str) and num(c) is None)
            for j, c in enumerate(rows[k]):
                v = num(c)
                if v is None: continue
                h = tuple(norm(r[j], y) for r in head if j < len(r) and r[j] is not None and (isinstance(r[j], str) and num(r[j]) is None or r[j] in (y, y - 1)))
                if h: out.setdefault((norm(title, y), sig, h), set()).add(v)
    return out


def edition_series(m, data, get=download):
    """إصدار سنوي في ملف إكسل. يتعلّم موضع القيمة والترتيب من الإصدار المعروف (المطابق لقراءة التطبيق)،
    ثم يقرأ الموضع نفسه من الإصدار الجديد. لا تُعاد قيمة إلا إن كان الموضع غير ملتبس."""
    y0, row = data.last(m['code'])
    y1 = y0 + int(m.get('step', 1)); url = m['url'].format(y=y1)
    raw = get(url)
    if raw is None or raw[:2] != b'PK': print(f"    لم يصدر بعد: {url}"); return {}, url
    raw0 = get(m['url'].format(y=y0))
    if raw0 is None: raise RuntimeError('تعذر تنزيل الإصدار السابق للمعايرة')
    c0, c1, dec = oman_cells(raw0, y0), oman_cells(raw, y1), int(m.get('dec', 1))

    def read(known, d):
        keys = [k for k, vs in c0.items() if len(vs) == 1 and round(next(iter(vs)), d) == round(float(known), d)]
        vals = {round(v, d) for k in keys for v in c1.get(k, ())}
        if len(vals) != 1: raise RuntimeError(f'موضع القيمة ملتبس أو تغيّر شكل الملف (مطابقات المعايرة {len(keys)}، قيم {sorted(vals)[:6]})')
        return vals.pop()
    v = read(row[2], dec)
    try: r = int(read(row[3], 0)) if row[3] is not None else None
    except RuntimeError as e: print(f'    الترتيب لم يُقرأ: {e}'); r = None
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
        have = data.read.get(m['code'], {}); y1, row = data.last(m['code']); y0 = y1 - int(m.get('step', 1))
        if y0 not in have: continue
        class Past:
            last = staticmethod(lambda code: (y0, have[y0]))
        try:
            v, r = edition_series(m, Past, get)[0][y1]
            same = abs(v - row[2]) < 0.06 and (r is None or row[3] is None or r == int(row[3]))
            print(f"  اختبار {m['code']} {y1}: من الملف {v} (الترتيب {r}) — في التطبيق {row[2]} ({row[3]}) → {'مطابق' if same else 'غير مطابق'}")
        except Exception as e: print(f"  اختبار {m['code']} {y1}: لم ينجح ({type(e).__name__}: {e})")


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
