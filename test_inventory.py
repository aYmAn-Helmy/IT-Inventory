import tempfile, unittest, sqlite3
from contextlib import closing
from pathlib import Path
from openpyxl import load_workbook
from hardware import summarize,health,valid_serial,CHECKS,FIELDS
from inventory import Inventory

class HardwareTests(unittest.TestCase):
    def test_battery(self):
        self.assertEqual(health(40000,50000),80)
        self.assertIsNone(health(0,0))
        self.assertIsNone(health(None,50000))
        self.assertIsNone(health(4294967295,50000))
    def test_serial(self):
        self.assertTrue(valid_serial("AB123"))
        for x in ("Unknown","To be filled by O.E.M.","000000","Default string",""):
            self.assertFalse(valid_serial(x))
    def test_storage(self):
        raw={"physical":[{"FriendlyName":"SSD","SerialNumber":"A1","Size":512000000000,"BusType":17,"MediaType":4,"HealthStatus":0},
                         {"FriendlyName":"USB stick","SerialNumber":"USB","BusType":7,"Size":32000000000}]}
        smart=[{"serial_number":"A1","smart_status":{"passed":True},"nvme_smart_health_information_log":{"percentage_used":12,"critical_warning":0}}]
        f,d,b=summarize(raw,smart,[{"name":"Battery","full":40000,"design":50000}])
        self.assertEqual(len(d),1); self.assertEqual(d[0]["life_pct"],88)
        self.assertEqual(d[0]["size"],"512 GB")
        self.assertIn("80.0%",f["battery_health"])
        self.assertIn("Healthy",d[0]["status"])
        _,d,_=summarize(raw,[{"serial_number":"OTHER","nvme_smart_health_information_log":{"percentage_used":12}}],[])
        self.assertIsNone(d[0]["life_pct"])
    def test_smart_warning(self):
        _,d,_=summarize({"physical":[{"SerialNumber":"A1","BusType":"NVMe","HealthStatus":"Healthy"}]},[{"serial_number":"A1","nvme_smart_health_information_log":{"percentage_used":105,"critical_warning":1}}],[])
        self.assertEqual(d[0]["life_pct"],0)
        self.assertIn("WARNING",d[0]["status"])

class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Inventory(self.temp.name)
    def tearDown(self): self.temp.cleanup()
    def record(self,serial="ABC123",tag=""):
        return {"fields":dict.fromkeys(FIELDS,"Unknown")|{"serial":serial,"model":"Test laptop","manufacturer":"Test"},
                "asset_tag":tag,"checks":dict.fromkeys(CHECKS,"Not tested"),"notes":"=1+1","condition":"Ready",
                "disks":[],"batteries":[],"warnings":[]}
    def test_save_duplicate_update_history(self):
        p=self.record(); i,tag=self.db.save(p)
        self.assertEqual(tag,"LAP-0001"); self.assertEqual(self.db.find(p)["id"],i)
        with self.assertRaises(ValueError): self.db.save(self.record("abc123"))
        p["notes"]="Repair"; self.db.save(p,i)
        self.assertEqual(len(self.db.list()),1); self.assertEqual(len(self.db.history(i)),2)
        self.assertEqual(self.db.get(i)["notes"],"Repair")
    def test_invalid_serial_requires_tag(self):
        with self.assertRaises(ValueError): self.db.save(self.record("Unknown"))
        self.db.save(self.record("Unknown","MANUAL-42"))
        with self.assertRaises(ValueError): self.db.save(self.record("Unknown","manual-42"))
    def test_backup_export(self):
        self.db.save(self.record())
        p=self.db.backup(); self.assertTrue(p.exists())
        with closing(sqlite3.connect(p)) as c: self.assertEqual(c.execute("select count(*) from assets").fetchone()[0],1)
        x=Path(self.temp.name)/"export.xlsx"; self.db.export(x)
        wb=load_workbook(x)
        try:
            self.assertEqual(wb.sheetnames,["Inventory","Disks","Batteries","Inspection History","Advanced Disk Health","ATA SMART Attributes"])
            ws=wb["Inventory"]
            col=[c.value for c in ws[1]].index("Notes")+1
            self.assertEqual(ws.cell(2,col).data_type,"s")
            self.assertEqual(ws.cell(2,col).value,"'=1+1")
        finally: wb.close()
class AdvancedDiskTests(unittest.TestCase):
    def test_nvme_details(self):
        raw={"physical":[{"FriendlyName":"NVMe","SerialNumber":"A1","BusType":17,"MediaType":4,"HealthStatus":0}]}
        smart=[{"serial_number":"A1","smart_status":{"passed":True},"nvme_smart_health_information_log":{"percentage_used":3,"critical_warning":0,"data_units_written":2000000,"media_errors":0,"power_on_hours":100}}]
        _,d,_=summarize(raw,smart,[])
        self.assertEqual(d[0]["assessment"],"GOOD")
        self.assertEqual(d[0]["life_pct"],97)
        self.assertEqual(d[0]["host_written_tb"],1.024)
        self.assertEqual(d[0]["power_on_hours"],100)
        smart[0]["nvme_smart_health_information_log"]["media_errors"]=1
        self.assertEqual(summarize(raw,smart,[])[1][0]["assessment"],"POOR")
        self.assertEqual(summarize(raw,[],[])[1][0]["assessment"],"UNKNOWN")
    def test_ata(self):
        raw={"physical":[{"FriendlyName":"SATA SSD","SerialNumber":"S1","BusType":11,"MediaType":4,"HealthStatus":0}]}
        smart=[{"serial_number":"S1","smart_status":{"passed":True},"ata_smart_attributes":{"table":[{"id":231,"name":"SSD_Life_Left","value":92,"raw":{"value":8}},{"id":197,"name":"Current_Pending_Sector","raw":{"value":2}}]}}]
        d=summarize(raw,smart,[])[1][0]
        self.assertEqual(d["life_pct"],92)
        self.assertEqual(d["pending"],2)
        self.assertEqual(d["assessment"],"POOR")
        self.assertIsNone(d["host_written_tb"])
    def test_old_payload_export(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Inventory(folder)
            db.save({"fields":dict.fromkeys(FIELDS,"Unknown")|{"serial":"LEGACY-1"},"condition":"Ready","disks":[{"model":"old","size":"512 GB"}]})
            path=Path(folder)/"legacy.xlsx"; db.export(path)
            wb=load_workbook(path)
            try: self.assertEqual(wb["Advanced Disk Health"]["B2"].value,"old")
            finally: wb.close()

class MatchingTests(unittest.TestCase):
    def test_nvme_different_serial_physical_index(self):
        raw={"physical":[{"FriendlyName":"WD PC SN5000S","SerialNumber":"001B_448B_4F10_59FA.","Size":512000000000,"BusType":17}],
             "disk_numbers":[{"FriendlyName":"WD PC SN5000S","SerialNumber":"WD123","Size":512000000000,"Number":0,"BusType":17}]}
        smart=[{"_physical_index":0,"serial_number":"WD123","smart_status":{"passed":True},"nvme_smart_health_information_log":{"percentage_used":2,"critical_warning":0}}]
        d=summarize(raw,smart,[])[1][0]
        self.assertEqual(d["life_pct"],98)
        self.assertEqual(d["physical_index"],0)
    def test_duplicate_model_rejected(self):
        x={"FriendlyName":"WD","SerialNumber":"A1","Size":512000000000,"BusType":17}
        raw={"physical":[x,dict(x,SerialNumber="A2")]}
        smart=[{"model_name":"WD","user_capacity":{"bytes":512000000000},"serial_number":"OTHER","smart_status":{"passed":True}}]
        self.assertTrue(all(not d["smart_matched"] for d in summarize(raw,smart,[])[1]))
    def test_native_log(self):
        from nvme_native import parse_health_log
        log=bytearray(512); log[1:3]=(322).to_bytes(2,"little"); log[3]=100; log[4]=10; log[5]=2
        log[128:144]=(140).to_bytes(16,"little")
        result=parse_health_log(log)
        self.assertEqual(result["temperature"],49)
        self.assertEqual(result["percentage_used"],2)
        self.assertEqual(result["power_on_hours"],140)
        with self.assertRaises(ValueError): parse_health_log(bytes(512))

if __name__=="__main__": unittest.main()
