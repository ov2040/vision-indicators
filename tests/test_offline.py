"""Run from repository root: python tests/test_offline.py"""
import datetime, json, pathlib, sys, subprocess, tempfile, os
import openpyxl
from openpyxl.utils.datetime import to_excel
ROOT=pathlib.Path(__file__).resolve().parents[1];os.chdir(ROOT)
sys.path.insert(0,str(ROOT/'tools'))
from apply_offline import apply
from offline_excel import INPUT,BASE,signature
ds=json.load(open('data/dataset.json'))
base_mark={'sha256':'a'*64,'built':'2026-12-16'}
i=next(i for i in ds['indicators'] if i['code']=='U-16')
old=next(r for r in ds['readings'] if r[:2]==['U-16',2025])
new=old.copy();new[2]=0;new[4]='اختبار محلي'
today=datetime.date.today()
patch={'schema':'OV2040-OFFLINE-1','base':base_mark,'changes':[{'code':'U-16','year':2025,'signature':signature(i),'before':old,'after':new,'date':today.isoformat()}]}
result,n=apply(ds,patch,today)
assert n==1 and len(result['readings'])==len(ds['readings'])
assert result['indicators']==ds['indicators'] and result['revisions']==ds['revisions'] and result['notes']==ds['notes'] and result['path']==ds['path']
assert next(r for r in result['readings'] if r[:2]==['U-16',2025])[2]==0
assert apply(result,patch,today)[1]==0
changed={**ds,'readings':[([*r[:2],999,*r[3:]] if r[:2]==old[:2] else r) for r in ds['readings']]}
try: apply(changed,patch,today)
except ValueError as e: assert 'Conflict' in str(e)
else: raise AssertionError('stale read overwritten')
dup={**patch,'changes':patch['changes']*2}
try: apply(ds,dup,today)
except ValueError: pass
else: raise AssertionError('duplicate accepted')
print('PASS: zero, history preservation, idempotency, stale and duplicate rejection')
with tempfile.TemporaryDirectory() as d:
 p=pathlib.Path(d);log=p/'log.json';log.write_bytes(pathlib.Path('excel/changelog.json').read_bytes());out=p/'test.xlsx'
 subprocess.run([sys.executable,'tools/build_excel.py','--dataset','data/dataset.json','--template','excel/template.xlsx','--changelog',str(log),'--out',str(out)],check=True,env={**os.environ,'EXCEL_PASSWORD':'TEST ONLY'})
 w=openpyxl.load_workbook(out);assert len([sh for sh in w if sh.sheet_state=='visible'])==7
 assert w.security.lockStructure and all(sh.protection.sheet for sh in w)
 assert w[BASE].sheet_state=='veryHidden' and not w[INPUT]['A6'].protection.locked and w[INPUT]['K6'].protection.locked
 for s in w:
  for row in s.iter_rows():
   for cell in row:
    if cell.data_type=='f': assert '#REF!' not in cell.value, (s.title,cell.coordinate)
 assert 'تحديث البيانات' in w['بيانات المصدر']['AB38'].value
 # Simulate the actual worker: read only primitive cells and encode dates as serials.
 inp=w[INPUT]
 for j,v in enumerate(['U-16',2025,0,None,'اختبار محلي','فعلية',None,'عالية','test',today],1):inp.cell(6,j,v)
 def rows(s,start):
  h=[c.value for c in s[start]]
  return [dict(zip(h,[to_excel(c.value) if isinstance(c.value,(datetime.date,datetime.datetime)) else c.value for c in row])) for row in s.iter_rows(min_row=start+1) if any(c.value is not None and c.data_type!='f' for c in row)]
 worker={'SheetNames':[INPUT,BASE],'Sheets':{INPUT:rows(inp,5),BASE:rows(w[BASE],1)}}
 fixture=p/'fixture.json';fixture.write_text(json.dumps(worker,ensure_ascii=False),encoding='utf8')
 subprocess.run(['node','tests/test_offline.js',str(fixture)],check=True)
 print('PASS: seven visible, all sheets protected, formula links, JS parser')
