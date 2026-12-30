# Generates 4 synthetic medical PDFs + ground_truth.json (S1-L6, synthetic only).
import json, os
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from loinc_map import LAB_MAP

OUT = os.path.dirname(os.path.abspath(__file__))
styles = getSampleStyleSheet()

CBC_ROWS = [("White Blood Cell Count","8.9"),("Hemoglobin","11.2"),("Hematocrit","34.1"),
            ("Platelet Count","412"),("Neutrophils, Absolute","5.1"),
            ("Lymphocytes, Absolute","2.3"),("Carcinoembryonic Antigen (CEA)","9.4")]
CMP_ROWS = [("Sodium","139"),("Potassium","4.1"),("Chloride","103"),
            ("Carbon Dioxide, Total","26"),("Urea Nitrogen (BUN)","14"),("Creatinine","0.8"),
            ("Glucose","96"),("Calcium","9.2"),("Total Protein","6.8"),("Albumin","3.5"),
            ("Bilirubin, Total","0.6"),("Alanine Aminotransferase (ALT)","22"),
            ("Aspartate Aminotransferase (AST)","25"),("Alkaline Phosphatase","78")]

def flag(name, val):
    lo, hi = LAB_MAP[name][3], LAB_MAP[name][4]
    v = float(val)
    return "H" if v > hi else ("L" if v < lo else "")

def lab_pdf(path, title, rows):
    doc = SimpleDocTemplate(path, pagesize=letter)
    els = [Paragraph("MERCY REGIONAL SYNTHETIC MEDICAL CENTER", styles["Title"]),
           Paragraph(title, styles["Heading1"]),
           Paragraph("Patient: Dana Whitfield (SYNTHETIC)   MRN: 000-SYN-0001   DOB: 1965-04-12", styles["Normal"]),
           Paragraph("Collected: 2026-10-12 07:15   Received: 2026-10-12 08:02   Reported: 2026-10-12 11:40", styles["Normal"]),
           Spacer(1, 0.2*inch)]
    data = [["Test","Result","Unit","Reference Range","Flag"]]
    for name, val in rows:
        m = LAB_MAP[name]
        data.append([name, val, m[2], f"{m[3]:g}-{m[4]:g}", flag(name, val)])
    t = Table(data, colWidths=[2.6*inch,0.9*inch,0.9*inch,1.4*inch,0.6*inch])
    t.setStyle(TableStyle([("GRID",(0,0),(-1,-1),0.5,colors.black),
                           ("BACKGROUND",(0,0),(-1,0),colors.whitesmoke),
                           ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),
                           ("FONTSIZE",(0,0),(-1,-1),9)]))
    els.append(t)
    els.append(Spacer(1, 0.2*inch))
    els.append(Paragraph("Reviewed by: Dr. A. Synthetic, MD (CLIA #00S0000000)", styles["Normal"]))
    doc.build(els)

def text_pdf(path, title, headings, paras):
    doc = SimpleDocTemplate(path, pagesize=letter)
    els = [Paragraph(title, styles["Title"]), Spacer(1, 0.15*inch)]
    for h in headings:
        els.append(Paragraph(h, styles["Heading1"]))
        els.append(Paragraph(paras[h], styles["Normal"]))
        els.append(Spacer(1, 0.12*inch))
    doc.build(els)

lab_pdf(os.path.join(OUT,"doc1_lab_cbc_cea.pdf"), "LABORATORY REPORT - CBC WITH DIFFERENTIAL AND CEA", CBC_ROWS)
lab_pdf(os.path.join(OUT,"doc4_lab_cmp.pdf"), "LABORATORY REPORT - COMPREHENSIVE METABOLIC PANEL", CMP_ROWS)

text_pdf(os.path.join(OUT,"doc2_pathology.pdf"), "SURGICAL PATHOLOGY REPORT (SYNTHETIC)",
    ["SPECIMEN AND CLINICAL HISTORY","GROSS DESCRIPTION","MICROSCOPIC DESCRIPTION","SYNTHETIC DIAGNOSIS","NARRATIVE"],
    {"SPECIMEN AND CLINICAL HISTORY":"A: Sigmoid colon, resection. History: sigmoid adenocarcinoma identified on colonoscopy biopsy.",
     "GROSS DESCRIPTION":"Segment of sigmoid colon measuring 18.0 cm with an ulcerated mass measuring 4.2 x 3.1 x 1.4 cm located 22 cm from the distal resection margin.",
     "MICROSCOPIC DESCRIPTION":"Invasive adenocarcinoma, moderately differentiated, with lymphovascular invasion present. Tumor invades through the muscularis propria into pericolorectal tissues.",
     "SYNTHETIC DIAGNOSIS":"Sigmoid colon, resection: Invasive adenocarcinoma, moderately differentiated. Lymph nodes: 14 of 28 positive. Distal margin: negative (2.0 cm). Proximal margin: negative (10.5 cm). pT4aN2bM0 (Stage IIIC).",
     "NARRATIVE":"MMR protein expression is retained by immunohistochemistry (MLH1, PMS2, MSH2, MSH6 intact), consistent with microsatellite stability. Recommended: correlate with molecular testing for KRAS status."})

text_pdf(os.path.join(OUT,"doc3_ct_report.pdf"), "CT CHEST / ABDOMEN / PELVIS WITH CONTRAST (SYNTHETIC)",
    ["EXAM","INDICATION","TECHNIQUE","FINDINGS","IMPRESSION"],
    {"EXAM":"CT Chest, Abdomen and Pelvis with IV contrast. Date: 2026-10-05.",
     "INDICATION":"Rising CEA, rule out metastatic disease.",
     "TECHNIQUE":"Axial imaging performed after IV contrast administration. Coronal and sagittal reformats reviewed.",
     "FINDINGS":"Lungs: two pulmonary nodules, right upper lobe 8 mm and left lower lobe 6 mm, both solid. Liver: no focal lesion. No ascites. Colorectal surgical anastomosis appears intact. No pathologic adenopathy.",
     "IMPRESSION":"1. Two new solid pulmonary nodules, suspicious for metastases. 2. No abdominal or pelvic recurrence identified."})

gt = {"synthetic": True,
  "docs": {
    "doc1_lab_cbc_cea.pdf": {"type":"table","pages":1,"table_rows":[{"name":n,"value":v,"unit":LAB_MAP[n][2],"ref":f"{LAB_MAP[n][3]:g}-{LAB_MAP[n][4]:g}","flag":flag(n,v)} for n,v in CBC_ROWS]},
    "doc4_lab_cmp.pdf":     {"type":"table","pages":1,"table_rows":[{"name":n,"value":v,"unit":LAB_MAP[n][2],"ref":f"{LAB_MAP[n][3]:g}-{LAB_MAP[n][4]:g}","flag":flag(n,v)} for n,v in CMP_ROWS]},
    "doc2_pathology.pdf":   {"type":"narrative","pages":1,"headings":["SPECIMEN AND CLINICAL HISTORY","GROSS DESCRIPTION","MICROSCOPIC DESCRIPTION","SYNTHETIC DIAGNOSIS","NARRATIVE"]},
    "doc3_ct_report.pdf":   {"type":"narrative","pages":1,"headings":["EXAM","INDICATION","TECHNIQUE","FINDINGS","IMPRESSION"]}},
  "expected_observations":[{"name":n,"value":float(v),"loinc":LAB_MAP[n][0],"ucum":LAB_MAP[n][2],"low":LAB_MAP[n][3],"high":LAB_MAP[n][4]} for n,v in CBC_ROWS+CMP_ROWS]}
with open(os.path.join(OUT,"ground_truth.json"),"w") as f: json.dump(gt,f,indent=1)
print("generated:", *[p for p in sorted(os.listdir(OUT)) if p.endswith(('.pdf','.json'))])
