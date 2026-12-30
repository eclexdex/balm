"""Local one-clip speech model worker. Linux, stdio pipes only. No persistent listener.
No clip is accepted before the READY barrier. Model warmup uses silence only.
The parent discards all output unless the worker exits with status zero.
"""
import os,sys,struct,hashlib,json,ctypes as C,resource,errno,signal,stat
from pathlib import Path

ROOT=Path('/opt/commons-asr/newage/models/a speech model')
PINS={'model.fermion':'4b6bfa3a12cc3c4e0a54f2ab3ec4ca7a842b09e5c7ecfc8e7ca0ac6cc8c11468',
      'config.json':'d0daad3b2a182893844f4abdc11e4f5b7083f7d42c8ad7e8203f71559785a31b',
      'packed_manifest.json':'3c1874501a1efb6ef569eab082aa68d91b93ec6e4d2fb00dbef7851edf2ae510'}

def check(ok):
    if not ok:raise ValueError()

def seal():
    # Enforce the same allowlist on every warmed inference thread. No open,
    # file mutation, network connection, new process or device access after this point.
    lib=C.CDLL('libseccomp.so.2');lib.seccomp_init.restype=C.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes=[C.c_char_p]
    policy=C.c_void_p(lib.seccomp_init(0x00050000|errno.EPERM)); check(policy.value)
    check(lib.seccomp_attr_set(policy,4,1)==0)  # SCMP_FLTATR_CTL_TSYNC
    calls='read write writev close fstat lseek brk mmap mremap mprotect munmap madvise futex futex_waitv sched_yield sched_getaffinity clock_gettime clock_nanosleep nanosleep gettimeofday getpid gettid getrandom getcpu getrusage rt_sigreturn rt_sigprocmask rt_sigaction sigaltstack restart_syscall exit exit_group'
    for name in calls.split():
        number=lib.seccomp_syscall_resolve_name(name.encode())
        if number>=0:check(lib.seccomp_rule_add(policy,0x7fff0000,number,0)==0)
    check(lib.seccomp_load(policy)==0)
    lib.seccomp_release(policy)
    try:os.open('/dev/null',os.O_RDONLY)
    except OSError as exc:check(exc.errno==errno.EPERM)
    else:raise RuntimeError()
    import socket
    try:socket.socket()
    except OSError as exc:check(exc.errno==errno.EPERM)
    else:raise RuntimeError()

def send(blob):
    while blob:
        n=os.write(1,blob);check(n>0);blob=blob[n:]

def run():
    import socket,math
    signal.signal(signal.SIGALRM,signal.SIG_DFL);signal.alarm(20)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    libc=C.CDLL(None,use_errno=True)
    check(libc.prctl(4,0,0,0,0)==0 and libc.prctl(3,0,0,0,0)==0)
    check(libc.prctl(38,1,0,0,0)==0)
    # Only stdout is the reply pipe. Never send decoder diagnostics to a log.
    with open(os.devnull,'wb') as null:os.dup2(null.fileno(),2)
    for name,pin in PINS.items():
        with (ROOT/name).open('rb') as f:check(hashlib.file_digest(f,'sha256').hexdigest()==pin)
    import numpy as np
    from scipy.signal import resample_poly
    import fermion
    model=fermion.load_speech(str(ROOT))
    check(type(model).__name__=='a speech model')
    model.transcribe_array_detailed(np.zeros(16000,dtype=np.float32))
    resample_poly(np.zeros(24000,dtype=np.float32),2,3)
    # No persistent spool or writable file descriptor may be inherited.
    for fd in (0,1):check(stat.S_ISFIFO(os.fstat(fd).st_mode) or stat.S_ISSOCK(os.fstat(fd).st_mode))
    check(os.fstat(2).st_rdev==os.stat(os.devnull).st_rdev)
    for name in os.listdir('/proc/self/fd'):
        if int(name)>2:
            try:os.fstat(int(name))
            except OSError:continue
            raise ValueError()
    # Linux MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT. Fail before reading audio.
    check(libc.mlockall(7)==0)
    values={x.split(':')[0]:int(x.split()[1]) for x in Path('/proc/self/status').read_text().splitlines() if x.startswith(('VmSwap:','VmLck:'))}
    check(values['VmSwap']==0 and values['VmLck']>0 and libc.prctl(3,0,0,0,0)==0)
    pid=os.getpid();seal()
    send(json.dumps(dict(pid=pid,ready=True,locked=True,nondumpable=True,deny_open=True,deny_socket=True),separators=(',',':')).encode()+b'\n')
    def read_into(buf):
        mv=memoryview(buf)
        while mv:
            n=sys.stdin.buffer.readinto(mv);check(n);mv=mv[n:]
    hdr=bytearray(8);read_into(hdr);rate,n=struct.unpack('!II',hdr)
    check(8000<=rate<=48000 and rate//2<=n<=min(rate*40,699956) and n%2==0)
    raw=bytearray(n);pcm=x=None
    try:
        read_into(raw);check(not sys.stdin.buffer.read(1))
        pcm=np.frombuffer(raw,dtype='<i2').astype(np.float32);pcm*=np.float32(1/32768)
        if rate!=16000:
            factor=math.gcd(rate,16000);x=resample_poly(pcm,16000//factor,rate//factor)
        else:x=pcm
        text=model.transcribe_array_detailed(x).text.strip()
        check(len(text)<=2000 and (not text or text.isprintable()))
        response=json.dumps({'text':text},ensure_ascii=True).encode('ascii')
    finally:
        raw[:]=bytes(len(raw))
        if pcm is not None:pcm.fill(0)
        if x is not None:x.fill(0)
    send(response)

if __name__=='__main__':
    try:run()
    except BaseException:os._exit(70)
    os._exit(0)
