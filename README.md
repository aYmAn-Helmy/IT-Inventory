# AYMAN IT Inventory

Personal, offline laptop inventory for Windows 10/11 x64. The application reads hardware information, provides assisted manual tests, saves inspections on a USB drive and exports Excel.

## Download and use

1. Open the repository's **Actions** tab, select **Build Windows Portable**, open a successful run and download the **IT-Inventory-Windows-x64** artifact.
2. Extract the entire ZIP into a writable folder on your USB drive. Keep the EXE and _internal folder together.
3. Run **IT-Inventory.exe**. For SMART access, try right-click > Run as administrator if permitted by your IT policy.
4. Click **Start Scan**, verify the reported values, perform the manual tests, select the condition and add notes.
5. Click **Save & Next**, close the program and safely eject the USB. Repeat on the next laptop.
6. The **Saved inventory** tab supports search, editing, inspection history, Excel export and a consistent SQLite backup.

No setup, internet, account or Python installation is needed on the inspected laptop. All collected data lives in Data/inventory.db next to the EXE. Keep a backup of that folder; never upload it to this repository.

## Disk and battery health

- Windows CIM/Storage APIs provide physical drive models, capacity, bus, media, status and available reliability counters. USB/SD drives are excluded when identified.
- Smartmontools 7.5 is bundled automatically in the Windows ZIP, with upstream source and license. The executable runs offline and reads extended SMART data (`smartctl -x -j`). Windows data remains a fallback. Use Run as administrator if permissions block access. No write tests or self-tests are started.
- Click **Disk Health** after Start Scan to see per-drive assessment, source, power-on hours, cycles, temperature, NVMe writes/reads, spare, warnings, ATA sector/error counts and raw attributes where supported. Excel includes **Advanced Disk Health** and **ATA SMART Attributes**. Older saved records remain compatible; rescan a laptop to populate new fields.
- NVMe life remaining is 100 minus percentage used (clamped to zero). Known vendor-named normalized ATA remaining-life attributes and supported Windows SSD wear are secondary estimates. No universal HDD health percentage is invented. GOOD/CAUTION/POOR/CRITICAL/UNKNOWN are advisory, not Hard Disk Sentinel scores or surface-test results. SMART is matched using a verified Windows physical drive number, serial, or unambiguous exact model and byte capacity. Native read-only Windows NVMe health-log queries provide a fallback when smartctl cannot retrieve the log. Scan details includes administrator status, failed queries and matching diagnostics. Unknown data remains unknown. Battery logic is unchanged.
- To upgrade: close the old program, back up the entire Data folder, extract the new ZIP to a separate directory and copy Data into that directory.
- Battery health = full charge capacity / design capacity, from powercfg XML or WMI. Missing values remain Unknown. Health is distinct from current charge level.
- Screen, keyboard and sound tests are built in; camera/microphone/network launch Windows tools. The technician explicitly marks each check. No automatic pass is assigned.
- If BIOS serial is missing, enter the actual chassis serial or your own unique asset tag. Existing serials require confirmation to update.
- The program does not transmit device data. It creates a temporary battery report and writes only its local database/exports.

## Build locally (Windows x64)

    py -3.11 -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe -m unittest -v
    .venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --onedir --name IT-Inventory app.py

The output is dist/IT-Inventory/. Copy the entire folder, not only the EXE. Run from source using .venv\Scripts\python.exe app.py.

## Verification

The workflow runs unit tests and builds a Windows x64 portable folder. Actual battery, SMART, camera, and keyboard behavior must be verified on physical Windows laptops; virtual build runners cannot certify hardware compatibility. See the test file for automated coverage. The binary is unsigned and Windows may display a SmartScreen warning; verify the source/build before using it.
