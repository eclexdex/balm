#!/usr/bin/env python3
"""Loopback-only, first-party static shell and subject-scoped spine proxy. Stdlib only.
Service secrets are environment-only. Subject sessions live in RAM, never files.
"""
import json, math, os, re, secrets, struct, threading, time, zlib
from pathlib import Path
from ipaddress import ip_address
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlsplit, parse_qs, urlencode
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
ROOT=Path(__file__).resolve().parent
PORT=18916
SESSIONS={}
LOCK=threading.RLock()
PORTS={'door':18913,'consent':18910,'runtime':18911,'interview':18914,'records':18915}
# INTAKE-WIRE covenant law: every lane hop is loopback-local. LANE_HOST is the single lane base and
# must stay a loopback address (asserted below at import/start; upstream() refuses any non-loopback
# lane base). Interview answers are subject speech and never leave this machine.
LANE_HOST='127.0.0.1'
if not ip_address(LANE_HOST).is_loopback:
    raise RuntimeError('lane base_url must stay loopback-local (covenant: interview speech never leaves the box)')
OPENER=build_opener(ProxyHandler({}))
class Fault(Exception):
    def __init__(self,status,message): self.status=status; self.message=message

def upstream(service,path,method='GET',body=None,token=None):
    if service not in PORTS or not path.startswith('/') or path.startswith('//'): raise Fault(400,'Invalid upstream')
    if not ip_address(LANE_HOST).is_loopback: raise Fault(500,'lane base_url is not loopback; refusing to proxy')
    headers={'Accept':'application/json'}
    if token: headers['Authorization']='Bearer '+token
    raw=None
    if body is not None: raw=json.dumps(body).encode(); headers['Content-Type']='application/json'
    req=Request(f'http://{LANE_HOST}:{PORTS[service]}'+path,data=raw,headers=headers,method=method)
    try:
        with OPENER.open(req,timeout=100 if service=='interview' else 25) as r: return r.status,json.loads(r.read(2_000_000))
    except HTTPError as e:
        try: obj=json.loads(e.read(100_000))
        except (ValueError,UnicodeError): obj={'error':'Upstream rejected the request'}
        return e.code,obj
    except (URLError,TimeoutError,OSError,ValueError): raise Fault(503,f'{service} unavailable; nothing is marked complete')

def checked(service,path,method='GET',body=None,token=None):
    status,obj=upstream(service,path,method,body,token)
    if status>=400: raise Fault(status,obj.get('detail',obj.get('error','Upstream failed')) if isinstance(obj,dict) else 'Upstream failed')
    return status,obj

def service_key(name):
    token=os.environ.get(name+'_TOKEN','')
    if not token: raise Fault(503,name.lower()+' server credential unavailable')
    return token

def records_ingest(case_id,patient_ref,doc_type,text):
    # ERRATA-2 §4: records :18915 takes text/plain + query params, RECORDS_TOKEN server-side only.
    q=urlencode({'case_id':case_id,'patient_ref':patient_ref,'doc_type':doc_type})
    req=Request('http://127.0.0.1:18915/ingest?'+q,data=text.encode(),method='POST',headers={'Content-Type':'text/plain; charset=utf-8','Accept':'application/json','Authorization':'Bearer '+service_key('RECORDS')})
    try:
        with OPENER.open(req,timeout=240) as r: return r.status,json.loads(r.read(4_000_000))
    except HTTPError as e:
        try: obj=json.loads(e.read(100_000))
        except (ValueError,UnicodeError): obj={'error':'Records rejected the request'}
        return e.code,obj
    except (URLError,TimeoutError,OSError,ValueError): raise Fault(503,'records unavailable; nothing is marked complete')

def records_intake(case_id,patient_ref,subject_mode,doc_id,data,media_type):
    # G-2: binary evidence path — raw document bytes streamed to records :18915 POST /intake
    # (magic-byte sniffed there: png/jpeg/pdf/dicom/...). Vision latency spikes measured 7-25 s
    # warm with rare >120 s events, so the budget mirrors records_ingest at 240 s.
    q=urlencode({'case_id':case_id,'patient_ref':patient_ref,'subject_mode':subject_mode,'doc_id':doc_id,**({'media_type':media_type} if media_type else {})})
    req=Request('http://127.0.0.1:18915/intake?'+q,data=data,method='POST',headers={'Content-Type':media_type or 'application/octet-stream','Accept':'application/json','Authorization':'Bearer '+service_key('RECORDS')})
    try:
        with OPENER.open(req,timeout=240) as r: return r.status,json.loads(r.read(4_000_000))
    except HTTPError as e:
        try: obj=json.loads(e.read(100_000))
        except (ValueError,UnicodeError): obj={'error':'Records rejected the request'}
        return e.code,obj
    except (URLError,TimeoutError,OSError,ValueError): raise Fault(503,'records unavailable; nothing is marked complete')

def multipart_file(data,ctype):
    # Stdlib multipart split for the G-2 file-picker path: returns (file_bytes, fields, filename).
    # Binary-safe: only the transport CRLF immediately before each boundary is stripped.
    m=re.search(r'boundary="?([^";]+)"?',ctype)
    if not m: raise Fault(400,'Missing multipart boundary')
    delim=b'--'+m.group(1).encode()
    fields={};file=None;filename=''
    for part in data.split(delim)[1:-1]:
        part=part[2:] if part.startswith(b'\r\n') else part.lstrip(b'\r\n')
        head,sep,content=part.partition(b'\r\n\r\n')
        if not sep: continue
        if content.endswith(b'\r\n'): content=content[:-2]
        nm=re.search(rb'name="([^"]*)"',head);fn=re.search(rb'filename="([^"]*)"',head)
        if fn and fn.group(1):
            file=content;filename=fn.group(1).decode('utf-8','replace')
        elif nm: fields[nm.group(1).decode('utf-8','replace')]=content.decode('utf-8','replace')
    if file is None: raise Fault(422,'Multipart body carried no file part')
    return file,fields,filename

def records_points(res,ts):
    # Map the LIVE /ingest shape onto the frozen MOCKS.md timeline-point shape (exact keys).
    obs=res.get('observations') or []; pts=[]
    for i,it in enumerate(res.get('items') or []):
        pts.append({'id':f"{res.get('ingest_id')}-{i+1}",'ts':ts,'label':str(it.get('name','')),'kind':'observed','value':it.get('value'),'unit':it.get('unit'),
                    'evidence_ref':obs[i] if i<len(obs) else res.get('document_reference'),
                    'source':{'title':f"{res.get('document_reference')} (ingested {ts}; two-voter confirmed)",'text':str(it.get('source_span') or it.get('span') or it.get('source') or '')[:600]}})
    return pts

ORTHANC_URL='http://127.0.0.1:18920'
IMAGING_CACHE={}; IMAGING_TTL=60.0
IMAGING_MAX_BYTES=64_000_000
IMAGING_POLARITY={}   # series_id -> (ts,'MONOCHROME1'|'MONOCHROME2'|None) — VIEWER-FIX F-VQA-05

def png_parse(data):
    # Minimal grayscale PNG decoder (color type 0, depth 8|16, no interlace):
    # unfilter all five PNG filter types. Raises Fault on any other variant.
    if not data.startswith(b'\x89PNG\r\n\x1a\n'): raise Fault(502,'Imaging store emitted non-PNG bytes')
    pos=8; w=h=depth=None; idat=b''
    while pos+8<=len(data):
        ln=struct.unpack('>I',data[pos:pos+4])[0]; typ=data[pos+4:pos+8]; chunk=data[pos+8:pos+8+ln]; pos+=12+ln
        if typ==b'IHDR':
            w,h,depth,ct,comp,filt,inter=struct.unpack('>IIBBBBB',chunk)
            if ct!=0 or depth not in (8,16) or inter!=0: raise Fault(502,'Imaging store PNG variant unsupported')
        elif typ==b'IDAT': idat+=chunk
        elif typ==b'IEND': break
    if not w or not idat: raise Fault(502,'Imaging store PNG truncated')
    full=zlib.decompress(idat); bpp=2 if depth==16 else 1; stride=w*bpp
    out=bytearray(); prev=bytearray(stride)
    for y in range(h):
        off=y*(stride+1); f=full[off]; line=bytearray(full[off+1:off+1+stride])
        if f==1:
            for i in range(bpp,stride): line[i]=(line[i]+line[i-bpp])&0xFF
        elif f==2:
            for i in range(stride): line[i]=(line[i]+prev[i])&0xFF
        elif f==3:
            for i in range(stride): line[i]=(line[i]+((line[i-bpp] if i>=bpp else 0)+prev[i])//2)&0xFF
        elif f==4:
            for i in range(stride):
                a=line[i-bpp] if i>=bpp else 0; b=prev[i]; c=prev[i-bpp] if i>=bpp else 0
                p=a+b-c; pa=abs(p-a); pb=abs(p-b); pc=abs(p-c)
                line[i]=(line[i]+(a if (pa<=pb and pa<=pc) else (b if pb<=pc else c)))&0xFF
        elif f!=0: raise Fault(502,'Imaging store PNG filter unsupported')
        out+=line; prev=line
    return w,h,depth,bytes(out)

def png_gray8(w,h,raw8):
    # Minimal grayscale 8-bit PNG encoder (filter 0) for LUT output.
    def chunk(t,d): return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xFFFFFFFF)
    scan=b''.join(b'\x00'+bytes(raw8[y*w:(y+1)*w]) for y in range(h))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,0,0,0,0))+chunk(b'IDAT',zlib.compress(scan,6))+chunk(b'IEND',b'')

def imaging_lut_table(depth,center,width):
    # DICOM-style linear VOI: lo=c-0.5-(w-1)/2, hi=lo+w-1; width<=1 -> binary threshold.
    # PS3.3 C.8.1.1.1 maps MODL <= lo (INCLUSIVE) to black — VIEWER-FIX F-VQA-03 aligned the
    # threshold branch to the standard (was v<lo, flipping exactly the boundary value whenever
    # lo landed on an integer; client voi() already used <= and the linear branch is value-identical).
    lo=center-0.5-(width-1)/2.0; hi=lo+width-1
    if width<=1: return bytes(0 if v<=lo else 255 for v in range(256 if depth==8 else 65536))
    def one(v):
        if v<=lo: return 0
        if v>=hi: return 255
        return int(round((v-lo)*255.0/(width-1)))
    return bytes(one(v) for v in range(256 if depth==8 else 65536))

def imaging_apply_lut(png_bytes,center,width):
    # Bridge-owned linear VOI window/level: the deployed store build (Orthanc
    # 1.13.0 core) renders PNG and ignores windowing query params (measured),
    # so wl= is implemented here on the store's raw 16-bit source PNG.
    w,h,depth,raw=png_parse(png_bytes); n=w*h
    table=imaging_lut_table(depth,center,width)
    if depth==16:
        vals=struct.unpack('>%dH'%n,raw[:2*n])
        out=bytes(map(table.__getitem__,vals))
    else: out=bytes(map(table.__getitem__,raw[:n]))
    return png_gray8(w,h,out)

IMAGING_SERIES=re.compile(r'[0-9a-f]{32,64}')

def orthanc(path,method='GET',data=None,ctype='application/json',binary=False,timeout=60):
    # VIEWER-BRIDGE: Orthanc-real :18920 REST. Env-only optional bearer.
    headers={'Accept':'*/*' if binary else 'application/json'}
    if data is not None: headers['Content-Type']=ctype
    token=os.environ.get('ORTHANC_TOKEN','')
    if token: headers['Authorization']='Bearer '+token
    req=Request(ORTHANC_URL+path,data=data,headers=headers,method=method)
    try:
        with OPENER.open(req,timeout=timeout) as r:
            body=r.read(IMAGING_MAX_BYTES)
            return r.status,(body if binary else json.loads(body))
    except HTTPError as e:
        try: obj=json.loads(e.read(100_000))
        except (ValueError,UnicodeError): obj={'error':'Orthanc rejected the request'}
        return e.code,obj
    except (URLError,TimeoutError,OSError,ValueError): raise Fault(503,'imaging store unavailable; nothing is marked complete')

def imaging_get(path):
    # Cached (60s) JSON GET. None when the store answers 404 (item absent);
    # transport failures raise a clean 503; other store errors raise 502.
    now=time.time()
    with LOCK:
        hit=IMAGING_CACHE.get(path)
        if hit and now-hit[0]<IMAGING_TTL: return hit[1]
    st,obj=orthanc(path)
    if st==200:
        with LOCK: IMAGING_CACHE[path]=(now,obj)
        return obj
    if st==404: return None
    raise Fault(502,'Imaging store rejected the request')

def imaging_instance_frames(mdt):
    try: return max(1,int(str(mdt.get('NumberOfFrames','1') or '1')))
    except (TypeError,ValueError): return 1

def imaging_series_instances(series_id):
    obj=imaging_get('/series/'+series_id+'/instances?expand') or []
    def num(it):
        try: return int(str(it.get('MainDicomTags',{}).get('InstanceNumber','') or '0'))
        except (TypeError,ValueError): return 0
    return sorted(obj,key=num)

def imaging_series_photometric(series_id,insts):
    # VIEWER-FIX F-VQA-05. This Orthanc build (1.13.0, probed 2026-11-03) exposes no
    # PhotometricInterpretation in MainDicomTags, /tags/{name} or /header (dataset tags absent;
    # only file-meta enumerates). Its two render paths carry the truth empirically:
    # /preview applies the presentation transform (a MONOCHROME1 instance arrives DISPLAY-INVERTED,
    # probe-verified top/bottom halves) while /image-uint16 serves raw stored values. The sign of
    # the covariance between the two byte streams therefore identifies the presentation polarity.
    # Returns 'MONOCHROME1' when the store DISPLAYS reversed relative to raw (the client applies
    # one presentation invert to raw-polarity frames), 'MONOCHROME2' when display tracks raw,
    # None when undecidable (colour preview, flat frame, fetch/parse failure). Cached like the
    # JSON store reads (TTL 60s, same lock discipline).
    now=time.time()
    with LOCK:
        hit=IMAGING_POLARITY.get(series_id)
        if hit and now-hit[0]<IMAGING_TTL: return hit[1]
    val=None
    try:
        if insts:
            iid=insts[0]['ID']
            st1,raw16=orthanc('/instances/%s/frames/0/image-uint16'%iid,binary=True)
            st2,pv=orthanc('/instances/%s/frames/0/preview'%iid,binary=True)
            if st1==200 and st2==200 and isinstance(raw16,bytes) and isinstance(pv,bytes):
                w,h,depth,rawb=png_parse(raw16)
                w2,h2,d2,pvb=png_parse(pv)
                if depth==16 and d2==8 and (w2,h2)==(w,h) and w*h>16:
                    n=min(w*h,len(pvb))
                    vals=list(struct.unpack('>%dH'%n,rawb[:2*n]))
                    vmin,vmax=min(vals),max(vals)
                    if vmax>vmin:
                        ps=list(pvb[:n])
                        mv=sum(vals)/n; mp=sum(ps)/n
                        cov=sum((vals[i]-mv)*(ps[i]-mp) for i in range(n))
                        if cov<0: val='MONOCHROME1'
                        elif cov>0: val='MONOCHROME2'
    except Fault: val=None
    with LOCK: IMAGING_POLARITY[series_id]=(now,val)
    return val

def imaging_frame_headers(photometric,path_kind):
    # Byte-polarity declaration for frame responses (client consumes x-photometric in
    # decodeFrameBytes). 'raw' paths (uint16 samples; bridge-LUT windowed PNG) carry RAW polarity
    # -> declare the source PHI. The store 'preview' path arrives ALREADY display-polarized
    # (presentation transform applied server-side) -> declare MONOCHROME2 for M1 sources so the
    # client renders those bytes without a second inversion. None -> header omitted; the client
    # falls back to the manifest photometric.
    if path_kind=='preview':
        return {'X-Photometric':'MONOCHROME2'} if photometric=='MONOCHROME1' else {}
    return {'X-Photometric':photometric} if photometric else {}

def imaging_series_manifest(series_id):
    meta=imaging_get('/series/'+series_id)
    if meta is None: return None
    insts=imaging_series_instances(series_id)
    frames=sum(imaging_instance_frames(it.get('MainDicomTags',{})) for it in insts)
    tags=meta.get('MainDicomTags',{})
    m={'id':series_id,
       'modality':str(tags.get('Modality','') or ''),
       'desc':str(tags.get('SeriesDescription','') or ''),
       'series_number':tags.get('SeriesNumber'),
       'instances':len(insts),
       'frames':frames,
       'thumb_frame':{'series':series_id,'frame':0,'href':'/api/imaging/series/'+series_id+'/frames/0'}}
    phi=imaging_series_photometric(series_id,insts)
    if phi: m['photometric']=phi   # F-VQA-05: presentation polarity for the viewer
    return m

def imaging_study_manifest(study_id):
    sd=imaging_get('/studies/'+study_id)
    if sd is None: raise Fault(404,'Study not found in imaging store')
    pid=sd.get('ParentPatient','')
    ptags=(imaging_get('/patients/'+pid) or {}).get('MainDicomTags',{}) if pid else {}
    return {'study':study_id,
            'date':str(sd.get('MainDicomTags',{}).get('StudyDate','') or ''),
            'description':str(sd.get('MainDicomTags',{}).get('StudyDescription','') or ''),
            'patient':{'orthanc_id':pid,'patient_id':str(ptags.get('PatientID','') or '')},
            'series':[m for m in (imaging_series_manifest(sid) for sid in sd.get('Series',[])) if m]}

def imaging_studies():
    st,pids=orthanc('/patients')
    if st!=200 or not isinstance(pids,list): raise Fault(502,'Imaging store rejected the request')
    out=[]
    for pid in pids:
        for sid in (imaging_get('/patients/'+pid) or {}).get('Studies',[]):
            m=imaging_study_manifest(sid)
            m['series_count']=len(m['series'])
            out.append(m)
    out.sort(key=lambda s:(s['date'],s['study']),reverse=True)
    return {'service':'imaging','ok':True,'count':len(out),'studies':out}

def imaging_compare(a,b):
    sa=imaging_study_manifest(a); sb=imaging_study_manifest(b)
    if sa['patient']['orthanc_id']!=sb['patient']['orthanc_id']:
        return {'comparable':False,'reason':'patient-mismatch','then':None,'now':None,'pairs':[],
                'note':'Studies belong to different patients; nothing is paired.'}
    da,db=sa['date'],sb['date']
    if da and db and da!=db: then,now,order=(sa,sb,'by-study-date') if da<db else (sb,sa,'by-study-date')
    else: then,now,order=sa,sb,'as-requested'
    pairs=[]; un_then=list(then['series']); un_now=list(now['series'])
    for s in list(un_then):
        cand=[t for t in un_now if t['modality'] and t['modality']==s['modality']]
        if not cand: continue
        pick=None
        if s['desc']:
            dl=s['desc'].strip().lower()
            dm=[t for t in cand if t['desc'] and t['desc'].strip().lower()==dl]
            if dm: pick=dm[0]
        if pick is None and len(cand)==1: pick=cand[0]
        if pick is None: continue
        pairs.append({'modality':s['modality'],
                      'then':{'series':s['id'],'frames':s['frames'],'desc':s['desc'],'href':s['thumb_frame']['href']},
                      'now':{'series':pick['id'],'frames':pick['frames'],'desc':pick['desc'],'href':pick['thumb_frame']['href']},
                      'frame_sync':{'synced_frames':min(s['frames'],pick['frames'])}})
        un_then.remove(s); un_now.remove(pick)
    slim=lambda s:{'study':s['study'],'date':s['date'],'description':s['description']}
    if not pairs:
        return {'comparable':False,'reason':'no-common-modality','then':slim(then),'now':slim(now),'pairs':[],
                'note':'Same patient but no alignable series (no shared modality with a unique pick).'}
    return {'comparable':True,'order':order,'then':slim(then),'now':slim(now),'pairs':pairs,
            'unpaired_then':[{'id':s['id'],'modality':s['modality']} for s in un_then],
            'unpaired_now':[{'id':s['id'],'modality':s['modality']} for s in un_now]}

def imaging_parse_wl(query):
    q=parse_qs(query)
    if 'wl' not in q: return None,q
    m=re.fullmatch(r'\s*(-?[0-9.]+)\s*,\s*(-?[0-9.]+)\s*',q['wl'][0])
    if not m: raise Fault(422,'wl must be center,width numeric')
    try: c=float(m.group(1)); w=float(m.group(2))
    except ValueError: raise Fault(422,'wl must be center,width numeric')
    if not (math.isfinite(c) and math.isfinite(w) and w>0): raise Fault(422,'wl center,width must be finite; width positive')
    return (c,w),q


class Handler(BaseHTTPRequestHandler):
    server_version='BALM-shell/1.0'
    def log_message(self,*args): pass  # never log queries, bodies, cookies, or bearer headers
    def reply(self,status,obj,ctype='application/json',cookie=None,extra=None):
        data=json.dumps(obj).encode() if ctype=='application/json' else obj
        self.send_response(status)
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
        if extra:
            for k,v in extra.items(): self.send_header(k,v)
        if cookie: self.send_header('Set-Cookie',cookie)
        self.end_headers()
        if self.command!='HEAD': self.wfile.write(data)
    def get_session(self):
        cookie=SimpleCookie()
        try: cookie.load(self.headers.get('Cookie','')); sid=cookie['balm_shell_session'].value
        except (KeyError,ValueError): raise Fault(401,'Register a subject first')
        with LOCK: session=SESSIONS.get(sid)
        if not session or session['expires']<time.time(): raise Fault(401,'Session expired; register again')
        return sid,session
    def imaging_dispatch(self,route,query):
        if route=='/studies': return self.reply(200,imaging_studies())
        m=re.fullmatch(r'/series/([0-9a-f-]{32,64})/frames/(\d+)',route)
        if m:
            series_id,idx_s=m.group(1),m.group(2); idx=int(idx_s)
            insts=imaging_series_instances(series_id)
            if not insts: raise Fault(404,'Series not found or empty in imaging store')
            run=0; chosen=None; total=0
            for it in insts:
                nf=imaging_instance_frames(it.get('MainDicomTags',{})); total+=nf
                if chosen is None and idx<run+nf: chosen=(it['ID'],idx-run)
                run+=nf
            if chosen is None: raise Fault(404,'Frame out of range (%d frames in series)'%total)
            iid,local=chosen
            wl,q=imaging_parse_wl(query)
            fmt=(q.get('format') or ['png'])[0]
            if fmt not in ('png','uint16'): raise Fault(422,'format must be png or uint16 (jpeg unsupported by the deployed imaging store build)')
            phi=imaging_series_photometric(series_id,insts)   # F-VQA-05: byte-polarity declaration
            if fmt=='uint16' or wl:
                # Raw 16-bit source. Explicit uint16 serves it untouched (client-side LUT
                # wins over wl); otherwise wl applies the bridge-owned linear VOI here
                # (store build ignores windowing params - measured vs Orthanc 1.13.0).
                st,body=orthanc('/instances/%s/frames/%d/image-uint16'%(iid,local),binary=True)
                if st!=200 or not isinstance(body,bytes): raise Fault(502,'Imaging store rejected the frame render')
                if wl and fmt!='uint16': body=imaging_apply_lut(body,wl[0],wl[1])
                ctype='image/png'
                return self.reply(200,body,ctype=ctype,extra=imaging_frame_headers(phi,'raw'))
            else:
                st,body=orthanc('/instances/%s/frames/%d/preview'%(iid,local),binary=True)
                if st!=200 or not isinstance(body,bytes): raise Fault(502,'Imaging store rejected the frame render')
                ctype='image/png'
                return self.reply(200,body,ctype=ctype,extra=imaging_frame_headers(phi,'preview'))
        m=re.fullmatch(r'/compare/([0-9a-f-]{32,64})/([0-9a-f-]{32,64})',route)
        if m: return self.reply(200,imaging_compare(m.group(1),m.group(2)))
        raise Fault(404,'Imaging route not found')

    def do_GET(self): self.dispatch()
    def do_POST(self): self.dispatch()
    def do_HEAD(self): self.dispatch()
    def do_OPTIONS(self): self.reply(405,{'error':'No cross-origin access'})
    def dispatch(self):
        try:
            host=self.headers.get('Host','')
            if host not in {f'127.0.0.1:{PORT}',f'localhost:{PORT}'}: raise Fault(400,'Loopback host only')
            url=urlsplit(self.path); path=url.path
            if self.command=='POST':
                if self.headers.get('Origin') not in (None,'http://'+host): raise Fault(403,'Same-origin only')
                if self.headers.get('Sec-Fetch-Site')=='cross-site': raise Fault(403,'Same-origin only')
                ctype=self.headers.get('Content-Type','')
                size=int(self.headers.get('Content-Length','0'))
                if path=='/api/records/intake':
                    # G-2 binary evidence path: one document per request, raw bytes or multipart.
                    if size<0 or size>26_214_400: raise Fault(413,'File too large (25 MB limit)')
                    try: raw=self.rfile.read(size)
                    except OSError: raise Fault(400,'Body unreadable')
                    body={'__raw':raw,'__ctype':ctype}
                else:
                    if not ctype.startswith('application/json'): raise Fault(415,'JSON required')
                    if size<0 or size>16384: raise Fault(413,'Body too large')
                    try: body=json.loads(self.rfile.read(size))
                    except (ValueError,UnicodeError): raise Fault(400,'Invalid JSON')
                    if not isinstance(body,dict): raise Fault(400,'JSON object required')
            else: body=None
            if path=='/health' and self.command=='GET': return self.reply(200,{'service':'spine-shell','ok':True,'subject_modes':['synthetic','real'],'synthetic_only':False,'bind':'127.0.0.1:18916'})
            if not path.startswith('/api/'):
                if self.command not in ('GET','HEAD'): raise Fault(405,'Read-only asset')
                rel='app/index.html' if path=='/' else path.lstrip('/')
                allowed=rel in ('app/index.html','app/v4.css','app/shell.css','app/shell-append.css','mock.json') or re.fullmatch(r'src/[a-z-]+\.js',rel)
                if not allowed: raise Fault(404,'Not found')
                file=ROOT/rel
                if not file.is_file() or not file.resolve().is_relative_to(ROOT): raise Fault(404,'Not found')
                ctype={'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8','.json':'application/json; charset=utf-8'}[file.suffix]
                return self.reply(200,file.read_bytes(),ctype)
            bits=path.split('/'); service=bits[2] if len(bits)>2 else ''; route='/'+'/'.join(bits[3:])
            if service not in PORTS and service!='imaging': raise Fault(404,'Unknown API')
            if service=='imaging':
                if self.command not in ('GET','HEAD'): raise Fault(405,'Imaging read only')
                if route=='/health':
                    st,obj=orthanc('/system')
                    if st!=200 or not isinstance(obj,dict): raise Fault(503,'imaging store unavailable; nothing is marked complete')
                    return self.reply(200,{'service':'imaging','ok':True,'orthanc':{'name':obj.get('Name'),'version':obj.get('Version'),'api':obj.get('ApiVersion')}})
                self.get_session()
                return self.imaging_dispatch(route,url.query)
            if self.command=='GET' and route=='/health' and service!='runtime':
                st,obj=upstream(service,route); return self.reply(st,obj)
            if self.command=='GET' and service=='runtime' and route=='/status':
                st,obj=upstream(service,route); return self.reply(st,obj)
            if service=='door' and route=='/register' and self.command=='POST':
                mode=body.get('subject_mode','synthetic')
                if mode not in ('synthetic','real'): raise Fault(422,'subject_mode must be synthetic or real')
                st,obj=checked('door','/register','POST',body,service_key('DOOR'))
                subject_token=obj.pop('door_token')
                obj.pop('consent_url',None); obj.pop('consent_url_expires_ts',None)  # shell signs via its scoped proxy
                sid=secrets.token_urlsafe(32)
                _,me=checked('door','/me',token=subject_token)
                me_mode=me.get('subject_mode') or ('synthetic' if me.get('synthetic_only') else 'real')
                if me['patient_ref']!=obj['patient_ref'] or me_mode!=mode or me.get('synthetic_only')!=(mode!='real'): raise Fault(502,'Registration readback mismatch')
                with LOCK:
                    expired=[k for k,v in SESSIONS.items() if v['expires']<time.time()]
                    for k in expired: del SESSIONS[k]
                    SESSIONS[sid]={'token':subject_token,'patient_ref':me['patient_ref'],'subject_id':me['subject_id'],'subject_mode':me_mode,'expires':time.time()+86400,'interviews':set()}
                return self.reply(st,obj,cookie=f'balm_shell_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400')
            sid,session=self.get_session(); subject=session['patient_ref']
            if body and 'subject_ref' in body and body['subject_ref']!=subject: raise Fault(403,'Subject mismatch')
            if service=='door':
                if (self.command,route) not in {('GET','/me'),('GET','/status'),('POST','/profile'),('POST','/logout'),('POST','/case')}: raise Fault(404,'Route not allowed')
                st,obj=upstream(service,route,self.command,body,session['token'])
                if route=='/me' and st==200: obj.pop('consent_url',None); obj.pop('consent_url_expires_ts',None)
                if route=='/logout' and st==200:
                    with LOCK: SESSIONS.pop(sid,None)
                return self.reply(st,obj)
            if service=='runtime':
                if self.command!='GET': raise Fault(405,'Runtime read only')
                if route=='/cases':
                    _,obj=checked('door','/status',token=session['token'])
                    if obj['total']!=len(obj['cases']): raise Fault(502,'Case count mismatch')
                    return self.reply(200,{'count':obj['total'],'cases':obj['cases']})
                if not re.fullmatch(r'/cases/BS-\d{8}-[0-9a-f]{4}',route): raise Fault(404,'Runtime route unpublished')
                st,obj=checked('runtime',route)
                if obj.get('patient_ref')!=subject: raise Fault(403,'Case not owned by this session')
                return self.reply(st,obj)
            if service=='consent':
                if self.command=='GET' and route in ('/consent','/gate/intake_complete'):
                    requested=parse_qs(url.query).get('subject_ref',[subject])[0]
                    if requested!=subject: raise Fault(403,'Subject mismatch')
                    st,obj=upstream(service,route+'?'+urlencode({'subject_ref':subject})); return self.reply(st,obj)
                if route=='/consent' and self.command=='POST':
                    # subject_mode is pinned to the REGISTERED session mode (server-side truth);
                    # a client cannot escalate a synthetic session into a real_self consent.
                    data=dict(body,subject_ref=subject,subject_mode=session.get('subject_mode','synthetic'))
                    st,obj=checked(service,route,'POST',data,service_key('CONSENT'))
                    _,record=checked(service,'/consent/'+obj['consent_id'])
                    if record!=obj['record'] or record['subject_ref']!=subject: raise Fault(502,'Consent readback mismatch')
                    # ERRATA-2 §2: registered+consented -> door provisions the runtime case (idempotent; non-fatal here)
                    try:
                        cst,cobj=upstream('door','/case','POST',{},session['token'])
                        obj['case']=cobj if cst<400 else None
                        if cst>=400: obj['case_error']={'status':cst,'detail':cobj.get('detail') if isinstance(cobj,dict) else None}
                    except Fault as e: obj['case']=None; obj['case_error']={'status':e.status,'detail':e.message}
                    return self.reply(st,obj)
                match=re.fullmatch(r'/consent/(CN-\d{8}-[0-9a-f]{4})(/revoke|/history)?',route)
                if not match: raise Fault(404,'Route not allowed')
                _,record=checked(service,'/consent/'+match[1])
                if record['subject_ref']!=subject: raise Fault(403,'Consent not owned by this session')
                if self.command=='POST' and match[2]!='/revoke': raise Fault(405,'Method not allowed')
                if self.command=='GET' and match[2]=='/revoke': raise Fault(405,'Method not allowed')
                st,obj=upstream(service,route,self.command,body,service_key('CONSENT') if self.command=='POST' else None)
                return self.reply(st,obj)
            if service=='interview':
                if self.command=='POST':
                    _,consents=checked('consent','/consent?'+urlencode({'subject_ref':subject}))
                    if not any(r.get('status')=='active' and 'interview' in r.get('allowed',[]) for r in consents):
                        raise Fault(403,'Active interview consent required')
                if route=='/sessions' and self.command=='POST':
                    if body.get('case_id'): raise Fault(422,'Case assignment belongs to runtime; omit case_id')
                    data={'subject_ref':subject,'section':body.get('section','background')}
                    st,obj=checked(service,route,'POST',data,service_key('INTERVIEW'))
                    session_id=obj.get('session_id')
                    if not session_id: raise Fault(502,'Missing interview session ID')
                    _,summary=checked(service,'/sessions/'+session_id,token=service_key('INTERVIEW'))
                    if summary.get('subject_ref')!=subject: raise Fault(502,'Interview readback mismatch')
                    with LOCK: session['interviews'].add(session_id)
                    obj.pop('session_token',None)
                    return self.reply(st,obj)
                match=re.fullmatch(r'/sessions/(IVS-\d{8}-[0-9a-f]+)(/turn|/resume|/complete)?',route)
                if not match: raise Fault(404,'Interview route unpublished; no evidence-grounded /ask')
                if match[1] not in session['interviews']: raise Fault(403,'Interview not owned by this session')
                if self.command=='GET' and match[2]: raise Fault(405,'Method not allowed')
                if self.command=='POST' and not match[2]: raise Fault(405,'Method not allowed')
                if body and body.get('case_id'): raise Fault(422,'Case assignment belongs to runtime')
                st,obj=upstream(service,route,self.command,body,service_key('INTERVIEW'))
                if isinstance(obj,dict): obj.pop('session_token',None)
                return self.reply(st,obj)
            if service=='records':
                # ERRATA-2 §4: evidence path. Ownership via the runtime case; active consent required for ingest.
                if route=='/intake' and self.command=='POST':
                    case_id=parse_qs(url.query).get('case_id',[''])[0]   # body is the raw document
                else:
                    case_id=(body or {}).get('case_id') if self.command=='POST' else parse_qs(url.query).get('case_id',[''])[0]
                if not re.fullmatch(r'BS-\d{8}-[0-9a-f]{4}',case_id or ''): raise Fault(422,'case_id required')
                _,case=checked('runtime','/cases/'+case_id)
                if case.get('patient_ref')!=subject: raise Fault(403,'Case not owned by this session')
                if route=='/intake' and self.command=='POST':
                    # G-2 binary upload: one document per request (raw bytes or one file part),
                    # forwarded to the gateway's magic-byte /intake. The gateway sniffs the real
                    # media class; nothing here trusts the browser's content type for facts.
                    doc_id=parse_qs(url.query).get('doc_id',[''])[0]
                    data=(body or {}).get('__raw');ctype=(body or {}).get('__ctype','')
                    if data is None: raise Fault(415,'Binary body required')
                    if ctype.startswith('multipart/form-data'):
                        data,fields,_filename=multipart_file(data,ctype)
                        doc_id=fields.get('doc_id',doc_id)
                        ctype='application/octet-stream'
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}',doc_id or ''): raise Fault(422,'doc_id required (1-64 safe chars)')
                    _,consents=checked('consent','/consent?'+urlencode({'subject_ref':subject}))
                    if not any(r.get('status')=='active' for r in consents): raise Fault(403,'Active consent required before records are added')
                    st,obj=records_intake(case_id,subject,session.get('subject_mode','synthetic'),doc_id,data,ctype.split(';')[0].strip().lower() or None)
                    if st>=400:
                        detail='Records failed'
                        if isinstance(obj,dict): detail=obj.get('error') or obj.get('detail') or detail
                        raise Fault(st,detail)
                    if obj.get('case_id')!=case_id or obj.get('patient_ref')!=subject: raise Fault(502,'Records readback mismatch')
                    pts=records_points(obj,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
                    with LOCK: session.setdefault('records',{}).setdefault(case_id,[]).extend(pts)
                    obj['timeline_points']=pts
                    return self.reply(st,obj)
                if route=='/ingest' and self.command=='POST':
                    text=body.get('text'); doc_type=body.get('doc_type','lab')
                    if not isinstance(text,str) or not 20<=len(text)<=12000 or doc_type not in ('lab','pathology'): raise Fault(422,'SYN document text (20..12000 chars) and doc_type lab|pathology required')
                    _,consents=checked('consent','/consent?'+urlencode({'subject_ref':subject}))
                    if not any(r.get('status')=='active' for r in consents): raise Fault(403,'Active consent required before records are added')
                    st,obj=records_ingest(case_id,subject,doc_type,text)
                    if st>=400: raise Fault(st,obj.get('error','Records failed') if isinstance(obj,dict) else 'Records failed')
                    if obj.get('case_id')!=case_id or obj.get('patient_ref')!=subject: raise Fault(502,'Records readback mismatch')
                    pts=records_points(obj,time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
                    with LOCK: session.setdefault('records',{}).setdefault(case_id,[]).extend(pts)
                    obj['timeline_points']=pts
                    return self.reply(st,obj)
                if route=='/review' and self.command=='GET':
                    st,obj=checked('records','/review?'+urlencode({'case_id':case_id}),token=service_key('RECORDS'))
                    return self.reply(st,obj)
                if route=='/timeline' and self.command=='GET':
                    with LOCK: pts=list(session.get('records',{}).get(case_id,[]))
                    return self.reply(200,{'case_id':case_id,'source':'live records ingest (this session)','points':pts})
                raise Fault(404,'Records route not allowed')
            raise Fault(404,'Route not found')
        except Fault as e: self.reply(e.status,{'error':e.message})
        except (ValueError,KeyError,TypeError): self.reply(502,{'error':'Invalid upstream shape; nothing assumed complete'})

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',PORT),Handler)
    print('BALM shell listening on 127.0.0.1:18916',flush=True)
    server.serve_forever()
