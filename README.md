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
- For enhanced SMART reporting, optionally obtain the official Windows portable smartmontools files from https://www.smartmontools.org/ (installer extract-only option). Copy the contents of its bin directory into Tools beside IT-Inventory.exe. The scanner automatically detects Tools/smartctl.exe or an existing installation. It does not run self-tests, change SMART settings or write to scanned drives.
- NVMe life remaining uses 100 minus SMART percentage used (clamped to zero). A nonzero supported Windows SSD wear counter is an additional estimate. SATA/HDD life may be unknown; SMART pass is not a guarantee against failure. SMART is matched by serial, not guessed by drive order.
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
