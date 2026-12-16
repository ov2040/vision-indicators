/* Protected Excel continuity: parse only the change queue and merge against the
 * current authoritative dataset. Never reconstruct the dataset from a workbook.
 * The hidden baseline is an optimistic-concurrency check, not authentication. */
(function(root){
  "use strict";
  const INPUT="تحديث البيانات", BASE="أساس المزامنة", SCHEMA="OV2040-OFFLINE-1";
  const fields=["unit","type","name","dir","method","active","parent","dup","stage"];
  const headers=["الرمز","السنة","القيمة","الترتيب","المصدر","نوع القراءة","انقطاع السلسلة","موثوقية المصدر","ملاحظة","تاريخ الإدخال"];
  const kinds=["فعلية","تقديرية","أولية"], rels=["عالية","متوسطة","منخفضة","غير مقيّمة"];
  const signature=i=>Object.fromEntries(fields.map(k=>[k,i[k]??null]));
  const key=(c,y)=>c+"|"+y, same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const blank=v=>v==null||v==="";
  const number=v=>typeof v==="number"&&Number.isFinite(v);
  const clean=v=>blank(v)?null:typeof v==="string"?v.trim()||null:null;
  const dateISO=v=>{
    if(number(v)&&Number.isInteger(v)&&v>0&&v<100000) return new Date(Date.UTC(1899,11,30)+v*86400000).toISOString().slice(0,10);
    if(typeof v==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(v)){
      const d=new Date(v+"T00:00:00Z");if(!isNaN(d)&&d.toISOString().slice(0,10)===v)return v;
    }
    return null;
  };
  const today=()=>new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Muscat",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  function parse(wb,ds){
    const E=[],W=[], changes=[], changesView=[];
    const result=()=>({E,W,ds,offline:true,patch:null,changesView});
    const updates=wb.Sheets[INPUT], baseline=wb.Sheets[BASE];
    if(!Array.isArray(updates)||!Array.isArray(baseline)){E.push("ملف الاستمرارية غير كامل؛ نزّل النسخة المحمية الجديدة.");return result();}
    const bi=new Map(), br=new Map();let manifest=null;
    try{
      for(const row of baseline){
        const v=JSON.parse(row.json);
        if(row.kind==="meta"&&row.code===SCHEMA&&!manifest)manifest=v;
        else if(row.kind==="indicator"&&typeof row.code==="string"&&!bi.has(row.code))bi.set(row.code,v);
        else if(row.kind==="reading"&&Array.isArray(v)&&v[0]===row.code&&v[1]===row.year&&!br.has(key(row.code,row.year)))br.set(key(row.code,row.year),v);
        else throw Error("baseline");
      }
      if(!manifest||!/^([a-f0-9]{64})$/.test(manifest.sha256)||!bi.size)throw Error("baseline");
    }catch(err){E.push("تعذّر التحقق من أساس المزامنة؛ استخدم نسخة أصلية حديثة.");return result();}
    const ci=new Map(ds.indicators.map(i=>[i.code,i])), cr=new Map(ds.readings.map(r=>[key(r[0],r[1]),r])), seen=new Set();
    const maxYear=Number(today().slice(0,4)); 
    if(updates.length>300){E.push("تجاوز عدد صفوف التحديث المسموح (300).");return result();}
    updates.forEach((row,idx)=>{
      if(headers.every(h=>blank(row[h])))return;
      const label="سطر تحديث "+(idx+1)+": ";
      const bad=m=>E.push(label+m), c=clean(row[headers[0]]), y=row[headers[1]], v=row[headers[2]], rank=row[headers[3]], src=clean(row[headers[4]]), kind=clean(row[headers[5]]), brk=clean(row[headers[6]]), rel=clean(row[headers[7]]), note=clean(row[headers[8]]), date=dateISO(row[headers[9]]);
      const i=ci.get(c), sig=bi.get(c), k=key(c,y);
      if(!i||!sig||i.active==="لا"||i.dup||ds.indicators.some(x=>x.parent===c)){bad("رمز غير متاح للتحديث المحلي.");return;}
      if(!same(signature(i),Object.fromEntries(fields.map(f=>[f,sig[f]??null])))){bad(c+" تغيّر تعريفه أو حالته منذ إصدار الملف؛ راجع المؤشر ثم نزّل نسخة جديدة.");return;}
      if(!number(y)||!Number.isInteger(y)||y<2007||y>Math.min(2040,maxYear)){bad("سنة القراءة غير صالحة.");return;}
      if(seen.has(k)){bad("الرمز والسنة مكرران: "+k);return;}seen.add(k);
      if((!blank(v)&&!number(v))||(!blank(rank)&&(!number(rank)||!Number.isInteger(rank)||rank<1))||(blank(v)&&blank(rank))){bad("أدخل قيمة رقمية أو ترتيباً صحيحاً موجباً.");return;}
      if(i.unit==="%"&&!blank(v)&&(v<0||v>100))W.push(k+" نسبة خارج 0–100؛ راجع معناها (قد تكون نسبة نمو أو تغير).");
      if(!src||src.length>3000||(!blank(row[headers[8]])&&!note)||note&&note.length>3000){bad("المصدر إلزامي والملاحظة نصية؛ الحد 3000 حرف.");return;}
      if((!blank(row[headers[5]])&&!kinds.includes(kind))||(!blank(row[headers[6]])&&brk!=="نعم")||(!blank(row[headers[7]])&&!rels.includes(rel))){bad("نوع القراءة أو الانقطاع أو الموثوقية غير صحيح.");return;}
      if(!date||date<"2020-01-01"||date>today()){bad("تاريخ الإدخال غير صالح.");return;}
      const before=br.get(k)||null, current=cr.get(k)||null;
      if(before&&(!Array.isArray(before)||before.length!==9)){bad("قراءة الأساس غير صالحة.");return;}
      const after=[c,y,blank(v)?before?.[2]??null:v,blank(rank)?before?.[3]??null:rank,src,kind||before?.[5]||"فعلية",brk||before?.[6]||null,rel||before?.[7]||"غير مقيّمة",note??before?.[8]??null];
      if(same(current,after)){W.push(k+" موجودة بالقيمة نفسها في النظام؛ لا يلزم تحديثها.");return;}
      if(!same(current,before)){bad(k+" تعارض: تغيّرت القراءة على النظام منذ تنزيل Excel. لم تُستبدل.");return;}
      if(same(before,after))return;
      if(i.unit==="%"&&number(v)&&v>0&&v<1)W.push(k+" قيمة نسبة صغيرة؛ تحقق من أنها بالنسبة المئوية لا بالكسر.");
      changes.push({code:c,year:y,signature:signature(i),before,after,date});
      changesView.push({code:c,year:y,before,after,date});
      cr.set(k,after);
    });
    if(E.length)return result();
    const merged={...ds,readings:[...cr.values()].sort((a,b)=>a[0].localeCompare(b[0])||a[1]-b[1])};
    return {E,W,ds:merged,offline:true,patch:{schema:SCHEMA,base:manifest,changes},changesView};
  }
  const api={INPUT,BASE,SCHEMA,parse,signature,headers};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.OVOffline=api;
})(typeof globalThis!=="undefined"?globalThis:this);
