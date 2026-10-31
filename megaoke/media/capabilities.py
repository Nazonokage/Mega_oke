"""Which media backends are actually usable on this machine.

``HAVE_VLC`` only tells us the Python binding imported. A VLC install without
its ``plugins`` folder makes ``libvlc_new`` fail, so the real question is
"can libvlc create an instance?" — that is what this module answers, and it
also reports the OpenCV fallback for video.
"""
import sys


def _cv2_available() -> bool:
    try:
        import cv2  # noqa: F401

        return True
    except Exception:
        return False


def vlc_usable() -> bool:
    from megaoke.media import vlc_runtime

    return vlc_runtime.is_usable()


def video_backend() -> str:
    """'vlc', 'opencv' or 'none' — which decoder video playback will use."""
    if vlc_usable():
        return "vlc"
    if _cv2_available():
        return "opencv"
    return "none"


def video_available() -> bool:
    return video_backend() != "none"


def video_has_audio() -> bool:
    """Audible videos use VLC or native Qt; muted backgrounds use OpenCV."""
    return vlc_usable() or qt_audio_available()


def audio_available() -> bool:
    """Audio is available through VLC or the native Qt media service."""
    return vlc_usable() or qt_audio_available()


def qt_audio_available():
    try:
        from PyQt5.QtMultimedia import QMediaPlayer, QMultimedia
        return QMediaPlayer.hasSupport("audio/mpeg") != QMultimedia.NotSupported
    except Exception:
        return False


VIDEO_BG_TYPES = ("Background Video (Mixed)", "Background Video (By Folders)")


def should_auto_enable_video(bg_type, folders, already_switched, video_ok) -> bool:
    """Switch the inert 'Solid Color' default to video when folders are configured.

    Operators configure BGV folders, never touch "Background Type" (which
    defaults to Solid Color), and then report "the MV won't load" - nothing is
    ever started. This is done ONCE per installation, recorded in settings, so a
    deliberate choice of Solid Color afterwards is respected.
    """
    return bool(video_ok and folders and bg_type == "Solid Color"
                and not already_switched)


def bgv_hint(bg_type: str, folders) -> str:
    """Explain why no MV shows even though video folders are configured.

    A site configures BGV folders, restores defaults (Background Type =
    'Solid Color'), and then reports "the MV won't load" - the app never even
    starts a decoder. This turns that into a one-line, actionable message.
    """
    if not folders:
        return ""
    if bg_type in VIDEO_BG_TYPES or bg_type == "Camera":
        return ""
    return (f"Background Type is '{bg_type}' - set it to 'Background Video (Mixed)' "
            f"or 'Background Video (By Folders)' in Settings (F9) to show the MVs.")


def describe() -> str:
    """One line for the status bar / diagnostics."""
    backend = video_backend()
    parts = []
    if backend == "vlc":
        parts.append("video: VLC")
    elif backend == "opencv":
        parts.append("video: OpenCV (silent)")
    else:
        parts.append("video: unavailable")
    parts.append("MP3: VLC" if vlc_usable() else ("MP3: Qt" if audio_available() else "MP3: unavailable"))
    return " | ".join(parts)
