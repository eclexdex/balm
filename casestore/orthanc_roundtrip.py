import json, urllib.request, hashlib, pydicom
O="http://127.0.0.1:18899"
def g(p, raw=False):
    with urllib.request.urlopen(O+p, timeout=15) as r: 
        d=r.read()
        return d if raw else json.loads(d)
patients=g("/patients")
assert patients, "no patients in orthanc"
pt=g("/patients/"+patients[0])
st=g("/studies/"+pt["Studies"][0])
print("Patient MainDicomTags:", st["MainDicomTags"].get("PatientID"), "| StudyUID:", st["MainDicomTags"].get("StudyInstanceUID"))
inst=g("/series/"+st["Series"][0])["Instances"][0]
raw=g("/instances/"+inst+"/file", raw=True)
open("retrieved.dcm","wb").write(raw)
h1=hashlib.sha256(open("synthetic.dcm","rb").read()).hexdigest()
h2=hashlib.sha256(raw).hexdigest()
print("orig sha256:",h1); print("ret  sha256:",h2)
a=pydicom.dcmread("synthetic.dcm"); b=pydicom.dcmread("retrieved.dcm")
tags_ok=all(getattr(a,k)==getattr(b,k) for k in ["PatientID","StudyInstanceUID","SeriesInstanceUID","SOPInstanceUID"])
print("byte-identical:", h1==h2, "| tags equal:", tags_ok, "| pixels equal:", a.PixelData==b.PixelData)
json.dump({"orthanc_instance_id":inst,"byte_identical":h1==h2,"tags_equal":tags_ok,"pixels_equal":a.PixelData==b.PixelData}, open("outputs/orthanc-result.json","w"), indent=1)
