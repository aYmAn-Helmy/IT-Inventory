"""Local SQLite inventory and spreadsheet export."""
import json, sqlite3, re
from datetime import datetime
from pathlib import Path
from contextlib import closing
from hardware import FIELDS, CHECKS, STATES, norm, valid_serial
from disk_health import METRICS, format_metric

CONDITIONS=["Not assessed","Ready","Needs repair","Faulty"]
class Inventory:
    def __init__(self, directory):
        self.directory=Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path=self.directory/"inventory.db"
        with closing(self.connect()) as c, c:
            c.execute("""CREATE TABLE IF NOT EXISTS assets(
                id INTEGER PRIMARY KEY AUTOINCREMENT, identity TEXT NOT NULL UNIQUE,
                asset_tag TEXT NOT NULL COLLATE NOCASE UNIQUE, serial TEXT NOT NULL,
                manufacturer TEXT NOT NULL, model TEXT NOT NULL, condition TEXT NOT NULL,
                updated TEXT NOT NULL, payload TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS inspections(
                id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id INTEGER NOT NULL REFERENCES assets(id),
                inspected TEXT NOT NULL, payload TEXT NOT NULL)""")
    def connect(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c
    @staticmethod
    def identity(record):
        f=record["fields"]
        serial=f.get("serial","")
        tag=record.get("asset_tag","").strip()
        if valid_serial(serial): return "SERIAL:"+norm(serial)
        if tag and not re.fullmatch(r"LAP-\d+",tag,re.I): return "ASSET:"+norm(tag)
        raise ValueError("Enter the real chassis serial or a unique manual asset tag (not LAP-####).")
    def find(self, record):
        identity=self.identity(record)
        with closing(self.connect()) as c:
            return c.execute("SELECT * FROM assets WHERE identity=?",(identity,)).fetchone()
    def save(self, record, edit_id=None):
        identity=self.identity(record)
        f=record["fields"]
        stamp=datetime.now().astimezone().isoformat(timespec="seconds")
        record=dict(record)
        record["saved_at"]=stamp
        record["scanned_at"]=record.get("scanned_at") or stamp
        record["checks"]={k:record.get("checks",{}).get(k,"Not tested") for k in CHECKS}
        if any(v not in STATES for v in record["checks"].values()): raise ValueError("Invalid inspection state.")
        condition=record.get("condition","Not assessed")
        if condition not in CONDITIONS: raise ValueError("Invalid condition.")
        tag=record.get("asset_tag","").strip()
        with closing(self.connect()) as c, c:
            if edit_id is None:
                if c.execute("SELECT 1 FROM assets WHERE identity=?",(identity,)).fetchone():
                    raise ValueError("This device is already registered. Open it or confirm update.")
                if not tag:
                    # Allocate from the largest ever used database ID, including deleted rows.
                    seq=c.execute("SELECT seq FROM sqlite_sequence WHERE name='assets'").fetchone()
                    n=(seq[0] if seq else 0)+1
                    tag=f"LAP-{n:04d}"
                    while c.execute("SELECT 1 FROM assets WHERE asset_tag=?",(tag,)).fetchone():
                        n+=1
                        tag=f"LAP-{n:04d}"
                record["asset_tag"]=tag
                cur=c.execute("INSERT INTO assets(identity,asset_tag,serial,manufacturer,model,condition,updated,payload) VALUES(?,?,?,?,?,?,?,?)",
                    (identity,tag,f.get("serial",""),f.get("manufacturer",""),f.get("model",""),condition,stamp,json.dumps(record,ensure_ascii=False)))
                edit_id=cur.lastrowid
            else:
                old=c.execute("SELECT * FROM assets WHERE id=?",(edit_id,)).fetchone()
                if not old: raise ValueError("Asset no longer exists.")
                tag=tag or old["asset_tag"]
                record["asset_tag"]=tag
                c.execute("UPDATE assets SET identity=?,asset_tag=?,serial=?,manufacturer=?,model=?,condition=?,updated=?,payload=? WHERE id=?",
                    (identity,tag,f.get("serial",""),f.get("manufacturer",""),f.get("model",""),condition,stamp,json.dumps(record,ensure_ascii=False),edit_id))
            c.execute("INSERT INTO inspections(asset_id,inspected,payload) VALUES(?,?,?)",(edit_id,stamp,json.dumps(record,ensure_ascii=False)))
        return edit_id,tag
    def list(self):
        with closing(self.connect()) as c:
            return c.execute("SELECT * FROM assets ORDER BY id DESC").fetchall()
    def get(self,asset_id):
        with closing(self.connect()) as c:
            row=c.execute("SELECT payload FROM assets WHERE id=?",(asset_id,)).fetchone()
            return json.loads(row[0]) if row else None
    def history(self,asset_id):
        with closing(self.connect()) as c:
            return [(r[0],json.loads(r[1])) for r in c.execute("SELECT inspected,payload FROM inspections WHERE asset_id=? ORDER BY id DESC",(asset_id,))]
    def backup(self):
        folder=self.directory/"Backups"
        folder.mkdir(exist_ok=True)
        target=folder/(datetime.now().strftime("inventory-%Y%m%d-%H%M%S-%f")+".db")
        with closing(self.connect()) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
        return target
    def export(self,filename):
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter
        wb=Workbook()
        ws=wb.active; ws.title="Inventory"
        ds=wb.create_sheet("Disks")
        bs=wb.create_sheet("Batteries")
        hs=wb.create_sheet("Inspection History")
        adv=wb.create_sheet("Advanced Disk Health")
        attrs=wb.create_sheet("ATA SMART Attributes")
        adv.append(["Asset ID","Disk model","Disk serial","Capacity",*[label for _,label in METRICS]])
        attrs.append(["Asset ID","Disk model","Disk serial","ID","Name","Value","Worst","Threshold","Raw","When failed"])
        labels=["Asset ID","Serial","Manufacturer","Model","Computer","CPU","RAM","RAM details","Storage","Disk health","Battery health","Battery cycles","GPU","Windows","BIOS"]
        order=["serial","manufacturer","model","computer","cpu","ram","ram_detail","storage","disk_health","battery_health","battery_cycles","gpu","windows","bios"]
        ws.append(labels+["Condition",*CHECKS,"Notes","Scanned","Saved","Warnings"])
        ds.append(["Asset ID","Model","Serial","Capacity","Media","Bus","Status","Life %","Life source","Wear reported","Temperature °C","SMART matched"])
        bs.append(["Asset ID","Battery","Design mWh","Full charge mWh","Health %","Cycles"])
        hs.append(["Asset ID","Saved","Condition",*CHECKS,"Notes"])
        def safe(v):
            # Do not let untrusted notes or device strings turn into spreadsheet formulas.
            if isinstance(v,str):
                v=re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]","",v)[:32760]
                if v.lstrip().startswith(("=","+","-","@")): return "'"+v
            return v
        def append(sheet, values): sheet.append([safe(x) for x in values])
        for row in reversed(self.list()):
            p=json.loads(row["payload"]); f=p["fields"]; tag=row["asset_tag"]
            append(ws,[tag,*[f.get(k) for k in order],p.get("condition"),*[p.get("checks",{}).get(k) for k in CHECKS],p.get("notes"),p.get("scanned_at"),p.get("saved_at"),"\n".join(p.get("warnings",[]))])
            for d in p.get("disks",[]):
                append(ds,[tag,*[d.get(k) for k in ("model","serial","size","media","bus","status","life_pct","life_source","wear_reported","temperature","smart_matched")]])
                append(adv,[tag,d.get("model"),d.get("serial"),d.get("size"),*[format_metric(d.get(k)) if isinstance(d.get(k),(list,bool)) else d.get(k) for k,_ in METRICS]])
                for attr in d.get("smart_attributes",[]):
                    append(attrs,[tag,d.get("model"),d.get("serial"),*[attr.get(k) for k in ("id","name","value","worst","threshold","raw","when_failed")]])
            for b in p.get("batteries",[]):
                append(bs,[tag,*[b.get(k) for k in ("name","design","full","health_pct","cycles")]])
            for stamp, h in self.history(row["id"]):
                append(hs,[tag,stamp,h.get("condition"),*[h.get("checks",{}).get(k) for k in CHECKS],h.get("notes")])
        for sh in wb:
            sh.freeze_panes="B2"
            sh.auto_filter.ref=sh.dimensions
            for cell in sh[1]:
                cell.font=Font(bold=True,color="FFFFFF")
                cell.fill=PatternFill("solid",fgColor="20354C")
            for col in sh.columns:
                width=max((len(str(c.value or "")) for c in col),default=10)
                sh.column_dimensions[get_column_letter(col[0].column)].width=min(55,max(15,width+2))
        wb.save(filename)
