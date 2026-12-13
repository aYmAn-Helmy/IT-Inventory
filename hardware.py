"""Read-only Windows hardware collection. Unknown values remain unknown."""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from datetime import datetime
import xml.etree.ElementTree as ET
from disk_health import enrich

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
Read-Data 'disks' { Get-CimInstance Win32_DiskDrive | Select-Object Model,SerialNumber,Size,InterfaceType,PNPDeviceID }
Read-Data 'physical' { Get-PhysicalDisk | Select-Object FriendlyName,SerialNumber,Size,MediaType,BusType,HealthStatus,OperationalStatus }
Read-Data 'reliability' { foreach($p in Get-PhysicalDisk) { try { $c=$p | Get-StorageReliabilityCounter; [pscustomobject]@{SerialNumber=$p.SerialNumber; Temperature=$c.Temperature; Wear=$c.Wear; ReadErrorsTotal=$c.ReadErrorsTotal; WriteErrorsTotal=$c.WriteErrorsTotal; ReadErrorsUncorrected=$c.ReadErrorsUncorrected; WriteErrorsUncorrected=$c.WriteErrorsUncorrected; PowerOnHours=$c.PowerOnHours} } catch {} } }
Read-Data 'battery' { Get-CimInstance Win32_Battery | Select-Object Name,EstimatedChargeRemaining }
Read-Data 'static' { Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData | Where-Object Active | Select-Object InstanceName,DesignedCapacity,DeviceName,SerialNumber }
Read-Data 'full' { Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity | Where-Object Active | Select-Object InstanceName,FullChargedCapacity }
Read-Data 'cycles' { Get-CimInstance -Namespace root/wmi -ClassName BatteryCycleCount | Where-Object Active | Select-Object InstanceName,CycleCount }
$r['warnings']=@($warnings.ToArray())
$r | ConvertTo-Json -Depth 7 -Compress
"""
def smart_data(warnings):
    paths = [ROOT/"Tools"/"smartctl.exe", ASSETS/"Tools"/"smartctl.exe",
             Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"smartmontools"/"bin"/"smartctl.exe"]
    tool = next((str(p) for p in paths if p.is_file()), None) or shutil.which("smartctl")
    if not tool:
        warnings.append("Optional smartctl not found; using Windows storage data. SSD life may be unknown.")
        return []
    def query(args):
        try:
            p = run([tool, *args, "-j"], 20)
            return json.loads(p.stdout.decode("utf-8", errors="replace"))
        except (OSError, ValueError, subprocess.TimeoutExpired): return {}
    devices = arr(query(["--scan-open"]).get("devices"))
    out = []
    for d in devices[:32]:
        if not d.get("name"): continue
        args = ["-x", d["name"]]
        if d.get("type"): args.extend(["-d", d["type"]])
        data = query(args)
        if data.get("serial_number"): out.append(data)
    if not out: warnings.append("SMART access unavailable; try Run as administrator if permitted.")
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
        matches=[z for z in smart if valid_serial(serial) and norm(z.get("serial_number"))==serial]
        match=matches[0] if len(matches)==1 else {}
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
                      "smart_matched":bool(match)},match,rel))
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
    smart=smart_data(warnings)
    batteries=battery_report(warnings)
    fields, disks, batteries=summarize(raw,smart,batteries)
    if not valid_serial(fields["serial"]): warnings.append("BIOS serial missing or invalid. Enter chassis serial or unique asset tag.")
    return {"fields":fields,"disks":disks,"batteries":batteries,"warnings":warnings,
            "checks":{k:"Not tested" for k in CHECKS},"notes":"","condition":"Not assessed",
            "scanned_at":datetime.now().astimezone().isoformat(timespec="seconds")}
