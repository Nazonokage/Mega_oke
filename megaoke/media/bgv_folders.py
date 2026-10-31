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
    # Saved Windows paths can be carried into a Linux/WSL profile.
    name = str(folder).replace('\\', '/').rstrip('/').rsplit('/', 1)[-1].lower()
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

    ``changed`` maps old path -> replacement. Missing folders that cannot be
    matched are kept as-is and listed in ``unresolved`` - never deleted - so a
    later start (once the song folder is configured) can still repair them.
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
            # If the same directory is already in the list this entry is a
            # duplicate (e.g. E:\Classic and F:\Classic both point here) and is
            # dropped rather than kept as a second, broken path.
            if add(replacement):
                changed[folder] = replacement
        else:
            # NEVER drop what we could not match: the search roots may be
            # wrong right now (e.g. the song folder itself is not configured
            # yet), and deleting the operator's folder list loses the setting.
            unresolved.append(folder)
            add(folder)

    return result, changed, unresolved
