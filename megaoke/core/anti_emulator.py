"""
anti_emulator.py — Detects ANDROID-hosted Wine emulation only
================================================================
Targets: Winlator, Winlator Cmod, GameBox, ExaGear (Eltechs), JoiPlay
(Wine plugin), Limbo PC Emulator (QEMU), Termux+Wine/Box64/Box86, and
generic Wine-for-Android builds.

IMPORTANT: This module deliberately does NOT flag plain Wine on a real
x86/x64 Linux desktop. These Android tools are Wine or x86-translation
builds running on actual ARM phone/tablet hardware.
That ARM-under-the-hood fact is the one thing that can't be hidden
without breaking the emulator itself, so the checks here focus on:

  1. Native CPU architecture (ARM vs real x86/x64) — the strongest signal
  2. CPU name string leaking an ARM/mobile SoC vendor
  3. Android/Winlator/Termux-specific paths & env vars
  4. Touch-only input with no mouse (phone/tablet UI, not desktop)

A desktop Linux user running Wine on a real Intel/AMD/x86 machine will
NOT trigger any of these, because their native architecture is genuinely
x86/x64 and there's no Android filesystem or touch-only input underneath.

Usage (call ONCE, at the very top of main(), before QApplication):

    from megaoke.core.anti_emulator import is_android_emulated
    detected, reasons = is_android_emulated()
    if detected:
        ...
"""

import os
import sys
import ctypes
from ctypes import wintypes


# ---------------------------------------------------------------------
# 1. Native CPU architecture check (strongest signal)
# ---------------------------------------------------------------------

IMAGE_FILE_MACHINE_UNKNOWN = 0x0000
IMAGE_FILE_MACHINE_I386    = 0x014c
IMAGE_FILE_MACHINE_AMD64   = 0x8664
IMAGE_FILE_MACHINE_ARM     = 0x01c0
IMAGE_FILE_MACHINE_ARM64   = 0xAA64
IMAGE_FILE_MACHINE_ARMNT   = 0x01c4

ARM_NATIVE_MACHINES = (
    IMAGE_FILE_MACHINE_ARM,
    IMAGE_FILE_MACHINE_ARM64,
    IMAGE_FILE_MACHINE_ARMNT,
)


def _check_native_arm_cpu():
    """
    Uses IsWow64Process2 to query the *native* machine architecture of
    the host, independent of whatever architecture Box64/Box86 is
    presenting to the process. Real x86/x64 desktops (Windows or Linux
    via Wine) always report AMD64/I386 here. Android phones running
    Winlator report ARM/ARM64, because that's the physical chip.
    """
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.WinDLL("kernel32.dll")
        IsWow64Process2 = getattr(kernel32, "IsWow64Process2", None)
        if IsWow64Process2 is None:
            return False  # API not present (very old Windows) — skip, don't guess

        process_machine = wintypes.USHORT(0)
        native_machine = wintypes.USHORT(0)
        handle = kernel32.GetCurrentProcess()

        ok = IsWow64Process2(
            handle,
            ctypes.byref(process_machine),
            ctypes.byref(native_machine),
        )
        if not ok:
            return False

        return native_machine.value in ARM_NATIVE_MACHINES
    except Exception:
        return False


# ---------------------------------------------------------------------
# 2. CPU name string leaking a mobile SoC vendor
# ---------------------------------------------------------------------

MOBILE_SOC_KEYWORDS = (
    "snapdragon", "qualcomm", "exynos", "kirin", "mediatek", "mt6",
    "mt8", "unisoc", "arm cortex", "cortex-a", "arm64", "aarch64",
)


def _check_cpu_name_string():
    """The registry's ProcessorNameString is normally something like
    'Intel(R) Core(TM) i7...' or 'AMD Ryzen...'. Under Box64 on a phone
    it commonly leaks the real ARM/mobile SoC name instead."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        )
        val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        val_lower = str(val).lower()
        return any(kw in val_lower for kw in MOBILE_SOC_KEYWORDS)
    except Exception:
        return False


# ---------------------------------------------------------------------
# 3. Android / Winlator / Termux specific paths & env vars
# ---------------------------------------------------------------------

ANDROID_ENV_MARKERS = (
    "WINLATOR", "TERMUX_VERSION", "ANDROID_ROOT", "ANDROID_DATA",
    "ANDROID_STORAGE", "BOX64_LOG", "BOX86_LOG",
    "EXAGEAR", "EAGLEMODE",       # ExaGear (Eltechs)
    "WINLATOR_CMOD",              # Winlator Cmod fork
    "JOIPLAY",                    # JoiPlay Wine plugin
)

ANDROID_PATH_MARKERS = (
    "winlator", "com.winlator", "gamebox", "com.gamebox", "termux",
    "/data/data/", "/data/user/", "/storage/emulated",
    "exagear", "eltechs", "com.eltechs",      # ExaGear
    "winlatorcmod", "com.winlator.cmod",      # Winlator Cmod
    "joiplay", "com.joiplay",                 # JoiPlay
    "limbo", "com.limbo",                     # Limbo PC Emulator (QEMU)
)


def _check_android_env_vars():
    return any(name in os.environ for name in ANDROID_ENV_MARKERS)


def _check_android_paths():
    """Checks common places an Android-hosted Wine prefix leaks its
    real filesystem layout: current working dir, executable path, and
    the Z: drive mapping (Wine's default mapping of the host root)."""
    candidates = []
    try:
        candidates.append(os.getcwd())
    except Exception:
        pass
    try:
        candidates.append(sys.executable or "")
    except Exception:
        pass
    try:
        candidates.append(os.environ.get("WINEPREFIX", ""))
    except Exception:
        pass

    # Z: drive on Wine maps to host filesystem root — if we can list it
    # and it looks like an Android layout, that's a strong tell.
    try:
        z_root = r"Z:\\"
        if os.path.isdir(z_root):
            entries = " ".join(os.listdir(z_root)).lower()
            candidates.append(entries)
    except Exception:
        pass

    blob = " ".join(c for c in candidates if c).lower()
    return any(marker in blob for marker in ANDROID_PATH_MARKERS)


# ---------------------------------------------------------------------
# 4. Touch-only input, no mouse — phone/tablet UI signal (supporting,
#    not decisive on its own; combined with the above it's a good tell)
# ---------------------------------------------------------------------

SM_MAXIMUMTOUCHES = 95
SM_CMOUSEBUTTONS = 43


def _check_touch_only_no_mouse():
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32.dll")
        max_touches = user32.GetSystemMetrics(SM_MAXIMUMTOUCHES)
        mouse_buttons = user32.GetSystemMetrics(SM_CMOUSEBUTTONS)
        return max_touches > 0 and mouse_buttons == 0
    except Exception:
        return False


# ---------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------

def is_android_emulated():
    """
    Returns (bool_detected, list_of_reasons).

    Decision rule: the native-ARM-CPU check (#1) or CPU name leak (#2)
    is treated as decisive on its own, since a real x86/x64 desktop
    running Wine can never trigger those. Path/env markers (#3) are
    also decisive since they only exist inside Android containers.
    Touch-only-no-mouse (#4) is supporting evidence only and never
    triggers a block by itself, to avoid false positives on legit
    touchscreen-equipped Windows desktops/laptops.
    """
    reasons = []

    if _check_native_arm_cpu():
        reasons.append("native_arm_cpu")
    if _check_cpu_name_string():
        reasons.append("mobile_soc_cpu_name")
    if _check_android_env_vars():
        reasons.append("android_env_vars")
    if _check_android_paths():
        reasons.append("android_filesystem_paths")

    decisive = len(reasons) > 0

    if _check_touch_only_no_mouse():
        reasons.append("touch_only_no_mouse (supporting only)")

    return (decisive, reasons)


if __name__ == "__main__":
    detected, reasons = is_android_emulated()
    print(f"Android-hosted emulation detected: {detected}")
    if reasons:
        print("Signals matched:", ", ".join(reasons))