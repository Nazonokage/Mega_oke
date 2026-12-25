# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [('Changelogs.md', '.')]
datas += collect_data_files('pykakasi')
datas += collect_data_files('pypinyin')
datas += collect_data_files('korean_romanizer')


a = Analysis(
    ['megaoke.pyw'],
    pathex=[],
    binaries=[('bass.dll', '.'), ('bassmidi.dll', '.')],
    datas=datas,
    hiddenimports=collect_submodules('mido') + ['rtmidi'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['vlc'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MegaOke',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='MegaOke',
)
