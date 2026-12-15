#!/usr/bin/env python3
"""مولّد طلبات تحديث المؤشرات.

يقارن بيانات التطبيق (data/dataset.json) بثلاثة مصادر، ويفتح لكل جديد «طلباً» في GitHub Issues:
  1. إصدارات المركز الوطني للإحصاء كما يرصدها «مستودع البيانات والتقارير» (إصدار جديد أو تعديل صامت لملف).
  2. واجهات بيانات الجهات المُصدِرة مباشرة (البنك الدولي، منظمة الصحة العالمية، مرصد التعقيد الاقتصادي OEC):
     قيمة أحدث أو مُنقّحة تختلف عن التطبيق ← طلب بقيمة مقترحة جاهزة للاعتماد.
  3. رصد الإصدار الجديد للمؤشرات الدولية التي لا تتيح جهتها واجهة بيانات (WIPO، QS، TIMSS):
     ظهور صفحة الإصدار القادم على موقع الجهة، أو تغيّر القيمة المعروضة فيه ← تنبيه إصدار.
  4. تقويم الإصدارات: حلّ موعد إصدار مؤشر دولي ولم تُضف قراءته بعد.
قراءة السنة الجديدة من مصدر الجهة تُنشر تلقائياً إن نجحت فحوصها (tools/auto_publish.py).
وما عداها (تعديل سنة سابقة، قفزة، تغيّر منهجية) باعتماد المسؤول بتعليق «/اعتماد» (tools/apply_request.py).

الاستخدام: python tools/update_requests.py [--dry-run] [--baseline]
"""
import argparse, json, os, re, sys, time, urllib.request, urllib.error, datetime
import auto_publish as ap_

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, 'requests', 'state.json')
LABEL_REQ, LABEL_ALERT = 'طلب تحديث', 'تنبيه إصدار'
PENDING = 'بانتظار المطابقة'
LABELS = {LABEL_REQ: ('1f6feb', 'قيمة جديدة جاهزة للاعتماد بتعليق /اعتماد'),
          LABEL_ALERT: ('d4a72c', 'إصدار جديد أو موعد إصدار يخص مؤشرات التطبيق'),
          'معتمد': ('2da44e', 'اعتُمد وأُضيف إلى البيانات')}


def http_json(url, token=None, method='GET', body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    req.add_header('User-Agent', 'ov2040-update-requests')
    if token:
        req.add_header('Authorization', f'Bearer {token}'); req.add_header('Accept', 'application/vnd.github+json')
    if body is not None: req.add_header('Content-Type', 'application/json')
    # واجهات الجهات المُصدِرة (خصوصاً البنك الدولي) بطيئة أحياناً: ثلاث محاولات بمهلة متزايدة لطلبات القراءة
    tries = (60, 120, 180) if (method == 'GET' and not token) else (60,)
    for n, t in enumerate(tries):
        try:
            with urllib.request.urlopen(req, timeout=t) as r:
                return json.loads(r.read().decode() or 'null')
        except (TimeoutError, urllib.error.URLError) as e:
            if n == len(tries) - 1 or (isinstance(e, urllib.error.HTTPError) and e.code < 500): raise
            print(f'    محاولة {n + 1} لم تكتمل ({e}) — إعادة المحاولة'); time.sleep(10)


def http_get(url):
    """يعيد (الحالة، نوع المحتوى، النص) — 404 وما شابه تُعاد حالةً لا استثناءً."""
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (ov2040-release-watch)', 'Accept-Language': 'en'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            ctype = r.headers.get('Content-Type', '')
            raw = r.read(3_000_000)
            return r.status, ctype, ('' if 'pdf' in ctype else raw.decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        return e.code, '', ''


def fmt(i, v):
    if v is None: return '—'
    s = f'{v:,.3f}'.rstrip('0').rstrip('.') if isinstance(v, float) else f'{v:,}'
    return s + ('%' if (i or {}).get('unit') == '%' else '')


class Data:
    def __init__(self, ds):
        self.ds = ds
        self.ind = {i['code']: i for i in ds['indicators']}
        self.read = {}
        for r in ds['readings']: self.read.setdefault(r[0], {})[r[1]] = r

    def last(self, code):
        ys = [y for y, r in self.read.get(code, {}).items() if r[2] is not None]
        return (max(ys), self.read[code][max(ys)]) if ys else (None, None)

    def cur_txt(self, code):
        y, r = self.last(code)
        return f'{y}: {fmt(self.ind.get(code), r[2])}' if y else 'لا توجد قراءة'


def marker(kind, key, payload):
    return f'<!-- ov2040-request {json.dumps({"kind": kind, "key": key, **payload}, ensure_ascii=False)} -->'


# ---------------------------------------------------------------- 1) إصدارات المركز
def ncsi_requests(cfg, data, pubs, state, baseline):
    out = []
    seen = set(state.setdefault('ncsi_seen', []))
    for p in pubs:
        title = p.get('title_ar') or p.get('title_en') or ''
        vers = [v for vs in (p.get('versions') or {}).values() for v in vs]
        if not vers: continue
        top = max(vers, key=lambda v: v.get('v', 1))
        key = f"ncsi:{p['id']}:v{top.get('v', 1)}"
        if key in seen: continue
        seen.add(key)
        if baseline: continue
        codes = []
        for rule in cfg['ncsi']:
            if all(m in title for m in rule['match']):
                codes += [c for c in rule['indicators'] if c in data.ind and c not in codes]
        if not codes: continue
        updated = top.get('v', 1) > 1
        url = top.get('url'); arch = (top.get('archive_url') or '').replace('github.com/horizons2016/', 'github.com/ov2040/') or None
        rows = '\n'.join(f"| {c} | {data.ind[c]['name']} | {data.cur_txt(c)} |" for c in codes)
        src = f'المركز الوطني للإحصاء والمعلومات — {title}'
        body = (f"{'**تعديل صامت على ملف منشور** (النسخة ' + str(top.get('v')) + ')' if updated else '**إصدار جديد**'} من المركز الوطني للإحصاء والمعلومات يخص {len(codes)} من مؤشرات التطبيق.\n\n"
                f"- **الإصدار:** {title}\n- **الملف:** {url}\n" + (f"- **نسخة مؤرشفة:** {arch}\n" if arch else '') +
                f"- **تاريخ الرفع:** {(top.get('uploaded') or '')[:10]}\n\n"
                f"| الرمز | المؤشر | آخر قراءة في التطبيق |\n|---|---|---|\n{rows}\n\n"
                "**للاعتماد:** راجع الأرقام في الإصدار، ثم اكتب تعليقاً لكل قراءة بالصيغة:\n"
                "`/اعتماد الرمز السنة القيمة` — مثل: `/اعتماد U-31 2026 3.0`\n"
                "يمكن كتابة عدة أسطر في تعليق واحد. يُسجَّل هذا الإصدار مصدراً للقراءة تلقائياً، ثم يُحدَّث التطبيق والإكسل.\n"
                "إذا لم يتضمن الإصدار جديداً للمؤشرات، أغلق التنبيه.\n\n"
                + marker('ncsi', key, {'src': src, 'url': url, 'codes': codes}))
        out.append({'title': f"{'تعديل على ملف' if updated else 'إصدار جديد'} من المركز: {title} — يخص {len(codes)} مؤشر" + ('اً' if len(codes) > 2 else ''),
                     'body': body, 'labels': [LABEL_ALERT], 'key': key})
    state['ncsi_seen'] = sorted(seen)
    return out


# ---------------------------------------------------------------- 2) واجهات بيانات الجهات المُصدِرة
# كل دالة جلب تعيد ({السنة: (القيمة، الترتيب)}, رابط البيانات)
def wb_series(m):
    url = f"https://api.worldbank.org/v2/country/OMN/indicator/{m['indicator']}?source={m.get('source', 2)}&format=json&per_page=80"
    res = http_json(url)
    rows = res[1] if isinstance(res, list) and len(res) > 1 and res[1] else []
    return {int(r['date']): (r['value'], None) for r in rows if r.get('value') is not None and str(r.get('date', '')).isdigit()}, url


def who_series(m):
    q = f"$filter=SpatialDim eq 'OMN' and Dim1 eq '{m.get('dim1', 'SEX_BTSX')}'".replace(' ', '%20').replace("'", '%27')
    url = f"https://ghoapi.azureedge.net/api/{m['indicator']}?{q}"
    rows = (http_json(url) or {}).get('value') or []
    return {int(r['TimeDim']): (r['NumericValue'], None) for r in rows
            if r.get('NumericValue') is not None and str(r.get('TimeDim', '')).isdigit()}, url


def oec_series(m):
    """واجهة OEC العامة: تُجرَّب صيغ الاستعلام المعروفة بالترتيب، ويُطبع سبب فشل كل صيغة في السجل."""
    cube, cc = m['cube'], m['country']
    tries = [f"https://api-v2.oec.world/tesseract/data.jsonrecords?cube={cube}&drilldowns=Country,Year&measures=ECI,ECI+Ranking&include=Country:{cc}",
             f"https://api-v2.oec.world/tesseract/data.jsonrecords?cube={cube}&drilldowns=Country,Year&measures=ECI&include=Country:{cc}",
             f"https://api-v2.oec.world/tesseract/data.jsonrecords?cube={cube}&drilldowns=Country,Year&measures=ECI",
             f"https://oec.world/api/olap-proxy/data.jsonrecords?cube={cube}&drilldowns=Country,Year&measures=ECI&Country={cc}",
             f"https://oec.world/olap-proxy/data.jsonrecords?cube={cube}&drilldowns=Country,Year&measures=ECI&Country={cc}"]
    errs = []
    for url in tries:
        try: res = http_json(url) or {}
        except Exception as e: errs.append(f'{url.split("?")[0]} → {e}'); continue
        rows = [r for r in (res.get('data') or []) if str(r.get('Country ID', r.get('Country', ''))).lower() in (cc, 'oman') or 'Country ID' not in r]
        rows = [r for r in rows if r.get('ECI') is not None and str(r.get('Year', '')).isdigit()]
        if 'Country ID' in (rows[0] if rows else {}): rows = [r for r in rows if str(r['Country ID']).lower() == cc]
        if rows:
            rk = lambda r: r.get('ECI Ranking', r.get('ECI Rank'))
            return {int(r['Year']): (r['ECI'], int(rk(r)) if rk(r) is not None else None) for r in rows}, url
        errs.append(f'{url.split("?")[0]} → لا بيانات ({str(res)[:120]})')
    raise RuntimeError(' | '.join(errs))


FETCH = {'worldbank': wb_series, 'who': who_series, 'oec': oec_series}
FILE_FETCH = {'edition_file': ap_.edition_series, 'undp': ap_.undp_series,
              'unctad': ap_.unctad_series, 'page_series': ap_.page_series}   # ملفات الجهات: تحتاج بيانات التطبيق للمعايرة
KINDS = (*FETCH, *FILE_FETCH)
API_NAME = {'worldbank': 'واجهة بيانات البنك الدولي', 'who': 'واجهة بيانات منظمة الصحة العالمية (GHO)',
            'oec': 'واجهة بيانات مرصد التعقيد الاقتصادي (OEC)',
            'edition_file': 'ملف البيانات الرسمي', 'undp': 'ملف السلسلة الزمنية',
            'unctad': 'ملف التنزيل المجمّع', 'page_series': 'صفحة عُمان في موقع الجهة'}


def api_requests(cfg, data, state, fetch=None, today=None, published=None):
    out = []; today = today or datetime.date.today(); published = [] if published is None else published
    done = set(state.setdefault('wb_done', []))
    for kind in KINDS:
        for m in cfg.get(kind) or []:
            code = m['code']; i = data.ind.get(code)
            if not i: continue
            try:
                series, url = fetch(m) if fetch else FETCH[kind](m) if kind in FETCH else FILE_FETCH[kind](m, data)
            except Exception as e:
                print(f'  {kind} {code}: تعذر الجلب ({e})'); continue
            print(f'  {kind} {code}: {len(series)} سنة' + (f' {series}' if kind in ('unctad', 'page_series') else '') + (f' (آخرها {max(series)})' if series else ''))
            if not series: continue
            have = data.read.get(code, {})
            props = []
            for y in sorted(series):
                v, r = series[y]; v = round(float(v), 4)
                old = have.get(y)
                if old is None or old[2] is None:
                    if y >= (data.last(code)[0] or 0): props.append({'year': y, 'v': v, 'r': r, 'old': None})
                elif abs(old[2] - v) > 0.0006 * max(1, abs(v)) or (r is not None and old[3] is not None and int(old[3]) != r):
                    # سنة سابقة تغيّرت لدى الجهة: «مراجعة» إن كان رقم التطبيق من الجهة نفسها، و«تصحيح» إن لم يكن مطابَقاً
                    props.append({'year': y, 'v': v, 'r': r, 'old': old[2], 'old_r': old[3],
                                  'rev': 'تصحيح' if PENDING in (old[4] or '') else 'مراجعة'})
                elif PENDING in (old[4] or ''):
                    # القيمة مطابقة لما عند الجهة، لكن مصدرها المسجل لم يوثَّق بعد: الاعتماد يكتب مصدر الجهة ورابطها
                    props.append({'year': y, 'v': v, 'r': r, 'old': old[2], 'old_r': old[3], 'doc': True})
            # قراءات في التطبيق لا تظهر لدى الجهة إطلاقاً (تُذكر في الطلب للمراجعة، ولا تُحذف آلياً)
            missing = [] if kind in ('edition_file', 'page_series') else sorted(y for y, rr in have.items() if rr[2] is not None and y not in series)
            src = f"{m['label']} — {API_NAME[kind]}" + (f" ({m.get('indicator') or m.get('cube')})" if m.get('indicator') or m.get('cube') else '') + m.get('rank_note', '')
            if (cfg.get('auto_publish') or {}).get('enabled'):
                auto, props = ap_.split(props, have, series, today, page=kind == 'page_series')
                if auto: published += ap_.publish(data.ds, code, auto, src, url.replace('format=json&', ''), today, int(m.get('step', 1)))
            if not props: continue
            key = f"{'wb' if kind == 'worldbank' else kind}:{code}:" + ','.join(f"{p['year']}={p['v']}" + (f"#{p['r']}" if p['r'] else '') for p in props)
            if key in done: continue
            done.add(key)
            has_r = any(p['r'] is not None for p in props)
            rk = lambda p, k: '' if not has_r else f" | {int(p[k]) if p.get(k) is not None else '—'}"
            rows = '\n'.join(f"| {p['year']} | {fmt(i, p['old'])}{rk(p, 'old_r')} | **{fmt(i, p['v'])}**{rk(p, 'r')} |" for p in props)
            head = ('| السنة | القيمة في التطبيق | الترتيب في التطبيق | القيمة لدى الجهة | الترتيب لدى الجهة |\n|---|---|---|---|---|'
                    if has_r else '| السنة | القيمة في التطبيق | القيمة لدى الجهة المُصدِرة |\n|---|---|---|')
            body = (f"**طلب تحديث** للمؤشر **{code} — {i['name']}** من بيانات الجهة المُصدِرة مباشرة.\n\n"
                    + head + f"\n{rows}\n\n"
                    + (f"- **توثيق المصدر:** {sum(1 for p in props if p.get('doc'))} قراءة قيمتها مطابقة لما عند الجهة، ومصدرها المسجل «بانتظار المطابقة»؛ الاعتماد يكتب مصدر الجهة.\n" if any(p.get('doc') for p in props) else '')
                    + (f"- **مراجعة من الجهة:** أعادت الجهة حساب {', '.join(str(p['year']) for p in props if p.get('rev') == 'مراجعة')} — يُسجَّل في «مراجعات الجهات» عند الاعتماد.\n" if any(p.get('rev') == 'مراجعة' for p in props) else '')
                    + (f"- **تصحيح:** {', '.join(str(p['year']) for p in props if p.get('rev') == 'تصحيح')} — القيمة في التطبيق لم تكن مطابَقة مع الجهة.\n" if any(p.get('rev') == 'تصحيح' for p in props) else '')
                    + (f"- **غير موجودة لدى الجهة:** {', '.join(map(str, missing))} — قراءات في التطبيق لا تظهر في بيانات الجهة، تُراجع.\n" if missing else '')
                    + ''.join(f"- **لم يُنشر تلقائياً ({p['year']}):** {p['hold']}\n" for p in props if p.get('hold'))
                    + "\n"
                    f"- **المصدر:** {src}\n- **رابط البيانات:** {url.replace('format=json&', '')}\n\n"
                    "**للاعتماد:** اكتب تعليقاً: `/اعتماد` — فتُضاف القيم أعلاه إلى التطبيق ويُعاد بناء الإكسل وتسجيل التغيير.\n"
                    "لاعتماد سنة واحدة فقط: `/اعتماد " + code + " السنة القيمة`. للرفض: أغلق الطلب.\n\n"
                    + marker(kind, key, {'src': src, 'url': url, 'codes': [code],
                                         'proposals': [{'code': code, 'year': p['year'], 'v': p['v'], 'r': p['r']} for p in props]}))
            yrs = [p['year'] for p in props]
            ytxt = ', '.join(map(str, yrs)) if len(yrs) <= 4 else f'{yrs[0]}–{yrs[-1]}، {len(yrs)} سنة'
            tag = 'مراجعة من الجهة' if any(p.get('rev') == 'مراجعة' for p in props) else 'طلب تحديث'
            out.append({'title': f"{tag}: {code} {i['name']} ({ytxt})", 'body': body, 'labels': [LABEL_REQ], 'key': key})
    state['wb_done'] = sorted(done)
    return out


# ---------------------------------------------------------------- 3) رصد الإصدار الجديد (جهات بلا واجهة بيانات)
def watch_requests(cfg, data, state, get=None):
    out = []
    nxt = state.setdefault('watch_next', {}); seen = state.setdefault('watch_seen', {})
    for w in cfg.get('release_watch') or []:
        code = w['code']; i = data.ind.get(code)
        if not i: continue
        get_ = get or http_get
        if w['kind'] == 'next_edition':      # صفحة الإصدار القادم: غير موجودة الآن، وظهورها = صدور الإصدار
            y = int(nxt.get(code, w['next']))
            url = w['url'].format(y=y)
            try: st, ctype, txt = get_(url)
            except Exception as e: print(f'  watch {code}: تعذر الفحص ({e})'); continue
            hit = st == 200 and (not w.get('content_type') or w['content_type'] in ctype) and (not w.get('must_contain') or w['must_contain'] in txt)
            print(f'  watch {code}: {url} → {st}{" ✓ صدر" if hit else ""}')
            if not hit: continue
            nxt[code] = y + int(w.get('step', 1))
            key = f'watch:{code}:{y}'; what = f"{w['label']} {y}"
        else:                                 # قيمة معروضة على صفحة الجهة: تغيّرها = إصدار جديد
            url = w['url']
            try: st, ctype, txt = get_(url)
            except Exception as e: print(f'  watch {code}: تعذر الفحص ({e})'); continue
            m = re.search(w['pattern'], txt or '')
            print(f'  watch {code}: {url} → {st} القيمة {m.group(1) if m else "غير موجودة"}')
            if st != 200 or not m: continue
            val = m.group(1); prev = seen.get(code)
            seen[code] = val
            if prev is None or prev == val: continue
            key = f'watch:{code}:{val}'; what = f"{w['label']}: تغيّرت من {prev} إلى {val}"
        body = (f"**صدر إصدار جديد** يخص المؤشر **{code} — {i['name']}** (رُصد آلياً من موقع الجهة المُصدِرة).\n\n"
                f"- **الجهة المُصدِرة:** {i.get('issuer') or '—'}\n- **ما رُصد:** {what}\n- **الرابط:** {url}\n"
                f"- **آخر قراءة في التطبيق:** {data.cur_txt(code)}\n\n"
                "راجع الإصدار على موقع الجهة، ثم اكتب تعليقاً:\n"
                f"`/اعتماد {code} السنة القيمة` — ويمكن إضافة الترتيب بعد القيمة.\n\n"
                + marker('watch', key, {'src': f"{i.get('issuer') or ''} — {what}".strip(' —'), 'url': url, 'codes': [code]}))
        out.append({'title': f"إصدار جديد: {code} {i['name']} — {what}", 'body': body, 'labels': [LABEL_ALERT], 'key': key})
    return out


# ---------------------------------------------------------------- 3) تقويم الإصدارات
def due_requests(cfg, data, state, today):
    out = []
    done = set(state.setdefault('due_done', []))
    wb_codes = {m['code'] for k in FETCH for m in cfg.get(k) or []}
    for code, i in data.ind.items():
        if i.get('type') not in cfg['release_calendar']['types'] or code in wb_codes: continue
        if i.get('dup') or i.get('active') == 'لا': continue
        due = (i.get('rel_due') or '').strip()
        if not re.fullmatch(r'\d{4}-\d{2}(-\d{2})?', due): continue
        due_d = datetime.date.fromisoformat(due if len(due) == 10 else due + '-01')
        if due_d > today: continue
        key = f'due:{code}:{due}'
        if key in done: continue
        done.add(key)
        body = (f"**حلّ موعد إصدار** المؤشر **{code} — {i['name']}**.\n\n"
                f"- **الجهة المُصدِرة:** {i.get('issuer') or '—'}\n- **الإصدار المنتظر:** {i.get('rel_next') or '—'} (الموعد {due})\n"
                f"- **موقع الجهة:** {i.get('rel_src') or '—'}\n- **آخر قراءة في التطبيق:** {data.cur_txt(code)}\n\n"
                "تحقق من موقع الجهة المُصدِرة. إذا صدر الإصدار الجديد، اكتب تعليقاً:\n"
                f"`/اعتماد {code} السنة القيمة` — ويمكن إضافة الترتيب بعد القيمة.\n"
                "ثم حدّث موعد الإصدار القادم لاحقاً من صفحة الإدارة. إذا لم يصدر بعد، اترك التنبيه مفتوحاً.\n\n"
                + marker('due', key, {'src': f"{i.get('issuer') or ''} — {i.get('rel_next') or ''}".strip(' —'), 'url': i.get('rel_src'), 'codes': [code]}))
        out.append({'title': f"موعد إصدار: {code} {i['name']}", 'body': body, 'labels': [LABEL_ALERT], 'key': key})
    state['due_done'] = sorted(done)
    return out


# ---------------------------------------------------------------- GitHub
def ensure_labels(repo, token):
    have = {l['name'] for l in http_json(f'https://api.github.com/repos/{repo}/labels?per_page=100', token)}
    for name, (color, desc) in LABELS.items():
        if name not in have:
            http_json(f'https://api.github.com/repos/{repo}/labels', token, 'POST', {'name': name, 'color': color, 'description': desc})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true'); ap.add_argument('--baseline', action='store_true')
    ap.add_argument('--publications'); ap.add_argument('--today'); ap.add_argument('--auto-out', default='/tmp/auto.json')
    a = ap.parse_args()
    cfg = json.load(open(os.path.join(ROOT, 'config', 'indicator_sources.json'), encoding='utf-8'))
    data = Data(json.load(open(os.path.join(ROOT, 'data', 'dataset.json'), encoding='utf-8')))
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    baseline = a.baseline or not state.get('ncsi_seen')
    pubs = (json.load(open(a.publications, encoding='utf-8')) if a.publications else http_json(cfg['hub_publications']))['publications']
    today = datetime.date.fromisoformat(a.today) if a.today else datetime.date.today()
    published = []
    reqs = ncsi_requests(cfg, data, pubs, state, baseline) + api_requests(cfg, data, state, today=today, published=published) + watch_requests(cfg, data, state) + due_requests(cfg, data, state, today)
    print(f'publications={len(pubs)} baseline={baseline} → {len(reqs)} طلب')
    for r in reqs:
        print(' •', r['labels'][0], '|', r['title'])
        if a.dry_run:  # في التشغيل التجريبي: جدول القيم المقترحة للمراجعة
            for line in r['body'].split('\n'):
                if line.startswith('| 20') or line.startswith('- **'): print('     ', line)
    for d in published: print('  ✓ نشر تلقائي |', d['name'], d['year'], d['v'], 'الترتيب', d['r'])
    if a.dry_run: ap_.selftest(cfg, Data(json.load(open(os.path.join(ROOT, 'data', 'dataset.json'), encoding='utf-8')))); return
    json.dump(published, open(a.auto_out, 'w', encoding='utf-8'), ensure_ascii=False)
    if published:
        data.ds.setdefault('meta', {})['built'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
        json.dump(data.ds, open(os.path.join(ROOT, 'data', 'dataset.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    repo, token = os.environ.get('GITHUB_REPOSITORY'), os.environ.get('GITHUB_TOKEN')
    if reqs:
        ensure_labels(repo, token)
        for r in reqs[:20]:
            iss = http_json(f'https://api.github.com/repos/{repo}/issues', token, 'POST',
                            {'title': r['title'][:250], 'body': r['body'], 'labels': r['labels']})
            print('  opened', iss.get('html_url'))
    state['last_run'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
