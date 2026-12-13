"""AYMAN IT Inventory — portable desktop application."""
import copy, json, os, queue, sqlite3, sys, threading, traceback
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from hardware import ROOT, FIELDS, CHECKS, STATES, scan
from inventory import Inventory, CONDITIONS
from disk_health import METRICS, format_metric

LABELS=dict(zip(FIELDS,["Manufacturer","Model","Serial number","Computer name","Processor",
    "Installed RAM","RAM details","Physical disks","Disk health / SSD life","Battery health",
    "Battery cycles","Graphics","Windows","BIOS version"]))
BG="#101923"; PANEL="#172433"; FG="#e9f1f7"; MUTED="#9eb4c7"; ACCENT="#297cbb"
class Scroll(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent)
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=0)
        bar=ttk.Scrollbar(self,orient="vertical",command=self.canvas.yview)
        self.inner=ttk.Frame(self.canvas,padding=(18,12))
        win=self.canvas.create_window((0,0),window=self.inner,anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left",fill="both",expand=True)
        bar.pack(side="right",fill="y")
        self.inner.bind("<Configure>",lambda e:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",lambda e:self.canvas.itemconfigure(win,width=e.width))
        self.bind_all("<MouseWheel>",self.wheel,add="+")
    def wheel(self,event):
        if not self.winfo_ismapped(): return
        if str(event.widget).startswith(str(self)):
            self.canvas.yview_scroll(-int(event.delta/120),"units")
class App:
    def __init__(self,root,db):
        self.root=root; self.db=db; self.jobs=queue.Queue(); self.busy=False; self.edit_id=None
        self.details={}; self.dirty=False; self.loading=False
        root.title("AYMAN IT Inventory")
        root.geometry("1160x790"); root.minsize(850,620); root.configure(bg=BG)
        style=ttk.Style(); style.theme_use("clam")
        style.configure(".",background=BG,foreground=FG,font=("Segoe UI",10))
        style.configure("TFrame",background=BG); style.configure("TLabel",background=BG,foreground=FG)
        style.configure("Title.TLabel",font=("Segoe UI",23,"bold"))
        style.configure("Muted.TLabel",foreground=MUTED)
        style.configure("Section.TLabel",font=("Segoe UI",13,"bold"),foreground="#8dc9f5")
        style.configure("TButton",background=PANEL,foreground=FG,padding=(12,7),borderwidth=0)
        style.map("TButton",background=[("active","#2b435b"),("disabled","#26313c")],foreground=[("disabled","#82919f")])
        style.configure("Accent.TButton",background=ACCENT,foreground="white",font=("Segoe UI",10,"bold"))
        style.map("Accent.TButton",background=[("active","#3595d9"),("disabled","#26313c")])
        style.configure("TEntry",fieldbackground=PANEL,foreground=FG,insertcolor=FG,padding=5)
        style.configure("TCombobox",fieldbackground=PANEL,foreground=FG,arrowcolor=FG,padding=4)
        style.map("TCombobox",fieldbackground=[("readonly",PANEL)],foreground=[("readonly",FG)])
        root.option_add("*TCombobox*Listbox.background",PANEL)
        root.option_add("*TCombobox*Listbox.foreground",FG)
        style.configure("TNotebook",background=BG,borderwidth=0)
        style.configure("TNotebook.Tab",background=PANEL,foreground=MUTED,padding=(18,9))
        style.map("TNotebook.Tab",background=[("selected","#264562")],foreground=[("selected",FG)])
        style.configure("Treeview",background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=30)
        style.configure("Treeview.Heading",background="#264562",foreground=FG,font=("Segoe UI",10,"bold"))
        style.map("Treeview",background=[("selected",ACCENT)])
        header=ttk.Frame(root,padding=(20,14)); header.pack(fill="x")
        ttk.Label(header,text="AYMAN  /  IT Inventory",style="Title.TLabel").pack(side="left")
        self.count=tk.StringVar(value="0 devices")
        ttk.Label(header,textvariable=self.count,style="Section.TLabel").pack(side="right")
        ttk.Label(root,text="Portable hardware audit  •  Offline  •  Read-only hardware checks",style="Muted.TLabel",padding=(20,0,20,10)).pack(anchor="w")
        self.tabs=ttk.Notebook(root); self.tabs.pack(fill="both",expand=True,padx=14)
        self.page=ttk.Frame(self.tabs); self.tabs.add(self.page,text="New / Edit inspection")
        self.library=ttk.Frame(self.tabs,padding=14); self.tabs.add(self.library,text="Saved inventory")
        self.build_form(); self.build_library()
        self.status=tk.StringVar(value="Ready — connect to a Windows laptop and click Scan.")
        ttk.Label(root,textvariable=self.status,style="Muted.TLabel",padding=(20,10),wraplength=1050).pack(fill="x")
        self.refresh()
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(150,self.poll)
    def section(self,parent,text,row):
        ttk.Label(parent,text=text,style="Section.TLabel").grid(row=row,column=0,columnspan=4,sticky="w",pady=(12,7))
    def build_form(self):
        actions=ttk.Frame(self.page,padding=(12,8)); actions.pack(fill="x")
        self.scan_btn=ttk.Button(actions,text="Start Scan",style="Accent.TButton",command=self.start_scan); self.scan_btn.pack(side="left",padx=4)
        self.save_btn=ttk.Button(actions,text="Save & Next",style="Accent.TButton",command=self.save); self.save_btn.pack(side="left",padx=4)
        ttk.Button(actions,text="Clear / New",command=self.new).pack(side="left",padx=4)
        ttk.Button(actions,text="Disk Health",command=self.show_disks).pack(side="left",padx=4)
        ttk.Button(actions,text="Scan details",command=self.show_details).pack(side="left",padx=4)
        self.progress=ttk.Progressbar(actions,mode="indeterminate",length=125)
        self.progress.pack(side="right",padx=8)
        scroll=Scroll(self.page); scroll.pack(fill="both",expand=True)
        p=scroll.inner
        for col in (1,3): p.columnconfigure(col,weight=1,uniform="entries")
        self.section(p,"01   DEVICE INFORMATION",0)
        self.vars={}
        self.tag=tk.StringVar(); self.tag.trace_add("write",self.mark_dirty)
        ttk.Label(p,text="Asset ID (optional)").grid(row=1,column=0,sticky="w",padx=(0,8),pady=4)
        ttk.Entry(p,textvariable=self.tag).grid(row=1,column=1,sticky="ew",padx=(0,14),pady=4)
        self.mode=tk.StringVar(value="New device")
        ttk.Label(p,textvariable=self.mode,style="Muted.TLabel").grid(row=1,column=2,columnspan=2,sticky="w")
        # Long or multi-disk fields span the full row.
        row=2; pending=[]
        long={"cpu","ram_detail","storage","disk_health","battery_health","gpu"}
        def field(k,r,c,span=1):
            v=tk.StringVar(value=""); self.vars[k]=v; v.trace_add("write",self.mark_dirty)
            ttk.Label(p,text=LABELS[k]).grid(row=r,column=c,sticky="w",padx=(0,8),pady=4)
            ttk.Entry(p,textvariable=v).grid(row=r,column=c+1,columnspan=span,sticky="ew",padx=(0,14),pady=4)
        for k in FIELDS:
            if k in long:
                if pending:
                    field(pending.pop(),row,0); row+=1
                field(k,row,0,3); row+=1
            else:
                pending.append(k)
                if len(pending)==2:
                    field(pending[0],row,0); field(pending[1],row,2); pending=[]; row+=1
        if pending: field(pending[0],row,0); row+=1
        self.section(p,"02   HARDWARE TESTS",row); row+=1
        tests=ttk.Frame(p); tests.grid(row=row,column=0,columnspan=4,sticky="w",pady=3); row+=1
        for name,cmd in [("Screen",self.screen_test),("Keyboard",self.keyboard_test),("Sound",self.sound_test),
                         ("Camera",lambda:self.launch("microsoft.windows.camera:")),
                         ("Microphone",lambda:self.launch("ms-settings:sound")),
                         ("Network",lambda:self.launch("ms-settings:network-status"))]:
            ttk.Button(tests,text=name,command=cmd).pack(side="left",padx=(0,5))
        ttk.Label(p,text="Tests assist manual inspection. Set Pass / Fail only after verifying each component.",style="Muted.TLabel",wraplength=780).grid(row=row,column=0,columnspan=4,sticky="w",pady=5); row+=1
        self.checkvars={}
        for i,k in enumerate(CHECKS):
            r=row+i//2; c=2*(i%2)
            v=tk.StringVar(value="Not tested"); self.checkvars[k]=v; v.trace_add("write",self.mark_dirty)
            ttk.Label(p,text=k).grid(row=r,column=c,sticky="w",padx=(0,8),pady=3)
            ttk.Combobox(p,textvariable=v,values=STATES,state="readonly",width=17).grid(row=r,column=c+1,sticky="ew",padx=(0,14),pady=3)
        row+=(len(CHECKS)+1)//2
        self.section(p,"03   OVERALL CONDITION & NOTES",row); row+=1
        self.condition=tk.StringVar(value=CONDITIONS[0]); self.condition.trace_add("write",self.mark_dirty)
        ttk.Label(p,text="Condition").grid(row=row,column=0,sticky="w")
        ttk.Combobox(p,textvariable=self.condition,values=CONDITIONS,state="readonly").grid(row=row,column=1,sticky="ew",padx=(0,14)); row+=1
        self.notes=tk.Text(p,height=5,bg=PANEL,fg=FG,insertbackground=FG,relief="flat",font=("Segoe UI",10),wrap="word",padx=8,pady=8)
        self.notes.grid(row=row,column=0,columnspan=4,sticky="ew",pady=8)
        self.notes.bind("<<Modified>>",self.notes_changed)
    def build_library(self):
        bar=ttk.Frame(self.library); bar.pack(fill="x",pady=(0,10))
        ttk.Label(bar,text="Search").pack(side="left")
        self.search=tk.StringVar()
        ttk.Entry(bar,textvariable=self.search,width=25).pack(side="left",padx=8)
        self.search.trace_add("write",lambda *a:self.refresh())
        for name,cmd in [("Open / Edit",self.open_selected),("History",self.show_history),("Export Excel",self.export),("Backup DB",self.backup)]:
            ttk.Button(bar,text=name,command=cmd).pack(side="left",padx=3)
        self.filter=tk.StringVar(value="All")
        ttk.Combobox(bar,textvariable=self.filter,values=["All",*CONDITIONS],state="readonly",width=15).pack(side="right")
        self.filter.trace_add("write",lambda *a:self.refresh())
        columns=("tag","serial","model","ram","storage","battery","condition","updated")
        names=("Asset ID","Serial","Model","RAM","Storage","Battery","Condition","Last saved")
        widths=(100,125,170,90,240,125,110,170)
        wrap=ttk.Frame(self.library); wrap.pack(fill="both",expand=True)
        self.tree=ttk.Treeview(wrap,columns=columns,show="headings",selectmode="browse")
        for k,n,w in zip(columns,names,widths):
            self.tree.heading(k,text=n); self.tree.column(k,width=w,minwidth=70,stretch=True)
        y=ttk.Scrollbar(wrap,orient="vertical",command=self.tree.yview); x=ttk.Scrollbar(wrap,orient="horizontal",command=self.tree.xview)
        self.tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        self.tree.grid(row=0,column=0,sticky="nsew"); y.grid(row=0,column=1,sticky="ns"); x.grid(row=1,column=0,sticky="ew")
        wrap.rowconfigure(0,weight=1); wrap.columnconfigure(0,weight=1)
        self.tree.bind("<Double-1>",lambda e:self.open_selected())
        ttk.Label(self.library,text="Database: "+str(self.db.path),style="Muted.TLabel",wraplength=1000).pack(anchor="w",pady=8)
    def mark_dirty(self,*a):
        if not self.loading: self.dirty=True
    def notes_changed(self,e):
        if self.notes.edit_modified():
            self.mark_dirty(); self.notes.edit_modified(False)
    def allow_discard(self):
        return not self.dirty or messagebox.askyesno("Unsaved inspection","Discard unsaved changes?",parent=self.root)
    def reset(self):
        self.loading=True
        self.edit_id=None; self.details={}; self.tag.set(""); self.mode.set("New device")
        for v in self.vars.values(): v.set("")
        for v in self.checkvars.values(): v.set("Not tested")
        self.condition.set(CONDITIONS[0]); self.notes.delete("1.0","end"); self.notes.edit_modified(False)
        self.loading=False; self.dirty=False
    def new(self):
        if not self.busy and self.allow_discard(): self.reset(); self.status.set("New inspection ready.")
    def load(self,p,edit_id=None,dirty=False):
        self.reset(); self.loading=True
        self.details=copy.deepcopy(p); self.edit_id=edit_id
        self.tag.set(p.get("asset_tag",""))
        for k,v in self.vars.items(): v.set(p.get("fields",{}).get(k,"") or "")
        for k,v in self.checkvars.items(): v.set(p.get("checks",{}).get(k,"Not tested"))
        self.condition.set(p.get("condition",CONDITIONS[0])); self.notes.insert("1.0",p.get("notes",""))
        self.notes.edit_modified(False)
        self.mode.set("Editing saved asset" if edit_id is not None else "New device")
        self.loading=False; self.dirty=dirty
    def record(self):
        p=copy.deepcopy(self.details)
        p.update(fields={k:v.get().strip() or "Unknown" for k,v in self.vars.items()},
                 asset_tag=self.tag.get().strip(), checks={k:v.get() for k,v in self.checkvars.items()},
                 condition=self.condition.get(),notes=self.notes.get("1.0","end-1c").strip())
        p.setdefault("disks",[]); p.setdefault("batteries",[]); p.setdefault("warnings",[])
        return p
    def start_scan(self):
        if self.busy or not self.allow_discard(): return
        if sys.platform!="win32":
            messagebox.showerror("Windows required","Automatic hardware scan is available on Windows only."); return
        self.busy=True; self.scan_btn.state(["disabled"]); self.save_btn.state(["disabled"])
        self.progress.start(12); self.status.set("Scanning Windows hardware, SMART and battery data…")
        def worker():
            try: self.jobs.put(("ok",scan()))
            except Exception as e: self.jobs.put(("error",str(e)))
        threading.Thread(target=worker,daemon=True).start()
    def poll(self):
        try: kind,data=self.jobs.get_nowait()
        except queue.Empty: pass
        else:
            self.busy=False; self.progress.stop(); self.scan_btn.state(["!disabled"]); self.save_btn.state(["!disabled"])
            if kind=="ok":
                self.load(data,dirty=True)
                self.status.set("Scan complete. Verify data, perform manual tests, then Save & Next. "+str(len(data.get("warnings",[])))+" warning(s).")
                try:
                    old=self.db.find(data)
                    if old:
                        self.tag.set(old["asset_tag"])
                        self.mode.set("Existing serial detected — confirm update on save")
                except ValueError: pass
            else:
                self.status.set("Scan failed; manual entry is still available.")
                messagebox.showerror("Scan failed",data,parent=self.root)
        self.root.after(150,self.poll)
    def save(self):
        if self.busy: return
        p=self.record()
        if not any(v.get().strip() for v in self.vars.values()) and not self.tag.get().strip():
            messagebox.showwarning("Empty inspection","Scan or enter device details first."); return
        try:
            edit=self.edit_id
            existing=self.db.find(p)
            if existing and edit!=existing["id"]:
                if edit is not None: raise ValueError("That serial belongs to another saved asset.")
                if not messagebox.askyesno("Existing device",f'Update {existing["asset_tag"]} and keep its previous inspection in history?'): return
                edit=existing["id"]; p["asset_tag"]=existing["asset_tag"]
            _,tag=self.db.save(p,edit)
            self.reset(); self.refresh()
            self.status.set(f"Saved {tag}. Ready for next laptop.")
        except (ValueError,sqlite3.Error,OSError) as e: messagebox.showerror("Could not save",str(e))
    def refresh(self):
        rows=self.db.list(); self.count.set(f"{len(rows)} devices")
        self.tree.delete(*self.tree.get_children())
        q=self.search.get().casefold(); filt=self.filter.get()
        for r in rows:
            p=json.loads(r["payload"]); f=p["fields"]
            if filt!="All" and r["condition"]!=filt: continue
            if q and q not in (r["asset_tag"]+" "+r["payload"]).casefold(): continue
            self.tree.insert("","end",iid=str(r["id"]),values=(r["asset_tag"],r["serial"],r["manufacturer"]+" "+r["model"],f.get("ram"),f.get("storage"),f.get("battery_health"),r["condition"],r["updated"][:19].replace("T"," ")))
    def selected(self):
        s=self.tree.selection()
        if not s: messagebox.showinfo("Select a device","Choose a saved device first."); return None
        return int(s[0])
    def open_selected(self):
        if self.busy: return
        i=self.selected()
        if i is not None and self.allow_discard():
            p=self.db.get(i)
            if p: self.load(p,i); self.tabs.select(self.page); self.status.set("Editing saved asset. Save to record another inspection.")
    def text_window(self,title,content):
        w=tk.Toplevel(self.root); w.title(title); w.geometry("790x580"); w.configure(bg=BG)
        text=tk.Text(w,bg=PANEL,fg=FG,wrap="word",padx=14,pady=14,font=("Consolas",10))
        y=ttk.Scrollbar(w,command=text.yview); text.configure(yscrollcommand=y.set)
        y.pack(side="right",fill="y"); text.pack(fill="both",expand=True,padx=8,pady=8)
        text.insert("1.0",content); text.configure(state="disabled")
    def show_disks(self):
        disks=self.record().get("disks",[])
        if not disks:
            messagebox.showinfo("Disk Health","Run Start Scan or open a saved inspection with disk data."); return
        w=tk.Toplevel(self.root); w.title("Advanced Disk Diagnostics"); w.geometry("950x690"); w.configure(bg=BG)
        ttk.Label(w,text="ADVANCED DISK DIAGNOSTICS",style="Section.TLabel",padding=12).pack(anchor="w")
        ttk.Label(w,text="Read-only SMART assessment • Endurance is not overall health • Unknown means unavailable",style="Muted.TLabel",padding=(12,0,12,8),wraplength=890).pack(anchor="w")
        tabs=ttk.Notebook(w); tabs.pack(fill="both",expand=True,padx=12,pady=(0,12))
        for i,d in enumerate(disks):
            page=ttk.Frame(tabs); tabs.add(page,text=f'Disk {i+1} | {d.get("size","Unknown")}')
            scroll=Scroll(page); scroll.pack(fill="both",expand=True)
            p=scroll.inner; p.columnconfigure(1,weight=1)
            ttk.Label(p,text=d.get("model","Unknown"),style="Title.TLabel",wraplength=800).grid(row=0,column=0,columnspan=2,sticky="w")
            state=d.get("assessment","UNKNOWN")
            colors={"GOOD":"#4ade80","CAUTION":"#facc15","POOR":"#fb923c","CRITICAL":"#f87171","UNKNOWN":MUTED}
            ttk.Label(p,text=state,foreground=colors.get(state,MUTED),font=("Segoe UI",19,"bold")).grid(row=1,column=0,sticky="w",pady=8)
            life=d.get("life_pct")
            ttk.Label(p,text=f"SSD endurance remaining: {life}%" if life is not None else "SSD endurance: Unknown / not applicable",style="Section.TLabel").grid(row=1,column=1,sticky="w")
            rows=[("Serial",d.get("serial")),("Capacity",d.get("size")),("Media / bus",str(d.get("media","Unknown"))+" / "+str(d.get("bus","Unknown"))),("Reported status",d.get("status"))]
            rows.extend((label,d.get(key)) for key,label in METRICS if key not in {"assessment","life_pct"})
            for j,(label,v) in enumerate(rows,2):
                ttk.Label(p,text=label,style="Muted.TLabel").grid(row=j,column=0,sticky="nw",padx=(0,20),pady=3)
                ttk.Label(p,text=format_metric(v),wraplength=560).grid(row=j,column=1,sticky="w",pady=3)
            j=len(rows)+2
            ttk.Button(p,text="Raw ATA SMART attributes",command=lambda d=d:self.text_window("ATA SMART attributes",json.dumps(d.get("smart_attributes",[]),ensure_ascii=False,indent=2))).grid(row=j,column=0,columnspan=2,sticky="w",pady=12)
    def show_details(self):
        p=self.record()
        self.text_window("Hardware details",json.dumps({k:p.get(k) for k in ("scanned_at","fields","disks","batteries","warnings")},ensure_ascii=False,indent=2))
    def show_history(self):
        i=self.selected()
        if i is not None:
            self.text_window("Inspection history","\n\n".join(stamp+"\n"+json.dumps(p,ensure_ascii=False,indent=2) for stamp,p in self.db.history(i)))
    def export(self):
        filename=filedialog.asksaveasfilename(initialdir=str(self.db.directory),initialfile="IT-Inventory.xlsx",defaultextension=".xlsx",filetypes=[("Excel workbook","*.xlsx")])
        if not filename: return
        try: self.db.export(filename); self.status.set("Excel exported: "+filename); messagebox.showinfo("Export complete",filename)
        except Exception as e: messagebox.showerror("Export failed",str(e))
    def backup(self):
        try: p=self.db.backup(); self.status.set("Backup saved: "+str(p)); messagebox.showinfo("Backup complete",str(p))
        except Exception as e: messagebox.showerror("Backup failed",str(e))
    def screen_test(self):
        w=tk.Toplevel(self.root); w.attributes("-fullscreen",True)
        colors=["white","black","red","green","blue"]; index=[0]
        w.configure(bg=colors[0])
        l=tk.Label(w,text="Space / click: next color  •  Esc: close",bg="white",fg="black",font=("Segoe UI",12))
        l.place(relx=.5,rely=.97,anchor="center")
        def advance(e=None):
            index[0]=(index[0]+1)%len(colors); c=colors[index[0]]
            w.configure(bg=c); l.configure(bg=c,fg="white" if c in ("black","blue") else "black")
        w.bind("<Escape>",lambda e:w.destroy()); w.bind("<space>",advance); w.bind("<Button-1>",advance)
        w.focus_force()
    def keyboard_test(self):
        w=tk.Toplevel(self.root); w.title("Keyboard test — no keys are stored"); w.geometry("620x280"); w.configure(bg=BG)
        ttk.Label(w,text="Press every key you want to test",style="Section.TLabel",padding=20).pack()
        current=tk.StringVar(value="Waiting for key…"); seen=set()
        ttk.Label(w,textvariable=current,style="Title.TLabel",wraplength=570).pack(pady=10)
        count=tk.StringVar(value="0 unique keys"); ttk.Label(w,textvariable=count).pack()
        def pressed(e):
            seen.add(e.keysym); current.set(e.keysym); count.set(f"{len(seen)} unique keys — not a full pass guarantee")
        w.bind("<KeyPress>",pressed); ttk.Button(w,text="Close",command=w.destroy).pack(pady=20); w.focus_force()
    def sound_test(self):
        try:
            import winsound
            # Windows system sound through default audio output.
            winsound.PlaySound("SystemAsterisk",winsound.SND_ALIAS|winsound.SND_ASYNC)
            messagebox.showinfo("Sound test","Listen to the Windows sound and record Pass or Fail manually.")
        except Exception as e: messagebox.showerror("Sound test",str(e))
    def launch(self,uri):
        try: os.startfile(uri)
        except Exception as e: messagebox.showerror("Open Windows tool",str(e))
    def close(self):
        if self.busy and not messagebox.askyesno("Scan running","Close while scan is running?"): return
        if not self.allow_discard(): return
        self.root.destroy()

def main():
    root=tk.Tk()
    try:
        db=Inventory(ROOT/"Data")
        App(root,db)
        root.mainloop()
    except Exception as e:
        messagebox.showerror("IT Inventory",str(e)+"\n\nExtract the full folder to a writable USB or local drive.")
        root.destroy()
def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        db=Inventory(folder)
        db.save({"fields":dict.fromkeys(FIELDS,"Unknown")|{"serial":"TEST-0001"},"condition":"Ready","checks":{}})
        db.export(Path(folder)/"test.xlsx")
        if len(db.list())!=1 or not (Path(folder)/"test.xlsx").is_file():
            raise RuntimeError("Packaged database/export test failed")
    # Instantiate and exercise widgets on Windows CI where desktop creation is supported.
    root=tk.Tk()
    try:
        with tempfile.TemporaryDirectory() as folder:
            ui=App(root,Inventory(folder))
            root.update_idletasks()
            ui.reset()
    finally:
        root.destroy()

if __name__=="__main__":
    if "--self-test" in sys.argv: self_test()
    else: main()
