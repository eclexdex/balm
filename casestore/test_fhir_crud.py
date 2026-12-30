import json, urllib.request, urllib.error, datetime
tok=json.load(open("token-store.json"))["access_token"]
F="http://127.0.0.1:18800/fhir/R4"
def call(method, path, body=None):
    data=json.dumps(body).encode() if body is not None else None
    req=urllib.request.Request(F+path, data=data, method=method,
        headers={"Authorization":"Bearer "+tok,"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=30) as r: return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read().decode())
out={}
st,r=call("GET","/ClientApplication?_count=10")
out["default_client_app"]=[(e["resource"]["id"],e["resource"].get("name")) for e in r.get("entry",[])]
# 1. create Patient (SYNTHETIC)
pat={"resourceType":"Patient","text":{"status":"generated","div":"<div xmlns=\"http://www.w3.org/1999/xhtml\">SYNTHETIC TEST PATIENT — no real person</div>"},
 "identifier":[{"system":"urn:oid:1.2.840.114350.balm.l1","value":"SYN-0001"}],
 "name":[{"family":"Whitfield","given":["Dana","S"],"text":"Whitfield, Dana (SYNTHETIC)"}],
 "gender":"female","birthDate":"1965-03-14",
 "address":[{"use":"home","city":"Richmond","state":"VA","country":"US"}]}
st,r=call("POST","/Patient",pat); out["create_patient"]=(st, r.get("id")); pid=r.get("id")
st,r=call("GET","/Patient/%s"%pid); out["read_patient"]=(st, r.get("name")[0]["given"][0])
st,r=call("GET","/Patient?name=Whitfield&gender=female"); out["search_patient"]=(st,[e["resource"]["id"] for e in r.get("entry",[])])
# 2. Observation: CEA, LOINC 20449-5, UCUM ng/mL
obs={"resourceType":"Observation","status":"final","category":[{"coding":[{"system":"http://terminology.hl7.org/CodeSystem/observation-category","code":"laboratory"}]}],
 "code":{"coding":[{"system":"http://loinc.org","code":"20449-5","display":"Carcinoembryogenic antigen [Mass/volume] in Serum or Plasma"}]},
 "subject":{"reference":"Patient/%s"%pid},
 "effectiveDateTime":"2026-10-20T09:30:00-04:00",
 "valueQuantity":{"value":8.4,"unit":"ng/mL","system":"http://unitsofmeasure.org","code":"ng/mL"},
 "referenceRange":[{"low":{"value":0,"unit":"ng/mL","system":"http://unitsofmeasure.org","code":"ng/mL"},
                    "high":{"value":5,"unit":"ng/mL","system":"http://unitsofmeasure.org","code":"ng/mL"}}]}
st,r=call("POST","/Observation",obs); out["create_observation"]=(st, r.get("id")); oid=r.get("id")
st,r=call("GET","/Observation?code=http://loinc.org|20449-5"); out["search_obs_loinc"]=(st,[e["resource"]["id"] for e in r.get("entry",[])])
st,r=call("GET","/Observation?category=laboratory&value-quantity=gt5"); out["search_obs_valuegt5"]=(st,[e["resource"]["id"] for e in r.get("entry",[])])
# 3. Binary + DocumentReference
note=b"SYNTHETIC CT REPORT - BALM L1 TEST ONLY. No real patient. Findings: two indeterminate pulmonary nodules, left lobe.\n"
import base64
st,r=call("POST","/Binary?_summary=false" if False else "/Binary", None) if False else (None,None)
# Binary POST needs raw body; do it manually
import urllib.request as ur
req=ur.Request(F+"/Binary",data=note,method="POST",headers={"Authorization":"Bearer "+tok,"Content-Type":"text/plain"})
resp=ur.urlopen(req); binres=json.loads(resp.read().decode()); bid=binres["id"]
out["create_binary"]=(resp.status,bid)
dref={"resourceType":"DocumentReference","status":"current",
 "type":{"coding":[{"system":"http://loinc.org","code":"11488-6","display":"Radiology report"}]},
 "subject":{"reference":"Patient/%s"%pid},
 "content":[{"attachment":{"contentType":"text/plain","url":"Binary/%s"%bid,"title":"synthetic CT report"}}]}
st,r=call("POST","/DocumentReference",dref); out["create_documentreference"]=(st, r.get("id")); did=r.get("id")
st,r=call("GET","/DocumentReference?subject=Patient/%s"%pid); out["search_docref_by_subject"]=(st,[e["resource"]["id"] for e in r.get("entry",[])])
# 4. Provenance pointing at the Observation
prov={"resourceType":"Provenance",
 "activity":{"coding":[{"system":"http://terminology.hl7.org/CodeSystem/provenance-activity","code":"data-collection"}]},
 "recorded":datetime.datetime.now().astimezone().isoformat(),
 "agent":[{"type":[{"coding":[{"system":"http://terminology.hl7.org/CodeSystem/provenance-participant-type","code":"author"}]}],
           "who":{"reference":"Practitioner/dd6ca593-45a8-4f4d-abfb-07dcbaa59905","display":"Synthetic Admin"}}],
 "text":{"status":"generated","div":"<div xmlns=\"http://www.w3.org/1999/xhtml\">Synthetic provenance for BALM L1 test.</div>"},
 "target":[{"reference":"Observation/%s"%oid}]}
st,r=call("POST","/Provenance",prov); out["create_provenance"]=(st, r.get("id")); prid=r.get("id")
st,r=call("GET","/Provenance/%s"%prid); out["read_provenance"]=(st,[t["reference"] for t in r.get("target",[])])
st,r=call("GET","/Provenance?target=Observation/%s"%oid); out["search_provenance_by_target"]=(st,[e["resource"]["id"] for e in r.get("entry",[])])
json.dump(out,open("outputs/fhir-crud-results.json","w"),indent=1) if __import__('os').path.isdir("outputs") else (__import__('os').mkdir("outputs"),json.dump(out,open("outputs/fhir-crud-results.json","w"),indent=1))
for k,v in out.items(): print(k,"=>",v)
