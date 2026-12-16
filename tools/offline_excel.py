"""Add a protected, macro-free offline change queue to the dashboard workbook.
The generated grid stays the original formula engine; only valid local changes
override the published values. The baseline is for optimistic concurrency, not security.
"""
import datetime as dt
import hashlib
import json
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side, Protection
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import FormulaRule
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.utils import get_column_letter

INPUT = 'تحديث البيانات'
BASE = 'أساس المزامنة'
START, END = 6, 305
HEADERS = ['الرمز','السنة','القيمة','الترتيب','المصدر','نوع القراءة','انقطاع السلسلة','موثوقية المصدر','ملاحظة','تاريخ الإدخال','الحالة','مفتاح']
SIG_FIELDS = ('unit','type','name','dir','method','active','parent','dup','stage')
def signature(i):
    return {k:i.get(k) for k in SIG_FIELDS}

def add_offline(wb, ds, display, source, dataset_path, last_data_day, pw):
    if INPUT in wb or BASE in wb:
        raise ValueError('offline sheets already present in template')
    inp=wb.create_sheet(INPUT, 3)
    inp.sheet_view.rightToLeft=True
    inp.sheet_view.showGridLines=False
    base=wb.create_sheet(BASE)
    base.sheet_view.rightToLeft=True
    base.append(['kind','code','year','json','unit'])
    digest=hashlib.sha256(open(dataset_path,'rb').read()).hexdigest()
    base.append(['meta','OV2040-OFFLINE-1',None,json.dumps({'sha256':digest,'built':last_data_day},ensure_ascii=False)])
    allowed=[i for i in display if i.get('active')!='لا' and not i.get('dup') and not any(x.get('parent')==i['code'] for x in display)]
    for i in allowed:
        base.append(['indicator',i['code'],None,json.dumps(signature(i),ensure_ascii=False),i.get('unit')])
    codes=set(i['code'] for i in allowed)
    last=2+len(allowed)
    wb.defined_names.add(DefinedName('OfflineCodes',attr_text=f"'{BASE}'!$B$3:$B${last}"))
    for r in ds['readings']:
        if r[0] in codes: base.append(['reading',r[0],r[1],json.dumps(r,ensure_ascii=False)])
    base.sheet_state='veryHidden'
    inp.merge_cells('A1:K1'); inp['A1']='تحديث البيانات دون اتصال — سجل التغييرات المحلية'
    inp['A1'].font=Font(name='Arial',size=15,bold=True,color='FFFFFF');inp['A1'].fill=PatternFill('solid',fgColor='1F3A5F');inp.row_dimensions[1].height=29
    for r,t in [(2,'أضف سطراً واحداً لكل رمز وسنة، بقراءة أو ترتيب ومصدر وتاريخ. النسبة 3.1% تُكتب 3.1؛ ترك القيمة/الترتيب فارغاً يعني إبقاء السابق، وليس حذفه.'),
                (3,'الخلايا الصفراء فقط للإدخال. السطر الجاهز ينعكس في لوحة القيادة محلياً؛ لا يعني أنه منشور. لا تعدّل الرمز أو السنة في المصادر القديمة.'),
                (4,'للعودة إلى النظام: احفظ الملف، ارفعه في إدارة البيانات، راجع الفروق، ثم صدّر طلب المزامنة واعتمده عبر GitHub. عند التعارض لا تُستبدل أي قراءة.')]:
        inp.merge_cells(start_row=r,start_column=1,end_row=r,end_column=11);c=inp.cell(r,1,t);c.font=Font(name='Arial',size=11,color='1F3A5F');c.alignment=Alignment(horizontal='right',vertical='center',wrap_text=True);inp.row_dimensions[r].height=29
    fill=PatternFill('solid',fgColor='1F3A5F'); yellow=PatternFill('solid',fgColor='FFF4CC'); grey=PatternFill('solid',fgColor='EEF2F6')
    for col,h in enumerate(HEADERS,1):
        c=inp.cell(5,col,h);c.font=Font(name='Arial',bold=True,size=10,color='FFFFFF');c.fill=fill;c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
    inp.row_dimensions[5].height=30
    for col,width in enumerate((12,10,13,11,48,16,17,18,36,16,22,12),1):inp.column_dimensions[get_column_letter(col)].width=width
    inp.column_dimensions['L'].hidden=True
    for rr in range(START,END+1):
        for col in range(1,13):
            c=inp.cell(rr,col);c.font=Font(name='Arial',size=10);c.alignment=Alignment(horizontal='right' if col in (5,9) else 'center',vertical='center');c.fill=yellow if col<=10 else grey
            c.protection=Protection(locked=col>10)
        inp.cell(rr,10).number_format='yyyy-mm-dd'
        inp.cell(rr,3).number_format='0.########';inp.cell(rr,4).number_format='0'
        # COUNTIFS on raw keys rejects both duplicates even if one is malformed.
        a,b,c,d,e,f,g,h,j=(f'{x}{rr}' for x in 'ABCDEFGHJ')
        valid=f'AND(COUNTIF(OfflineCodes,{a})=1,ISNUMBER({b}),{b}=INT({b}),{b}>=2007,{b}<=MIN(2040,YEAR(TODAY())),OR(ISNUMBER({c}),ISNUMBER({d})),OR({c}="",ISNUMBER({c})),OR({d}="",AND(ISNUMBER({d}),{d}>=1,MOD({d},1)=0)),LEN(TRIM({e}))>0,OR({f}="",{f}="فعلية",{f}="تقديرية",{f}="أولية"),OR({g}="",{g}="نعم"),OR({h}="",{h}="عالية",{h}="متوسطة",{h}="منخفضة",{h}="غير مقيّمة"),ISNUMBER({j}),{j}>=DATE(2020,1,1),{j}<=TODAY(),COUNTIFS($A${START}:$A${END},{a},$B${START}:$B${END},{b})=1)'
        inp.cell(rr,11,f'=IF(COUNTA(A{rr}:J{rr})=0,"",IF(IFERROR({valid},FALSE),"جاهز محلياً","راجع الإدخال"))')
        inp.cell(rr,12,f'=IF(K{rr}="جاهز محلياً",A{rr}&"|"&B{rr},"")')
    for col,kwargs in [('A',dict(type='list',formula1='OfflineCodes')),('B',dict(type='whole',operator='between',formula1='2007',formula2='MIN(2040,YEAR(TODAY()))')),('D',dict(type='whole',operator='greaterThanOrEqual',formula1='1')),('F',dict(type='list',formula1='"فعلية,تقديرية,أولية"')),('G',dict(type='list',formula1='"نعم"')),('H',dict(type='list',formula1='"عالية,متوسطة,منخفضة,غير مقيّمة"')),('J',dict(type='date',operator='between',formula1='DATE(2020,1,1)',formula2='TODAY()'))]:
        dv=DataValidation(**kwargs,allow_blank=True,showErrorMessage=True,errorTitle='تحقق من الإدخال',error='القيمة غير صالحة؛ راجع التعليمات.');inp.add_data_validation(dv);dv.add(f'{col}{START}:{col}{END}')
    inp.conditional_formatting.add(f'K{START}:K{END}',FormulaRule(formula=[f'K{START}="راجع الإدخال"'],fill=PatternFill('solid',fgColor='FCE3E3')))
    inp.conditional_formatting.add(f'K{START}:K{END}',FormulaRule(formula=[f'K{START}="جاهز محلياً"'],fill=PatternFill('solid',fgColor='DDEFE3')))
    inp.freeze_panes='C6';inp.auto_filter.ref=f'A5:K{END}'
    # The existing source grid has three rows per displayed indicator. Preserve
    # every original literal as fallback; blank is never converted to zero.
    for ix,i in enumerate(display):
        if i['code'] not in codes:continue
        for rr,colname,scale in [(5+ix*3,'C',100 if i.get('unit')=='%' else 1),(7+ix*3,'D',1)]:
            for y in range(2007,2041):
                cell=source.cell(rr,10+y-2007)
                val=cell.value
                fallback='""' if val is None else repr(val)
                m=f'MATCH("{i["code"]}|{y}",\'{INPUT}\'!$L${START}:$L${END},0)'
                v=f'INDEX(\'{INPUT}\'!${colname}${START}:${colname}${END},{m})'
                cell.value=f'=IFERROR(IF(COUNT({v})=1,{v}/{scale},{fallback}),{fallback})'
    for sh in (inp,base):
        sh.protection.sheet=True;sh.protection.password=pw;sh.protection.autoFilter=False
    # The template's old calculations remain intact; technical tabs are hidden,
    # while the 7 user-facing tabs are ordered consistently.
    for title in ['بيانات المصدر','السلاسل الزمنية','القوائم','مساعد_الرسم','تصنيف المؤشرات']:
        wb[title].sheet_state='hidden'
    return inp, base
