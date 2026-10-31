"""Keeping saved background-video folders usable after the content is moved.

Sites move ``Music Video 2`` / ``Nature 1`` / ``Classic`` into a karaoke data
folder (or onto another drive) and the saved absolute paths go stale. The app
then has a BGV list that points nowhere, which reads as "the MV won't load".

Repair is conservative and predictable: a missing folder is re-pointed only to a
directory with the *same name* under one of the search roots. Anything else is
reported as unresolved rather than guessed.
"""
import os


def split_existing(folders):
    """Split into (folders that exist now, folders that are gone)."""
    existing, missing = [], []
    for folder in folders or []:
        if folder and os.path.isdir(folder):
            existing.append(folder)
        else:
            missing.append(folder)
    return existing, missing


def find_replacement(folder, roots):
    """Find a directory with the same basename under any of ``roots``."""
    if not folder:
        return ""
    name = os.path.basename(os.path.normpath(str(folder))).lower()
    if not name:
        return ""
    for root in roots or []:
        if not root or not os.path.isdir(root):
            continue
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        for entry in entries:
            candidate = os.path.join(root, entry)
            if os.path.isdir(candidate) and entry.lower() == name:
                return candidate
    return ""


def repair(folders, roots):
    """Return ``(kept_folders, changed, unresolved)``.

    ``changed`` maps old path -> replacement; ``unresolved`` lists missing
    folders that could not be matched (they are dropped from the result).
    Existing entries keep their order; duplicates are removed.
    """
    existing, missing = split_existing(folders)
    result, seen = [], set()

    def add(path):
        key = os.path.normcase(os.path.normpath(path))
        if key in seen:
            return False
        seen.add(key)
        result.append(path)
        return True

    for folder in existing:
        add(folder)

    changed, unresolved = {}, []
    for folder in missing:
        replacement = find_replacement(folder, roots)
        if replacement:
            if add(replacement):
                changed[folder] = replacement
        else:
            unresolved.append(folder)

    return result, changed, unresolved
