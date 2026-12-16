const assert=require("node:assert/strict"),fs=require("node:fs"),offline=require("../js/offline.js");
const ds=JSON.parse(fs.readFileSync("data/dataset.json","utf8")),wb=JSON.parse(fs.readFileSync(process.argv[2],"utf8"));
let r=offline.parse(wb,ds);assert.deepEqual(r.E,[]);assert.equal(r.patch.changes.length,1);assert.equal(r.patch.changes[0].after[2],0);assert.deepEqual(r.ds.revisions,ds.revisions);assert.deepEqual(r.ds.meta,ds.meta);
let changed={...ds,readings:ds.readings.map(x=>x[0]==="U-16"&&x[1]===2025?[...x.slice(0,2),999,...x.slice(3)]:x)};r=offline.parse(wb,changed);assert(r.E.length);assert.equal(r.patch,null);
let duplicate=structuredClone(wb);duplicate.Sheets[offline.INPUT].push(duplicate.Sheets[offline.INPUT][0]);assert(offline.parse(duplicate,ds).E.length);
let blank=structuredClone(wb);blank.Sheets[offline.INPUT][0]["القيمة"]=null;assert(offline.parse(blank,ds).E.length);
console.log("PASS: browser parse, zero, preservation, conflict, duplicate, blank");
