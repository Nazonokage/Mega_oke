"""Which video files can actually be decoded, and by which backend?

Usage:
    python tools\\video_probe.py                 (folders from your settings)
    python tools\\video_probe.py "E:\\some\\dir"  (a specific folder)

For every video file it opens the decoder, reads one frame and reports the
resolution / fps / codec. Files that fail are listed at the end - those are the
"some MVs don't show" ones.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

VIDEO_EXTS = {".mp4", ".avi", ".mkv", ".mpg", ".mpeg", ".wmv", ".mov", ".flv",
              ".webm", ".dat", ".vob", ".divx", ".plf", ".mpeg2"}


def folders_from_settings():
    from megaoke.core import settings_store

    data, _path = settings_store.read_settings()
    data = data or {}
    return data.get("background_video_folders") or []


def probe(folders):
    import cv2

    from megaoke.core.console import safe_print as print  # noqa: A001 - console-safe

    files = []
    for folder in folders:
        if not os.path.isdir(folder):
            print(f"MISSING folder: {folder}")
            continue
        for name in sorted(os.listdir(folder)):
            full = os.path.join(folder, name)
            if os.path.isfile(full) and os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                files.append(full)

    print(f"{len(files)} video files in {len(folders)} folder(s)\n")
    ok, bad = [], []
    for full in files:
        capture = cv2.VideoCapture(full)
        try:
            if not capture.isOpened():
                bad.append((full, "cannot open"))
                continue
            ok_frame, frame = capture.read()
            if not ok_frame or frame is None:
                bad.append((full, "no decodable frame"))
                continue
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = capture.get(cv2.CAP_PROP_FPS) or 0
            fourcc = int(capture.get(cv2.CAP_PROP_FOURCC))
            codec = "".join(chr((fourcc >> (8 * i)) & 0xFF) for i in range(4)).strip("\x00")
            ok.append((full, width, height, fps, codec))
        finally:
            capture.release()

    print(f"DECODABLE ({len(ok)}):")
    for full, width, height, fps, codec in ok[:20]:
        print(f"  {os.path.basename(full)[:58]:58} {width}x{height} {fps:5.1f}fps {codec}")
    if len(ok) > 20:
        print(f"  ... {len(ok) - 20} more")

    print(f"\nFAILED ({len(bad)}):")
    for full, reason in bad:
        print(f"  {os.path.basename(full)[:58]:58} {reason}")

    return 0 if not bad else 1


def main():
    parser = argparse.ArgumentParser(description="Check which videos MegaOke can decode.")
    parser.add_argument("folders", nargs="*", help="folders to scan (default: from settings)")
    args = parser.parse_args()
    folders = args.folders or folders_from_settings()
    if not folders:
        print("No folders given and none configured.")
        return 2
    return probe(folders)


if __name__ == "__main__":
    raise SystemExit(main())
