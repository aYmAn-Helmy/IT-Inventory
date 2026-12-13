"""Read-only Windows hardware collection. Unknown values remain unknown."""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from datetime import datetime
import xml.etree.ElementTree as ET
from disk_health import enrich
from nvme_native import read_health

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ASSETS = Path(getattr(sys, "_MEIPASS", ROOT))
CHECKS = ["Screen / pixels", "Keyboard", "Touchpad", "Camera", "Microphone", "Speakers",
          "USB ports", "HDMI / display out", "Wi-Fi", "Bluetooth", "Charging port",
          "Hinges", "Exterior / chassis", "Fan / cooling", "Charger"]
STATES = ["Not tested", "Pass", "Fail", "N/A"]
FIELDS = ["manufacturer", "model", "serial", "computer", "cpu", "ram", "ram_detail",
          "storage", "disk_health", "battery_health", "battery_cycles", "gpu", "windows", "bios"]
def run(args, timeout=35):
    return subprocess.run(args, capture_output=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
def arr(v):
    return v if isinstance(v, list) else [v] if isinstance(v, dict) else []
def val(v):
    return str(v).strip() if v is not None else ""
def gib(v):
    try: return f"{int(v)/1024**3:.1f} GiB"
    except (ValueError, TypeError): return "Unknown"
def gb(v):
    try: return f"{int(v)/10**9:.0f} GB"
    except (ValueError, TypeError): return "Unknown"
def health(full, design):
    try:
        full, design = float(full), float(design)
        if full <= 0 or design <= 0 or full >= 4294967295 or design >= 4294967295: return None
        return round(full / design * 100, 1)
    except (TypeError, ValueError, ZeroDivisionError): return None
def norm(v):
    return re.sub(r"\s+", "", val(v)).upper()
def valid_serial(v):
    s = norm(v)
    return bool(s and s not in {"UNKNOWN", "NONE", "NA", "N/A", "DEFAULTSTRING", "SYSTEMSERIALNUMBER", "TOBEFILLEDBYO.E.M.", "NOTSPECIFIED", "NOTAVAILABLE"} and not re.fullmatch(r"[0F]+", s))
PS = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$OutputEncoding=[Console]::OutputEncoding
$r=[ordered]@{}
$warnings=New-Object System.Collections.Generic.List[string]
function Read-Data($name,[scriptblock]$cmd) {
  try { $r[$name]=@(& $cmd) } catch { $r[$name]=@(); $warnings.Add($name+': '+$_.Exception.Message) }
}
Read-Data 'system' { Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,Name,TotalPhysicalMemory }
Read-Data 'bios' { Get-CimInstance Win32_BIOS | Select-Object SerialNumber,SMBIOSBIOSVersion }
Read-Data 'cpu' { Get-CimInstance Win32_Processor | Select-Object Name }
Read-Data 'ram' { Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,ConfiguredClockSpeed,Speed,SMBIOSMemoryType }
Read-Data 'gpu' { Get-CimInstance Win32_VideoController | Select-Object Name }
Read-Data 'os' { Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber }
Read-Data 'disks' { Get-CimInstance Win32_DiskDrive | Select-Object Model,SerialNumber,Size,InterfaceType,PNPDeviceID,Index,FirmwareRevision }
Read-Data 'disk_numbers' { Get-Disk | Select-Object Number,FriendlyName,SerialNumber,Size,BusType }
Read-Data 'physical' { Get-PhysicalDisk | Select-Object FriendlyName,SerialNumber,Size,MediaType,BusType,HealthStatus,OperationalStatus }
Read-Data 'reliability' { foreach($p in Get-PhysicalDisk) { try { $c=$p | Get-StorageReliabilityCounter; [pscustomobject]@{SerialNumber=$p.SerialNumber; Temperature=$c.Temperature; Wear=$c.Wear; ReadErrorsTotal=$c.ReadErrorsTotal; WriteErrorsTotal=$c.WriteErrorsTotal; ReadErrorsUncorrected=$c.ReadErrorsUncorrected; WriteErrorsUncorrected=$c.WriteErrorsUncorrected; PowerOnHours=$c.PowerOnHours} } catch {} } }
Read-Data 'battery' { Get-CimInstance Win32_Battery | Select-Object Name,EstimatedChargeRemaining }
Read-Data 'static' { Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData | Where-Object Active | Select-Object InstanceName,DesignedCapacity,DeviceName,SerialNumber }
Read-Data 'full' { Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity | Where-Object Active | Select-Object InstanceName,FullChargedCapacity }
Read-Data 'cycles' { Get-CimInstance -Namespace root/wmi -ClassName BatteryCycleCount | Where-Object Active | Select-Object InstanceName,CycleCount }
$r['warnings']=@($warnings.ToArray())
$r | ConvertTo-Json -Depth 7 -Compress
"""
def internal_disk(x):
    return val(x.get("BusType") or x.get("InterfaceType")).upper() not in ("USB","7","SD","12","MMC","13") and not val(x.get("PNPDeviceID")).upper().startswith("USBSTOR")
def disk_model(x):
    return re.sub(r"[^A-Z0-9]","",val(x.get("FriendlyName") or x.get("Model") or x.get("model_name")).upper())
def disk_size(x):
    v=x.get("Size") if "Size" in x else (x.get("user_capacity") or {}).get("bytes")
    try: return int(v)
    except (ValueError,TypeError): return None
def model_capacity(a,b):
    sa,sb=disk_size(a),disk_size(b)
    return bool(disk_model(a) and disk_model(a)==disk_model(b) and sa and sb and abs(sa-sb)<=max(sa,sb)*0.001)
def serial_key(x):
    return norm(x).rstrip(".")
def physical_index(x, raw, inventory):
    # Get-Disk Number and Win32_DiskDrive Index refer to PhysicalDriveN.
    # Never interpret Get-PhysicalDisk DeviceId as the Windows disk number.
    for key,field in (("disk_numbers","Number"),("disks","Index")):
        rows=arr(raw.get(key))
        serial=serial_key(x.get("SerialNumber"))
        same=[r for r in rows if valid_serial(serial) and serial_key(r.get("SerialNumber"))==serial and internal_disk(r)]
        if len(same)==1 and isinstance(same[0].get(field),int): return same[0][field]
        candidates=[r for r in rows if model_capacity(x,r)]
        if len(candidates)==1 and internal_disk(candidates[0]) and sum(model_capacity(x,r) for r in inventory)==1 and isinstance(candidates[0].get(field),int):
            return candidates[0][field]
    return x.get("Index") if isinstance(x.get("Index"),int) else None
def match_smart(x, raw, inventory, smart):
    index=physical_index(x,raw,inventory)
    serial=serial_key(x.get("SerialNumber"))
    direct=[z for z in smart if index is not None and z.get("_physical_index")==index]
    if len(direct)==1: return direct[0],"PhysicalDrive number (Windows mapping)"
    if len(direct)>1: return {},"Ambiguous physical drive"
    matches=[z for z in smart if valid_serial(serial) and serial_key(z.get("serial_number"))==serial]
    if len(matches)==1: return matches[0],"Serial number"
    if len(matches)>1: return {},"Ambiguous SMART serial"
    matches=[z for z in smart if model_capacity(x,z)]
    if len(matches)==1 and sum(model_capacity(x,r) for r in inventory)==1:
        return matches[0],"Unique exact model + byte capacity"
    return {},"No verified SMART match"
def smart_data(warnings, raw=None):
    raw=raw or {}
    inventory=arr(raw.get("physical")) or arr(raw.get("disks"))
    paths=[ROOT/"Tools"/"smartctl.exe",ASSETS/"Tools"/"smartctl.exe",
           Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"smartmontools"/"bin"/"smartctl.exe"]
    tool=next((str(p) for p in paths if p.is_file()),None) or shutil.which("smartctl")
    try: elevated=bool(__import__("ctypes").windll.shell32.IsUserAnAdmin())
    except Exception: elevated=False
    warnings.append("SMART process administrator: "+("Yes" if elevated else "No"))
    out=[]
    def query(args):
        try:
            p=run([tool,"-j",*args],20)
            data=json.loads(p.stdout.decode("utf-8-sig",errors="replace"))
            if not isinstance(data,dict): return {}
            return data
        except (OSError,ValueError,subprocess.TimeoutExpired) as e:
            warnings.append("smartctl "+" ".join(args)+": "+str(e))
            return {}
    def has_data(z):
        return bool(z.get("nvme_smart_health_information_log") or z.get("ata_smart_attributes") or isinstance((z.get("smart_status") or {}).get("passed"),bool))
    def read_device(name,typ=None):
        args=["-x"]
        if typ: args+=["-d",typ]
        z=query(args+[name])
        if not has_data(z):
            messages=[str(m.get("string","")) for m in (z.get("smartctl") or {}).get("messages",[]) if isinstance(m,dict)]
            warnings.append("SMART "+name+" "+str(typ or "auto")+": "+("; ".join(messages)[:500] or "No health log returned"))
        return z
    if tool:
        warnings.append("SMART engine: "+str(tool))
        devices=arr(query(["--scan-open"]).get("devices"))
        for d in devices[:32]:
            name=d.get("name")
            if not name: continue
            z=read_device(name,d.get("type"))
            if has_data(z):
                # /dev/pdN and /dev/sdX are documented PhysicalDrive aliases on Windows.
                m=re.fullmatch(r"/dev/pd(\d+)",name)
                sd=re.fullmatch(r"/dev/sd([a-z])",name)
                if m: z["_physical_index"]=int(m.group(1))
                elif sd: z["_physical_index"]=ord(sd.group(1))-97
                out.append(z)
    else: warnings.append("smartctl not found; native NVMe fallback available.")
    for x in inventory[:32]:
        if not internal_disk(x): continue
        idx=physical_index(x,raw,inventory)
        if idx is None:
            warnings.append("No verified PhysicalDrive number for "+val(x.get("FriendlyName") or x.get("Model"))); continue
        nvme=val(x.get("BusType")).upper() in ("NVME","17") or "NVME" in val(x.get("Model")).upper()
        existing,method=match_smart(x,raw,inventory,out)
        if existing and (not nvme or existing.get("nvme_smart_health_information_log")): continue
        z={}
        if tool:
            z=read_device("/dev/pd"+str(idx),"nvme" if nvme else None)
            if not has_data(z) and nvme: z=read_device("/dev/pd"+str(idx))
        if nvme and not z.get("nvme_smart_health_information_log"):
            try: z=read_health(idx)
            except (OSError,ValueError) as e: warnings.append("Native NVMe PhysicalDrive"+str(idx)+": "+str(e))
        if has_data(z):
            z["_physical_index"]=idx
            # Replace only the previously identified candidate; never merge another disk's values.
            out=[q for q in out if q is not existing and q.get("_physical_index")!=idx]
            out.append(z)
    if not out: warnings.append("No SMART health data returned. Try Run as administrator; driver may block access.")
    return out
def battery_report(warnings):
    try:
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/"battery.xml"
            result = run(["powercfg", "/batteryreport", "/xml", "/output", str(p)], 25)
            if result.returncode or not p.exists(): return []
            root = ET.parse(p).getroot()
            out = []
            for e in root.iter():
                if e.tag.split("}")[-1] != "Battery": continue
                row = {c.tag.split("}")[-1]: c.text for c in e}
                if "DesignCapacity" in row and "FullChargeCapacity" in row:
                    out.append({"name":val(row.get("Id") or row.get("Name")) or "Battery",
                                "design":row["DesignCapacity"], "full":row["FullChargeCapacity"],
                                "cycles":row.get("CycleCount")})
            return out
    except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as e:
        warnings.append("Battery report unavailable: "+str(e))
        return []
def summarize(raw, smart, batteries):
    d = {k:"Unknown" for k in FIELDS}
    first = lambda k: next(iter(arr(raw.get(k))), {})
    s,b,o=first("system"),first("bios"),first("os")
    for k,v in {"manufacturer":s.get("Manufacturer"),"model":s.get("Model"),"computer":s.get("Name"),
                "serial":b.get("SerialNumber"),"bios":b.get("SMBIOSBIOSVersion"),
                "windows":" ".join(filter(None,[val(o.get("Caption")),val(o.get("BuildNumber"))])),
                "cpu":"; ".join(val(x.get("Name")) for x in arr(raw.get("cpu"))),
                "gpu":"; ".join(val(x.get("Name")) for x in arr(raw.get("gpu")))}.items():
        d[k]=val(v) or "Unknown"
    ram=arr(raw.get("ram"))
    try: total=sum(int(x.get("Capacity") or 0) for x in ram) or s.get("TotalPhysicalMemory")
    except (TypeError, ValueError): total=s.get("TotalPhysicalMemory")
    d["ram"]=gib(total)
    types={20:"DDR",21:"DDR2",24:"DDR3",26:"DDR4",30:"LPDDR4",34:"DDR5",35:"LPDDR5"}
    d["ram_detail"]="; ".join(f'{gib(x.get("Capacity"))} {types.get(x.get("SMBIOSMemoryType"), "Unknown type")} {x.get("ConfiguredClockSpeed") or x.get("Speed") or "?"} MT/s' for x in ram) or "Unknown"
    physical=arr(raw.get("physical"))
    win=arr(raw.get("disks"))
    # Prefer physical disks; include unmatched Win32 disks only when physical list is empty.
    disks=[]
    for x in physical or win:
        raw_bus=val(x.get("BusType") or x.get("InterfaceType"))
        if raw_bus.upper() in ("USB","7","SD","12") or val(x.get("PNPDeviceID")).upper().startswith("USBSTOR"):
            continue  # Do not inventory the USB stick used to run this program.
        serial=norm(x.get("SerialNumber"))
        match,match_method=match_smart(x,raw,physical or win,smart)
        media=val(x.get("MediaType"))
        bus=val(x.get("BusType") or x.get("InterfaceType"))
        bus={"7":"USB","11":"SATA","17":"NVMe","8":"RAID","3":"ATA","10":"SAS"}.get(bus,bus)
        media={"3":"HDD","4":"SSD","5":"SCM"}.get(media,media)
        if bus.upper()=="NVME": media="SSD"
        if media in ("","Unspecified","0"): media="Unknown"
        status=val(x.get("HealthStatus")) or "Unknown"
        status={"0":"Healthy","1":"Warning","2":"Unhealthy","5":"Unknown"}.get(status,status)
        smart_pass=match.get("smart_status",{}).get("passed")
        nv=match.get("nvme_smart_health_information_log") or {}
        used=nv.get("percentage_used")
        life=None
        if isinstance(used,(int,float)) and 0<=used<=255:
            life=max(0,100-used)
        rel=next((z for z in arr(raw.get("reliability")) if serial and norm(z.get("SerialNumber"))==serial),{})
        life_source="NVMe SMART percentage used" if life is not None else None
        wear=rel.get("Wear")
        if life is None and media.upper()=="SSD" and isinstance(wear,(int,float)) and 0<wear<=100:
            life=100-wear; life_source="Windows reported wear"
        warn=nv.get("critical_warning")
        if smart_pass is False or (isinstance(warn,int) and warn!=0): status="SMART WARNING; "+status
        elif smart_pass is True: status="SMART passed; "+status
        if match.get("nvme_smart_health_information_log"): media="SSD"
        elif match.get("rotation_rate")==0: media="SSD"
        elif isinstance(match.get("rotation_rate"),int) and match["rotation_rate"]>0: media="HDD"
        disks.append(enrich({"model":val(x.get("FriendlyName") or x.get("Model")) or "Unknown",
                      "serial":val(x.get("SerialNumber")), "size":gb(x.get("Size")), "media":media,
                      "bus":bus,"status":status,"life_pct":life,"life_source":life_source,
                      "wear_reported":rel.get("Wear"),"temperature":(match.get("temperature") or {}).get("current",rel.get("Temperature")),
                      "smart_matched":bool(match),"match_method":match_method,"physical_index":physical_index(x,raw,physical or win),"smart_serial":match.get("serial_number")},match,rel))
    d["storage"]="; ".join(f'{x["model"]} | {x["size"]} | {x["media"]} {x["bus"]}' for x in disks) or "Unknown"
    d["disk_health"]="; ".join(f'{x["model"]}: {x["assessment"]} | {x["status"]}; endurance '+(f'{x["life_pct"]}% ({x["life_source"]})' if x["life_pct"] is not None else "unknown") for x in disks) or "Unknown"
    if not batteries:
        for x in arr(raw.get("static")):
            instance=x.get("InstanceName")
            f=next((z for z in arr(raw.get("full")) if instance and z.get("InstanceName")==instance),{})
            c=next((z for z in arr(raw.get("cycles")) if instance and z.get("InstanceName")==instance),{})
            batteries.append({"name":val(x.get("DeviceName")) or "Battery","design":x.get("DesignedCapacity"),
                              "full":f.get("FullChargedCapacity"),"cycles":c.get("CycleCount")})
    for b in batteries: b["health_pct"]=health(b.get("full"),b.get("design"))
    d["battery_health"]="; ".join(f'{b["name"]}: '+(f'{b["health_pct"]}%' if b["health_pct"] is not None else "Unknown") for b in batteries) or "Unknown"
    d["battery_cycles"]="; ".join(val(b.get("cycles")) or "Unknown" for b in batteries) or "Unknown"
    return d,disks,batteries
def scan():
    if sys.platform!="win32": raise RuntimeError("Hardware scan requires Windows.")
    p=run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",PS],90)
    if p.returncode: raise RuntimeError(p.stderr.decode("utf-8",errors="replace")[:1000] or "PowerShell failed")
    raw=json.loads(p.stdout.decode("utf-8-sig"))
    warnings=list(raw.get("warnings") or [])
    smart=smart_data(warnings,raw)
    batteries=battery_report(warnings)
    fields, disks, batteries=summarize(raw,smart,batteries)
    for disk in disks:
        if not disk.get("smart_matched"): warnings.append("SMART unmatched: "+disk["model"]+"; "+disk["match_method"])
    if not valid_serial(fields["serial"]): warnings.append("BIOS serial missing or invalid. Enter chassis serial or unique asset tag.")
    return {"fields":fields,"disks":disks,"batteries":batteries,"warnings":warnings,
            "checks":{k:"Not tested" for k in CHECKS},"notes":"","condition":"Not assessed",
            "scanned_at":datetime.now().astimezone().isoformat(timespec="seconds")}
