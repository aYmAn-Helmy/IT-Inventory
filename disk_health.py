"""SMART interpretation for inventory. All assessments are advisory and read-only."""
METRICS = [
 ("assessment","Assessment"),("assessment_reasons","Assessment reasons"),
 ("source","Data source"),("match_method","SMART matching method"),("physical_index","Windows physical disk number"),("smart_serial","SMART serial number"),("smart_pass","SMART passed"),("firmware","Firmware"),
 ("life_pct","Estimated endurance remaining (%)"),("life_source","Endurance source"),
 ("temperature","Temperature (C)"),("power_on_hours","Power-on hours"),
 ("power_cycles","Power cycles"),("host_written_tb","Host writes (decimal TB)"),
 ("host_read_tb","Host reads (decimal TB)"),("percentage_used","NVMe percentage used"),
 ("available_spare","NVMe available spare (%)"),("spare_threshold","NVMe spare threshold (%)"),
 ("critical_warning","NVMe critical warning bitmask"),("unsafe_shutdowns","Unsafe shutdowns"),
 ("media_errors","Media/data integrity errors"),("error_log_entries","NVMe error log entries"),
 ("reallocated","Reallocated sectors (ATA raw)"),("pending","Pending sectors (ATA raw)"),
 ("uncorrectable","Offline uncorrectable sectors (ATA raw)"),
 ("crc_errors","Interface CRC errors (ATA raw)"),("read_uncorrected","Windows uncorrected read errors"),
 ("write_uncorrected","Windows uncorrected write errors"),("ata_error_count","ATA error log count"),
 ("self_test_result","Most recent ATA self-test result"),("smart_exit_status","smartctl exit bitmask"),
]
def number(value):
    return value if isinstance(value,(int,float)) and not isinstance(value,bool) and value>=0 else None
def first(*values):
    return next((v for v in values if v is not None),None)
def integer(value):
    return value if isinstance(value,int) and not isinstance(value,bool) and value>=0 else None
def counter(obj,key):
    return integer(obj.get(key))
def format_metric(value):
    if value is None: return "Unknown"
    if isinstance(value,bool): return "Yes" if value else "No"
    if isinstance(value,list): return "; ".join(value) or "None detected"
    return str(value)

def enrich(d, smart, rel):
    """Extend a legacy disk record without changing its identity or the DB schema."""
    nv=smart.get("nvme_smart_health_information_log") or {}
    attrs=(smart.get("ata_smart_attributes") or {}).get("table") or []
    by_id={a.get("id"):a for a in attrs if isinstance(a,dict)}
    def raw(i, names):
        a=by_id.get(i,{})
        # ATA attributes are vendor-specific: accept only recognized names, not IDs alone.
        if str(a.get("name","")).casefold() not in names: return None
        return integer((a.get("raw") or {}).get("value"))
    d["smart_pass"]=(smart.get("smart_status") or {}).get("passed")
    if not isinstance(d["smart_pass"],bool): d["smart_pass"]=None
    d["smart_exit_status"]=integer((smart.get("smartctl") or {}).get("exit_status"))
    d["firmware"]=smart.get("firmware_version") or d.get("firmware")
    d["temperature"]=first(number((smart.get("temperature") or {}).get("current")),number(nv.get("temperature")),number(d.get("temperature")))
    d["power_on_hours"]=first(counter(smart.get("power_on_time") or {},"hours"),counter(nv,"power_on_hours"),counter(rel,"PowerOnHours"))
    d["power_cycles"]=first(counter(smart,"power_cycle_count"),counter(nv,"power_cycles"))
    d["percentage_used"]=counter(nv,"percentage_used")
    d["available_spare"]=counter(nv,"available_spare")
    d["spare_threshold"]=counter(nv,"available_spare_threshold")
    d["critical_warning"]=counter(nv,"critical_warning")
    d["unsafe_shutdowns"]=counter(nv,"unsafe_shutdowns")
    d["media_errors"]=counter(nv,"media_errors")
    d["error_log_entries"]=counter(nv,"num_err_log_entries")
    # NVMe data units are 1000 * 512 bytes, rounded by the controller.
    for key, source in [("host_written_tb","data_units_written"),("host_read_tb","data_units_read")]:
        v=counter(nv,source)
        d[key]=round(v*512000/10**12,3) if v is not None else None
    d["reallocated"]=raw(5,{"reallocated_sector_ct","reallocated_sector_count","reallocated_sectors_count"})
    d["pending"]=raw(197,{"current_pending_sector","current_pending_sector_count"})
    d["uncorrectable"]=raw(198,{"offline_uncorrectable","offline_uncorrectable_sector_count"})
    d["crc_errors"]=raw(199,{"udma_crc_error_count","interface_crc_error_count"})
    d["read_uncorrected"]=counter(rel,"ReadErrorsUncorrected")
    d["write_uncorrected"]=counter(rel,"WriteErrorsUncorrected")
    d["ata_error_count"]=counter((smart.get("ata_smart_error_log") or {}).get("summary") or {},"count")
    logs=(((smart.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table") or [])
    d["self_test_result"]=(logs[0].get("status") or {}).get("string") if logs else None
    # Only normalized vendor attributes explicitly named as remaining life, never arbitrary raw values.
    if d.get("media","").upper()=="SSD" and d.get("life_source")!="NVMe SMART percentage used":
        names={"ssd_life_left","percent_lifetime_remain","percent_lifetime_remaining","remaining_lifetime_perc","perc_lifetime_remain"}
        for a in attrs:
            n=a.get("name","").casefold(); v=integer(a.get("value"))
            if n in names and v is not None and v<=100:
                d["life_pct"]=v; d["life_source"]="ATA normalized "+a["name"]; break
    d["smart_attributes"]=[{"id":a.get("id"),"name":a.get("name"),"value":a.get("value"),"worst":a.get("worst"),
                           "threshold":a.get("thresh"),"raw":(a.get("raw") or {}).get("string"),"when_failed":a.get("when_failed")} for a in attrs]
    evidence = bool(nv or attrs or d["smart_pass"] is not None or d["power_on_hours"] is not None)
    d["source"]=smart.get("_source","SMART + Windows") if evidence and smart else "Windows storage data"
    reasons=[]; rank=0
    def flag(level,message):
        nonlocal rank
        rank=max(rank,level); reasons.append(message)
    status=str(d.get("status","")).casefold()
    exitcode=d["smart_exit_status"]
    if d["smart_pass"] is False or (d["critical_warning"] or 0)>0 or (exitcode is not None and exitcode & 8):
        flag(4,"SMART failure or NVMe critical warning")
    if "unhealthy" in status: flag(4,"Windows reports unhealthy")
    elif "warning" in status: flag(2,"Storage warning")
    if exitcode is not None and exitcode & 16: flag(3,"Current SMART attribute threshold failure")
    if exitcode is not None and exitcode & 32: flag(2,"Historical SMART threshold failure")
    if any(a.get("when_failed")=="now" for a in d["smart_attributes"]): flag(3,"SMART attribute failing now")
    for key in ("pending","uncorrectable","media_errors","read_uncorrected","write_uncorrected"):
        if (d[key] or 0)>0: flag(3,METRIC_LABELS[key]+": "+str(d[key]))
    if (d["reallocated"] or 0)>0: flag(2,"Reallocated sectors reported")
    if (d["crc_errors"] or 0)>0: flag(2,"Interface CRC errors reported")
    if (d["ata_error_count"] or 0)>0: flag(2,"Historical ATA errors reported")
    if exitcode is not None and exitcode & 64: flag(2,"SMART error log reports errors")
    if exitcode is not None and exitcode & 128: flag(2,"SMART self-test log reports errors")
    if d["available_spare"] is not None and d["spare_threshold"] is not None and d["available_spare"]<d["spare_threshold"]:
        flag(4,"Available spare below device threshold")
    life=number(d.get("life_pct"))
    if life is not None:
        if life<=10: flag(3,"Estimated endurance remaining <=10%")
        elif life<=25: flag(2,"Estimated endurance remaining <=25%")
    # A passed SMART health flag or a Windows 'Healthy' flag is not a surface test.
    if rank==0:
        if d["smart_pass"] is True and not (exitcode is not None and exitcode & 7):
            d["assessment"]="GOOD"; reasons.append("No critical warnings in available SMART data; not a surface test")
        else:
            d["assessment"]="UNKNOWN"; reasons.append("Full SMART health not confirmed; Windows status alone is insufficient")
    else:
        d["assessment"]={2:"CAUTION",3:"POOR",4:"CRITICAL"}[rank]
    d["assessment_reasons"]=reasons
    return d

METRIC_LABELS=dict(METRICS)
