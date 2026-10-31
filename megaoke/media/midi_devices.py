"""Choosing a MIDI output that actually exists.

Sites used to route MIDI through loopMIDI into 88emu (an SC-88 emulator), so a
saved settings value can name a port that is no longer there: driver removed,
emulator uninstalled, or the settings file copied to another machine. Failing
over to the built-in BASSMIDI soundfont keeps the machine playable instead of
raising at song start.

The policy is pure (no mido, no Qt) so it is unit-testable without hardware.
"""
BASS_PORT_0 = "Soundfont (BASSMIDI) Port 0"
BASS_PORT_1 = "Soundfont (BASSMIDI) Port 1"

DEFAULT = "Default"


def _bass_port(port_index: int) -> str:
    return BASS_PORT_1 if port_index else BASS_PORT_0


def resolve_output_name(configured, available, port_index: int = 0):
    """Return ``(device_name, changed)`` for a MIDI output.

    Order of preference:
      1. the configured name, exactly as saved;
      2. a case-insensitive exact match (port names differ by case across drivers);
      3. a configured name that is a substring of an available port;
      4. the built-in BASSMIDI port for this slot, then the other slot;
      5. ``Default`` (lets mido pick the system default).
    """
    configured = (configured or "").strip()
    names = [name for name in (available or []) if name]

    if configured and configured in names:
        return configured, False

    lowered = configured.lower()
    if lowered:
        for name in names:
            if name.lower() == lowered:
                return name, name != configured
        for name in names:
            if lowered in name.lower():
                return name, name != configured

    fallback = _bass_port(port_index)
    if fallback in names:
        return fallback, True
    other = _bass_port(1 - port_index)
    if other in names:
        return other, True

    if configured == DEFAULT:
        return DEFAULT, False
    return DEFAULT, True
