"""Read-only NVMe health log through Windows storage protocol query."""
import ctypes, struct, sys
from ctypes import wintypes

def parse_health_log(data):
    if len(data)<512 or not any(data[:192]) or all(x==255 for x in data[:192]):
        raise ValueError("Empty or invalid NVMe health log")
    temp=int.from_bytes(data[1:3],"little")
    if data[3]>100 or data[4]>100:
        raise ValueError("Invalid NVMe spare fields")
    result={"critical_warning":data[0],"available_spare":data[3],
            "available_spare_threshold":data[4],"percentage_used":data[5]}
    if 273<=temp<=473: result["temperature"]=temp-273
    for name,offset in (("data_units_read",32),("data_units_written",48),("power_cycles",112),
                        ("power_on_hours",128),("unsafe_shutdowns",144),("media_errors",160),
                        ("num_err_log_entries",176)):
        v=int.from_bytes(data[offset:offset+16],"little")
        if v!=(1<<128)-1: result[name]=v
    return result

def read_health(index):
    if sys.platform!="win32": raise OSError("Windows only")
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    create=k.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    ioctl=k.DeviceIoControl
    ioctl.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),ctypes.c_void_p]
    ioctl.restype=wintypes.BOOL
    k.CloseHandle.argtypes=[wintypes.HANDLE]; k.CloseHandle.restype=wintypes.BOOL
    path=r"\\.\PhysicalDrive"+str(index)
    invalid=ctypes.c_void_p(-1).value
    handle=create(path,0,3,None,3,0,None)
    if handle==invalid: handle=create(path,0x80000000,3,None,3,0,None)
    if handle==invalid: raise ctypes.WinError(ctypes.get_last_error())
    try:
        errors=[]
        for prop in (50,49):
            buf=ctypes.create_string_buffer(48+512)
            struct.pack_into("<12I",buf,0,prop,0,3,2,2,0,40,512,0,0,0,0)
            size=wintypes.DWORD()
            if not ioctl(handle,0x002d1400,buf,len(buf),buf,len(buf),ctypes.byref(size),None):
                errors.append(str(ctypes.get_last_error())); continue
            if size.value<48: errors.append("short descriptor"); continue
            version,desc,protocol,typ,_,_,offset,length=struct.unpack_from("<8I",buf,0)
            start=8+offset
            if version!=48 or desc!=48 or protocol!=3 or typ!=2 or offset<40 or length<512 or start+512>min(size.value,len(buf)):
                errors.append("invalid descriptor"); continue
            log=parse_health_log(buf.raw[start:start+512])
            return {"nvme_smart_health_information_log":log,"smart_status":{"passed":log["critical_warning"]==0},
                    "_source":"Windows native NVMe SMART log","_physical_index":index}
        raise OSError("NVMe protocol query failed: "+", ".join(errors))
    finally: k.CloseHandle(handle)
