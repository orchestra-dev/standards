# run a command that can read only the listed places, cannot open TCP connections
import ctypes,os,sys,struct
L=ctypes.CDLL(None,use_errno=True).syscall
v=L(444,None,0,1)
if v<4: sys.exit('no network rules')
READ=(1<<0)|(1<<2)|(1<<3)            # execute, read file, read dir
ALL=(1<<13)-1|(1<<13)|(1<<14)        # all fs rights up to abi 3
if v>=5: ALL|=1<<15
NET=3
class A(ctypes.Structure): _fields_=[('fs',ctypes.c_uint64),('net',ctypes.c_uint64)]
a=A(ALL,NET); fd=L(444,ctypes.byref(a),ctypes.sizeof(a),0); assert fd>=0
class P(ctypes.Structure): _pack_=1; _fields_=[('acc',ctypes.c_uint64),('fd',ctypes.c_int32)]
i=sys.argv.index('--')
for s in sys.argv[1:i]:
    mode,path=s.split(':',1)
    if not os.path.exists(path): continue
    f=os.open(path,os.O_PATH); rights=ALL if mode=='rw' else READ
    if not os.path.isdir(path): rights&=(1|2|4|(1<<14)|((1<<15) if v>=5 else 0))
    r=P(rights,f); assert L(445,fd,1,ctypes.byref(r),0)==0,(path,ctypes.get_errno()); os.close(f)
ctypes.CDLL(None).prctl(38,1,0,0,0); assert L(446,fd,0)==0
os.execvp(sys.argv[i+1],sys.argv[i+1:])
