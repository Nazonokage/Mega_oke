# MegaOke — Monolith & Installer Plan

> Companion to [ARCHITECTURE.md](ARCHITECTURE.md). This is the *how*: turning the current
> source-folder app into **one installable EXE + a Setup.exe** that a customer can run on a
> clean Windows PC.
>
> **Also read:** [REPLATFORM_PLAN.md](REPLATFORM_PLAN.md) — the plan to drop VLC and
> loopMIDI/88emu entirely. If that lands first, §3/§6 below get simpler (`vlc\` and the
> loopMIDI step disappear); M0 of that plan is this document as written.
>
> **Status of this document:** draft v1, written from source inspection only. Nothing here has
> been built yet — the sandbox I reviewed in has no shell (see §9).

---

## 0. TL;DR — the recommended shape

```
MegaOke-Setup-27.3.67.exe         ← Inno Setup, per-user install, no UAC prompt
└─ %LOCALAPPDATA%\Programs\MegaOke\
   ├─ MegaOke.exe                 ← PyInstaller ONEDIR (not --onefile)
   ├─ _internal\                  ← Python runtime, PyQt5, code (PyInstaller 6 layout)
   ├─ bass.dll, bassmidi.dll      ← next to the exe (code searches APP_ROOT)
   ├─ vlc\                        ← libvlc.dll + libvlccore.dll + plugins\   (VLC 3.0.x)
   ├─ assets\                     ← icons, fonts, index, BGV, mtv, sounds, sf2
   ├─ 88emu\        (optional)    ← portable, GPLv3 + licence text, ROMs supplied by operator
   └─ redist\loopMIDISetup.exe (optional, elevated step)
%LOCALAPPDATA%\MegaOke\           ← NEW: writable user data (settings/logs/credits)
```

Why onedir and not `--onefile`:

| | onefile | **onedir** |
|---|---|---|
| startup | unpacks ~150–250 MB to `%TEMP%` every launch (5–15 s on HDD, AV scan each time) | instant |
| VLC plugins | must be extracted next to the EXE at runtime (writes to install dir) | just sit in `vlc\plugins` |
| antivirus | highest false-positive rate | normal |
| updatable | whole EXE replaced | file-level |
| "monolith" feel | one file | one folder + one shortcut |

The user experience is identical (one shortcut, one uninstaller). If you *must* have a single
file, `--onefile` still works because `setup_vlc_runtime()` understands `plugins.zip`, but you
inherit the startup tax and AV risk — not worth it for a karaoke machine.

---

## 1. Decisions you must make before building

| # | Decision | Default recommendation |
|---|---|---|
| **D1** | Where does the app install? | `%LOCALAPPDATA%\Programs\MegaOke` — **per-user, no admin**. Kiosk PCs often run a locked-down operator account. |
| **D2** | Where does user data live? | New `%LOCALAPPDATA%\MegaOke\` for settings/logs/credits; keep reading `~/megaoke.json` for backward compatibility (migration on first run). |
| **D3** | Sound source: 88emu+loopMIDI, or BASSMIDI+soundfont? | **Ship both paths, default to whichever your current machines use.** Adding a decent `.sf2` removes the loopMIDI driver + admin + reboot and the 88emu GPL/ROM problem from the critical path. |
| **D4** | Licensing | `licensing.py` is a **stub that always returns VALID**. Decide: restore the real implementation, or ship with voucher `credits.py` only and delete the activation UI. |
| **D5** | Song database location | Keep `idx_folder_path` user-configurable, default `C:\songfilepack` (matches current machines), with a first-run picker. Never force it inside the install dir. |
| **D6** | Python version | **3.11.x** (matches existing `__pycache__`, best PyQt5/VLC wheel coverage). 3.13 also works but pin one. |

---

## 2. Phase plan

Estimates assume one developer who knows the codebase loosely. Order matters — do not jump to
PyInstaller before P2.

### P0 — Secure the inputs *(≈ half a day)* — **blocking**

1. Find and copy the **`assets/`** folder (see ARCHITECTURE §11). Check:
   * `E:\Documents\karaoke_data\Mega_oke_files\mega tech a.rar`, `megaoke15 coin - Copy.rar`
   * the original karaoke PC: `C:\Program Files\MegaOke\assets`
   * `C:\songfilepack` (song DB, `mtvbgv/`)
2. Copy `bass.dll`, `bassmidi.dll`, `assets\`, `vlc\` (if any) somewhere **outside** the source tree as your `payload/` staging folder.
3. Get the VLC **3.0.x** runtime (`libvlc.dll`, `libvlccore.dll`, `plugins\`) — either from an installed VLC or the official `.zip`/`.7z` package. Verify it is 3.0.x, **not 4.x**.
4. `git init` + first commit **before touching a line of code**. This is your safety net for everything below.
5. Delete `__pycache__\` (both 3.11 artifacts and any 3.13 stragglers) and keep the old `megaoke15` folder only as a read-only reference.

### P1 — Reproducible dev environment *(≈ half a day)*

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python megaoke.pyw          # must run from source before you package it
```

`requirements.txt` now exists in this folder (pinned, with comments). Freeze the exact set once
it works:

```powershell
pip freeze > requirements.lock.txt
```

Quick sanity check of the two riskiest imports:

```powershell
python -c "import vlc; print(vlc.libvlc_get_version())"
python -c "import mido; print(mido.get_output_names())"
```

### P2 — Path refactor (the real work) *(≈ 1–2 days)*

Goal: **read-only install dir + writable user dir**, and no `C:/Program Files/...` anywhere.

**2.1** Put the whole decision in `config.py` (it is already the hub every module imports):

```python
# config.py — add next to APP_ROOT
def _get_user_data_root():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "MegaOke")
    return os.path.join(os.path.expanduser("~"), ".megaoke")

USER_DATA_ROOT = _get_user_data_root()
LOG_DIR        = os.path.join(USER_DATA_ROOT, "logs")
SETTINGS_FILE  = os.path.join(USER_DATA_ROOT, "settings.json")
CREDITS_FILE   = os.path.join(USER_DATA_ROOT, "credits.json")
BASS_CONFIG    = os.path.join(USER_DATA_ROOT, "bassmidi_config.json")

def asset_path(*parts):
    """Always resolves inside the install dir, never the cwd."""
    return os.path.join(APP_ROOT, "assets", *parts)
```

**2.2** Replace the ~8 hardcoded defaults in `KaraokeApp.load_config()`:

```python
'countdown_sprite_4': asset_path("s04.png"),
'background_images':  [asset_path("bg1.jpg"), asset_path("bg2.jpg"), asset_path("bg3.jpg")],
'numbersound_path':   asset_path("sounds"),      # was "assets/sound" — pick ONE folder
```

**2.3** One-time migration for existing installs (call right after `load_config()` merges):

```python
def _migrate_abs_paths(cfg):                     # in megaoke.pyw
    def fix(value):
        if not isinstance(value, str) or ":/" not in value:
            return value
        name = os.path.basename(value.replace("\\", "/"))
        for sub in ("", "icons", "sounds", "fonts", "sf2"):
            cand = asset_path(sub, name) if sub else asset_path(name)
            if os.path.exists(cand):
                return cand
        return value
    for k, v in list(cfg.items()):
        if "path" in k or k in ("background_images",):
            cfg[k] = [fix(x) for x in v] if isinstance(v, list) else fix(v)
    return cfg
```

**2.4** Keep `~/megaoke.json` **as a fallback source only** for v1: if it exists and the new
`%LOCALAPPDATA%\MegaOke\settings.json` does not, copy it over once. Never write to the home dir
root again. Same for `~/bassmidi_config.json` and `~/megaoke_credits.json` (the credits file is
money — migrate, never ignore it).

**2.5** Remove the duplicate VLC bootstrap: keep **one** `setup_vlc_runtime()` (the
`megaoke.pyw` version is the better one), delete the copy in `audio.py`, and call it before the
first `import vlc`. Two implementations that disagree is a latent bug, not a style issue.

**2.6** Stop calling `config.ensure_krk_structure()` against the install dir, or make it
read-only-tolerant (wrap in try/except and report instead of creating folders in Program Files).

*Exit criteria for P2:* app runs, saves settings, and shows the right background/countdown/SFX
after being copied to `D:\Some\Other\Folder\MegaOke`.

### P3 — PyInstaller build *(≈ 1–2 days, mostly fighting hooks)*

```powershell
pip install "pyinstaller==6.11.1"

pyinstaller --noconfirm --clean `
  --name MegaOke `
  --windowed `
  --contents-directory . `
  --icon assets\icons\kara.ico `
  --add-binary "bass.dll;." `
  --add-binary "bassmidi.dll;." `
  --hidden-import mido.backends.win32 `
  --exclude-module tkinter --exclude-module unittest `
  --noupx `
  megaoke.pyw
```

Key flags, explained:

| Flag | Why |
|---|---|
| `--contents-directory .` | PyInstaller 6 puts everything in `_internal\` by default. Flattening keeps `bass.dll` and `assets\` **next to the EXE**, which is exactly what `config.APP_ROOT` and `bassmidi._find_lib()` expect. (Alternative: keep `_internal\` and teach `_find_lib` to look there — more code, no benefit.) |
| `--windowed` | `megaoke.pyw` has no console; permanently kills the black window (the code currently hides it after the fact). |
| `--hidden-import mido.backends.win32` | mido loads backends by string import — PyInstaller cannot see it. |
| `--noupx` | UPX + Qt5 DLLs = crashes and AV flags. Do not use. |
| `--exclude-module tkinter` | Only `code_generator_gui.pyw` uses Tk; keep it out of the player. |

**Do not** put `assets\`, `vlc\`, `Sound\`, `88emu\` inside the PyInstaller build. Deliver them
from the installer (P4). Reason: assets are big, user-editable, and versioned independently of
the code — bundling them into the EXE folder structure makes updates painful.

> If you prefer a `.spec` file (recommended once flags settle), generate it with
> `pyi-makespec` using the same flags, then commit it. See §5 for a starting spec.

**VLC check after build:**

```powershell
Copy-Item -Recurse .\payload\vlc .\dist\MegaOke\vlc
.\dist\MegaOke\MegaOke.exe
```
The console lines to look for: `[VLC] Using bundled VLC from subfolder: ...\vlc` and no
`python-vlc library not found` warning.

**Build-time gotchas you will hit:**

* `resources_rc.py` (332k lines, ~5 MB) makes `Analysis` slow (minutes) — it is cached, be patient once.
* If `cv2` is installed, PyInstaller pulls OpenCV (~60 MB). It is optional for the app — if the
  build size matters, exclude it and accept "Camera" background being unavailable.
* `PyQt5.QtMultimedia` needs its DirectShow plugin — the hook handles it, verify SFX still plays.
* Windows Defender may quarantine a freshly built unsigned EXE: whitelist the build folder.

### P4 — Inno Setup installer *(≈ 1 day)*

```powershell
winget install JRSoftware.InnoSetup
iscc build\megaoke.iss
```

See §6 for a complete starting script. The installer is responsible for:

1. `dist\MegaOke\**` → `{app}` (code + `_internal` + bass DLLs)
2. `payload\assets\**` → `{app}\assets`
3. `payload\vlc\**` → `{app}\vlc`
4. `payload\88emu\**` (optional task) → `{app}\88emu` **+ its `LICENSE.md`**
5. `payload\redist\loopMIDISetup.exe` (optional, **elevated separately**) → `{app}\redist`
6. Start-menu + optional desktop shortcut, `.megabak` file association (nice-to-have)
7. Uninstaller that **keeps** `%LOCALAPPDATA%\MegaOke` unless the user ticks "remove my settings"
8. `THIRD-PARTY-LICENSES.txt` (VLC = LGPL/GPL, 88emu = GPLv3, BASS = commercial licence, fonts/icons per their terms)

**Do not** try to install the loopMIDI driver silently inside a per-user installer. It is a
kernel driver: ship it as a separate "Sound Setup" step that the operator runs once, elevated,
then reboots. The app already tolerates a missing MIDI device (`_open_port_by_name` falls back).

### P5 — Sign & ship *(≈ half a day + certificate lead time)*

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /f cert.pfx /p *** MegaOke-Setup-27.3.67.exe
```
An EV/OV code-signing cert is the only reliable cure for SmartScreen "unknown publisher" on a
karaoke machine that customers touch. Budget for it early — issuance takes days.

### P6 — After the installer works

* Move the version string to **one** place. Today it appears as `27.3.67` in at least
  `megaoke.pyw` (window title, splash, `Version 27.3.67`) and `diagnostics.APP_VERSION` in the
  old copy — they will drift.
* Add a 10-minute smoke test script (§7) and run it before every build.
* Only then consider refactoring `KaraokeApp` (2,000+ line methods era is over) — with a working
  installer and a smoke test, refactors become safe.

---

## 3. Target installed layout (reference)

```
%LOCALAPPDATA%\Programs\MegaOke\
├─ MegaOke.exe
├─ _internal\                     PyInstaller runtime (python311.dll, PyQt5, mido, …)
├─ bass.dll
├─ bassmidi.dll
├─ vlc\
│  ├─ libvlc.dll
│  ├─ libvlccore.dll
│  └─ plugins\                    ~200 .dll files
├─ assets\
│  ├─ icons\                      PNG/ICO, intro.mid, intro.mp3, arrow.gif, logo*.png
│  ├─ fonts\DS-DIGII.TTF
│  ├─ sounds\                     n0..n9.mp3, score1..5.mid, SFX
│  ├─ sf2\mega.sf2                optional (BASSMIDI path)
│  ├─ index\                      song DB (.megidx / .mgd) — or left on the data drive
│  ├─ BGV\, mtv\                  background videos
│  ├─ bg1..3.jpg, s01..s04.png
│  └─ defaults.json, newsong.lst, rankings.json
├─ signal\                        score "signal" frames (from v24 layout — confirm still used)
├─ Sound\                         legacy sound folder (confirm vs assets\sounds)
├─ 88emu\                         optional: 88emuPlayer.exe, 88EmuCli.exe, LICENSE.md, roms\
├─ redist\loopMIDISetup.exe       optional
├─ THIRD-PARTY-LICENSES.txt
└─ unins000.exe                   Inno uninstaller

%LOCALAPPDATA%\MegaOke\           created at first run (never by the installer)
├─ settings.json
├─ bassmidi_config.json
├─ credits.json
└─ logs\megaoke_log.txt, megaoke_log_crash_*.txt
```

---

## 4. What must change in code (checklist)

- [ ] `config.py`: `USER_DATA_ROOT`, `LOG_DIR`, `SETTINGS_FILE`, `CREDITS_FILE`, `BASS_CONFIG`, `asset_path()`
- [ ] `megaoke.pyw`: `config_path()` → `config.SETTINGS_FILE`; migrate legacy `~/megaoke.json`
- [ ] `megaoke.pyw`: `load_config()` defaults → `asset_path(...)` instead of `C:/Program Files/...`
- [ ] `megaoke.pyw`: `_migrate_abs_paths()` after merge
- [ ] `megaoke.pyw`: stop reading `SETTINGS_PATH` for `gpu_render_mode` (read the new settings file)
- [ ] `bassmidi.py`: `_CONFIG_PATH` → `config.BASS_CONFIG` (`~` fallback), default soundfont → `asset_path("sf2/mega.sf2")`
- [ ] `credits.py`: default path → `config.CREDITS_FILE`, migrate `~/megaoke_credits.json`
- [ ] `diagnostics.py`: log dir → `config.LOG_DIR`, migrate existing `~/Documents/MegaOke`
- [ ] `audio.py`: delete duplicate `_setup_vlc_path()`, call the one in `megaoke.pyw`
- [ ] `config.py`: `ensure_krk_structure()` tolerant of read-only install dirs
- [ ] version string single source of truth (`__version__` in one module, injected into title/splash/installer)
- [ ] `anti_emulator.py`: reconsider the silent `sys.exit(0)` on ARM64 Windows (log + message instead)

---

## 5. PyInstaller spec skeleton

Save as `build/megaoke.spec` and run `pyinstaller build/megaoke.spec --noconfirm --clean`.

```python
# build/megaoke.spec  — PyInstaller 6.x, onedir
# Build from the repo root:  pyinstaller build/megaoke.spec

block_cipher = None

datas = [
    # nothing from assets/ here on purpose — the installer ships them
    # ("assets", "assets"),
]

binaries = [
    ("bass.dll", "."),
    ("bassmidi.dll", "."),
]

hiddenimports = [
    "mido.backends.win32",     # loaded by string
]

a = Analysis(
    ["megaoke.pyw"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pydoc_data", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MegaOke",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                     # never UPX Qt5 / libvlc
    console=False,                 # windowed app
    icon="assets/icons/kara.ico",
    contents_directory=".",        # keep bass.dll / assets next to the EXE
    version="build/version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="MegaOke",
)
```

`build/version_info.txt` (used for both the EXE properties and Windows "Apps & features"):

```python
# generate with a small script rather than hand-editing
VSVersionInfo(
  ffi=FixedFileInfo(filevers=(27,3,67,0), prodvers=(27,3,67,0),
                    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
  kids=[
    StringFileInfo([StringTable('040904B0', [
        StringStruct('CompanyName', 'MegaOke'),
        StringStruct('FileDescription', 'MegaOke Karaoke Player'),
        StringStruct('FileVersion', '27.3.67'),
        StringStruct('InternalName', 'MegaOke'),
        StringStruct('OriginalFilename', 'MegaOke.exe'),
        StringStruct('ProductName', 'MegaOke'),
        StringStruct('ProductVersion', '27.3.67')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
```

---

## 6. Inno Setup script skeleton

Save as `build/megaoke.iss`. Paths assume:

```
payload\assets\        payload\vlc\        payload\88emu\        payload\redist\
dist\MegaOke\          (PyInstaller output)
```

```ini
#define AppName        "MegaOke"
#define AppVersion     "27.3.67"
#define AppPublisher   "MegaOke"
#define AppExe         "MegaOke.exe"
#define SourceRoot     ".."

[Setup]
AppId={{8E4C1B2A-7A64-4E1B-9C3D-0B7F5E2A9C11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; per-user install: no UAC, but Program Files is NOT writable -> assets live here, data in %LOCALAPPDATA%
OutputDir={#SourceRoot}\release
OutputBaseFilename=MegaOke-{#AppVersion}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#SourceRoot}\payload\assets\icons\kara.ico
UninstallDisplayIcon={app}\{#AppExe}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; SignTool=mysign            ; enable after you own a code-signing cert

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "sound88emu";  Description: "Copy the 88emu Sound Canvas player (GPLv3)"; GroupDescription: "Sound module:"; Flags: unchecked
Name: "loopmidi";    Description: "Copy the loopMIDI installer (run it separately, needs admin)"; GroupDescription: "Sound module:"; Flags: unchecked

[Files]
Source: "{#SourceRoot}\dist\MegaOke\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\payload\assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\payload\vlc\*";    DestDir: "{app}\vlc";    Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\payload\88emu\*";  DestDir: "{app}\88emu";  Flags: ignoreversion recursesubdirs createallsubdirs; Tasks: sound88emu
Source: "{#SourceRoot}\payload\redist\loopMIDISetup.exe"; DestDir: "{app}\redist"; Flags: ignoreversion; Tasks: loopmidi
Source: "{#SourceRoot}\THIRD-PARTY-LICENSES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
; driver install must be a deliberate, elevated step:
Filename: "{app}\redist\loopMIDISetup.exe"; Description: "Install loopMIDI (requires admin + reboot)"; Flags: nowait postinstall; Tasks: loopmidi

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
// Keep user data on uninstall unless the user explicitly opts out.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\MegaOke');
    if DirExists(DataDir) then
      if MsgBox('Also delete your settings, logs and credits?' + #13#10 + DataDir,
                mbConfirmation, MB_YESNO) = IDNO then
      begin
        // nothing: keep data
      end
      else
        DelTree(DataDir, True, True, True);
  end;
end;
```

Notes:
* `PrivilegesRequired=lowest` means **no admin prompt** — good for kiosk PCs, but the loopMIDI
  driver cannot be installed from here. That is why it is a separate post-install step.
* If your customers insist on `C:\Program Files`, switch `DefaultDirName={autopf}\MegaOke` and
  `PrivilegesRequired=admin`, and make sure P2 (writable-data split) is done first, otherwise
  settings and `assets/` writes fail.
* Add a firewall rule only if you actually use Smart Link:
  `netsh advfirewall firewall add rule name="MegaOke Smart Link" dir=in action=allow protocol=TCP localport=48080`
  (needs admin — offer it as an optional task, don't force it).

---

## 7. Verification matrix (definition of done)

Build a **clean VM** (no Python, no VLC, no loopMIDI) and check:

| # | Test | Pass condition |
|---|---|---|
| 1 | Install as a **standard user** | completes with no UAC prompt |
| 2 | Launch from Start Menu | splash → idle screen, no console window |
| 3 | Settings → change a colour → apply → restart | value persists in `%LOCALAPPDATA%\MegaOke\settings.json` |
| 4 | Load a song DB (`.megidx` and an encrypted `.mgd`) | both parse; encrypted DB is read-only but plays |
| 5 | Play a MIDI song | lyrics scroll, synth/device audible, transpose works |
| 6 | Play an MP3/MTV song | audio + video, tempo change keeps pitch |
| 7 | Background video (F7) + countdown + score SFX | all assets found (this is the P2 regression test) |
| 8 | Scoring run + ranking screen | score animation, ranking saved |
| 9 | Smart Link | phone connects to `ws://<ip>:48080`; queue + play works |
| 10 | Second instance `MegaOke.exe -rsv 1234` | forwards to running app, does not open a second window |
| 11 | Uninstall | app removed; settings kept (and optionally purged) |
| 12 | **Windows on ARM** machine | app starts (this is the `anti_emulator` false-positive check) |
| 13 | Copy the install folder to another PC / another path | still works (no absolute paths) |
| 14 | Reboot after loopMIDI install | MIDI device still enumerates; song plays |

Also add a 5-minute **smoke test** any dev can run after a build:

```powershell
.\dist\MegaOke\MegaOke.exe -logs --on
# then: load DB, play 1 MIDI, 1 MP3, F7 twice, F11, Esc, close
# check %LOCALAPPDATA%\MegaOke\logs\megaoke_log.txt for ERROR/WARN lines
```

---

## 8. Third-party artefacts you must ship (and their licences)

| Artefact | Where from | Licence action |
|---|---|---|
| PyQt5 / Qt 5.15.2 | pip wheel | LGPL — ship `LICENSE` + offer relink info (bundled as DLLs, acceptable) |
| python-vlc + `libvlc.dll`, `plugins/` | pip + VLC 3.0.x package | VLC is LGPL/GPL — ship `COPYING`, keep `vlc/` as separate folder |
| BASS + BASSMIDI (`bass.dll`, `bassmidi.dll`) | un4seen | **Commercial licence required for paid karaoke use** — verify you/your client own one |
| 88emu (`88emuPlayer.exe`) | TUS, GPLv3 | ship `LICENSE.md` + written offer for source; **ROMs are the operator's responsibility** |
| loopMIDI | Tobias Erichsen | freeware, redistribution terms must be checked; safest = link, don't bundle |
| Soundfont (if added) | your choice | check the SF2 licence before bundling |
| Icons/fonts (`DS-DIGII.TTF`, `score_bg(1).png`, logo) | project assets | confirm ownership before shipping |

---

## 9. Known limits of this plan

* **Not executed yet.** The sandbox I reviewed in could not spawn a shell (a Windows file-permission
  error on the workspace root), so no build, no `pip install`, no PyInstaller run was performed.
  Every command above is standard and verifiable, but treat §5/§6 as drafts to iterate on.
* Line counts and version strings come from reading the source; the `assets/` folder was **not**
  available, so the asset manifest in §3 is reconstructed from code references (§7 of
  ARCHITECTURE.md) and may miss files.
* `signal\` and `Sound\` folders exist in the v24 distribution but are **not** referenced by v27
  code paths I inspected — confirm before shipping them.
* Whether `mido` uses its `win32` backend or `python-rtmidi` on your machines depends on what is
  actually installed there. Check with `mido.get_output_names()` on the real karaoke PC.

---

## 10. Suggested order of work (one-line version)

1. Find `assets/` → 2. `git init` → 3. `requirements.txt` + venv → 4. path refactor (P2) →
5. PyInstaller onedir → 6. Inno Setup → 7. clean-VM test → 8. sign → 9. ship → 10. refactor `KaraokeApp`.
