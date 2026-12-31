"""Background search and song-loading QThread workers for MegaOke."""

import io
import os
import re
import time
import unicodedata

from PyQt5.QtCore import QMutex, QThread, QWaitCondition, pyqtSignal

from megaoke.core.config import HAVE_MIDO, SECTOR_SIZE
from megaoke.db.parsers import decode_midi_chunk, parse_midi_file

if HAVE_MIDO:
    import mido
else:
    mido = None

_SEARCH_SPLIT_RE = re.compile(r"[\W_]+", re.UNICODE)
_SEARCH_COMPACT_RE = re.compile(r"[^\w\s]+|_", re.UNICODE)

def _fold_search_text(text):
    """Uppercase and strip combining diacritics (preserving CJK/Hangul)."""
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", text.upper())
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped)

def _norm_search_text(text):
    """Uppercase, fold accents, replace punctuation with single spaces, strip.
    "Don't Stop (Live)" -> "DON T STOP LIVE"."""
    return _SEARCH_SPLIT_RE.sub(" ", _fold_search_text(text)).strip()

def _compact_search_text(text):
    """Uppercase, fold accents, drop intra-word symbols without adding spaces.
    "Don't Stop (Live)" -> "DONT STOP LIVE", "Ne-Yo" -> "NEYO"."""
    return " ".join(_SEARCH_COMPACT_RE.sub("", _fold_search_text(text)).split())

def _spaceless_word_match(padded_text, q_ns):
    """True if q_ns matches padded_text (space-padded) starting at any word boundary
    with spaces ignored (e.g. "childomine" in " SWEET CHILD O MINE ")."""
    pos = padded_text.find(" ")
    while pos != -1:
        start = pos + 1
        if start < len(padded_text) and padded_text[start:].replace(" ", "").startswith(q_ns):
            return True
        pos = padded_text.find(" ", start)
    return False

# Search worker thread for song search screen
class SearchWorker(QThread):
    results_ready = pyqtSignal(list, int) # results, total_count

    def __init__(self, search_index):
        super().__init__()
        # search_index is a precomputed list of tuples:
        # (s_code_str, title_upper, artist_upper, lang_id, code, name, artist, song_type,
        #  title_words, artist_words, title_initials, artist_initials,
        #  title_compact, artist_compact, title_c_initials, artist_c_initials,
        #  title_spaceless, artist_spaceless)
        # Built once by initialize_search_engine() so .upper() is never called
        # inside the per-keystroke hot loop.
        #
        # PERF: We keep TWO pre-sorted copies (by title, by artist) so the hot
        # loop never has to sort. On weak/old CPUs (Pentium/Celeron era),
        # sorting the full 25k+ index on every keystroke -- including the very
        # first F1 press, which searches an empty query that matches everything
        # -- was the single biggest cost. Filtering an already-sorted list
        # preserves order for free, turning an O(n log n) per-keystroke cost
        # into O(n).
        self._index_by_title = sorted(search_index, key=lambda x: (x[1], x[2]))
        self._index_by_artist = sorted(search_index, key=lambda x: (x[2], x[1]))

        self.query = ""
        self.search_type = "TITLE"
        self.lang_filter_ids = None
        self.mutex = QMutex()
        self.condition = QWaitCondition()
        self.abort = False
        self.pending_request = False
        # Lower priority so the search thread never steals cycles from
        # audio/UI rendering on single/dual-core low-end machines.
        self.setPriority(QThread.LowPriority)

    def update_database(self, new_index):
        """Replace the precomputed index (called when database reloads)."""
        by_title = sorted(new_index, key=lambda x: (x[1], x[2]))
        by_artist = sorted(new_index, key=lambda x: (x[2], x[1]))
        self.mutex.lock()
        self._index_by_title = by_title
        self._index_by_artist = by_artist
        self.mutex.unlock()

    def request_search(self, query, search_type, lang_filter_ids):
        self.mutex.lock()
        self.query = query
        self.search_type = search_type
        self.lang_filter_ids = lang_filter_ids
        self.pending_request = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def run(self):
        while not self.abort:
            self.mutex.lock()
            if not self.pending_request:
                self.condition.wait(self.mutex)

            if self.abort:
                self.mutex.unlock()
                break

            # Snapshot params — release lock before the hot loop
            query    = self.query.upper().strip()
            sType    = self.search_type
            allowed_ids = set(self.lang_filter_ids) if self.lang_filter_ids else None
            self.pending_request = False
            # PERF: pick the index that's ALREADY sorted in the order this
            # search needs, so we only ever filter -- never sort -- on the
            # hot path. This is what makes opening search on a 25k+ song
            # database (empty query = every row matches) fast even on
            # weak/old CPUs: it's a single linear pass with zero sort cost.
            current_index = self._index_by_artist if sType == "ARTIST" else self._index_by_title
            self.mutex.unlock()

            # --- Hot loop: ALL .upper() costs already paid at index-build time,
            # and the index is already in final display order, so no sort here.
            # Each tuple: (s_code, title_up, artist_up, lang_id, code, name, artist, song_type)
            results = []
            append  = results.append  # local binding is measurably faster in CPython

            # PERF: Cap how many matches we actually collect. The UI only ever
            # displays a handful of rows at a time (rows_visible), so once we
            # have far more matches than anyone will scroll through there's no
            # point continuing to build (and later copy/marshal across the
            # thread boundary) a giant Python list. This is what was causing
            # the freeze on "open search" (empty query = every song matches)
            # and on short/common queries once the database grew past roughly
            # 15k songs: without a cap, EVERY keystroke built a full
            # 15k-35k+ element list from scratch, even though only 5-10 rows
            # were ever drawn on screen.
            MAX_COLLECTED = 2000
            truncated = False
            superseded = False

            # ── Ranked matching ──────────────────────────────────────────
            # Each song is checked against BOTH title and artist and dropped
            # into a rank bucket (lower = better). Inside a bucket the order
            # of the pre-sorted index is kept, so no sorting on the hot path.
            #   tier 0: text STARTS with the query        ("LOV" -> "Love Me")
            #   tier 1: a WORD starts with the query      ("ME"  -> "Love Me")
            #   tier 2: word INITIALS start with query    ("LM"  -> "Love Me")
            #   (no 'anywhere inside a word' tier: "IVE" must NOT match "RIVERA")
            # rank = tier*2, +1 if the match came from the non-selected field
            # (TITLE mode ranks title hits first, ARTIST mode the reverse).
            # Numeric query that prefixes the song code ranks first (code jump).
            q_norm = _norm_search_text(query)          # "LOVE  ME!" -> "LOVE ME"
            q_comp = _compact_search_text(query)       # "DON'T" -> "DONT"
            q_sp   = " " + q_norm                      # word-boundary probe
            q_csp  = " " + q_comp                      # symbol-stripped word-boundary probe
            q_ini  = q_norm.replace(" ", "")           # initials probe
            q_cini = q_comp.replace(" ", "")           # compact initials / spaceless probe
            is_num = bool(query) and query.isdigit()
            title_first = (sType != "ARTIST")
            t_pen = 0 if title_first else 1
            a_pen = 1 if title_first else 0
            buckets = [[] for _ in range(9)]           # 0..7 text ranks, 8 = code contains
            b0 = buckets[0]
            has_query = bool(q_norm or q_comp)

            for i, row in enumerate(current_index):
                if (i & 511) == 0 and (self.abort or self.pending_request):
                    superseded = True
                    break

                lang_id = row[3]
                if allowed_ids is not None and lang_id not in allowed_ids:
                    continue

                entry = (row[4], row[5], row[6], row[7])

                if not has_query and not is_num:
                    b0.append(entry)                   # empty query: everything, in order
                    if len(b0) >= MAX_COLLECTED:
                        truncated = True
                        break
                    continue

                rank = 99
                if is_num:
                    s_code = row[0]
                    if s_code.startswith(query):
                        rank = 0
                    elif query in s_code:
                        rank = 8

                if has_query and rank > 1:
                    t_w, a_w, t_i, a_i = row[8], row[9], row[10], row[11]
                    t_c, a_c, t_ci, a_ci = row[12], row[13], row[14], row[15]
                    t_ns, a_ns = row[16], row[17]
                    # --- title ---
                    if (q_norm and t_w.startswith(q_sp)) or (q_comp and t_c.startswith(q_csp)) or (q_cini and t_ns.startswith(q_cini)):
                        r = 0 + t_pen
                    elif (q_norm and q_sp in t_w) or (q_comp and q_csp in t_c) or (q_cini and q_cini in t_ns and _spaceless_word_match(t_c, q_cini)):
                        r = 2 + t_pen
                    elif (q_ini and t_i.startswith(q_ini)) or (q_cini and t_ci.startswith(q_cini)):
                        r = 4 + t_pen
                    else:
                        r = 99
                    if r < rank: rank = r
                    # --- artist ---
                    if (q_norm and a_w.startswith(q_sp)) or (q_comp and a_c.startswith(q_csp)) or (q_cini and a_ns.startswith(q_cini)):
                        r = 0 + a_pen
                    elif (q_norm and q_sp in a_w) or (q_comp and q_csp in a_c) or (q_cini and q_cini in a_ns and _spaceless_word_match(a_c, q_cini)):
                        r = 2 + a_pen
                    elif (q_ini and a_i.startswith(q_ini)) or (q_cini and a_ci.startswith(q_cini)):
                        r = 4 + a_pen
                    else:
                        r = 99
                    if r < rank: rank = r

                if rank < 99:
                    buckets[rank].append(entry)
                    # Best bucket is full -> nothing later can outrank it.
                    if len(b0) >= MAX_COLLECTED:
                        truncated = True
                        break

            if not superseded:
                results = []
                for bk in buckets:
                    results.extend(bk)
                if len(results) > MAX_COLLECTED:
                    results = results[:MAX_COLLECTED]
                    truncated = True

            if not superseded:
                # -1 total means "MAX_COLLECTED+", handled by the UI as a
                # capped/approximate count instead of an exact one.
                total = -1 if truncated else len(results)
                self.results_ready.emit(results, total)
                continue

            # We broke out early because a newer request is pending (or we're
            # aborting); skip emitting stale/partial results and loop back to
            # pick up the newest request right away.

    def stop(self):
        self.abort = True
        self.mutex.lock()
        self.condition.wakeOne()
        self.mutex.unlock()
        self.wait()

# 
# WORKER: Async Song Loader
# 

class SongLoaderWorker(QThread):
    """
    Decompresses and parses a song's MIDI/MP3 data off the UI thread.
    Emits load_done(result_dict) on success or load_error(msg) on failure.
    """
    load_done = pyqtSignal(dict)
    load_error = pyqtSignal(str)

    def __init__(self, task: dict):
        super().__init__()
        self.task = task

    def run(self):
        task = self.task
        song = task['song']
        s_type = task['type']

        try:
            result = {'type': s_type, 'song': song, 'code_str': task['code_str']}

            if s_type == 'midi':
                start_byte = song['midi_pos'] * SECTOR_SIZE
                length_byte = song['midi_size'] * SECTOR_SIZE

                with task['megmid_lock']:
                    task['megmid_handle'].seek(start_byte)
                    compressed = task['megmid_handle'].read(length_byte)

                midi_bytes = decode_midi_chunk(compressed)
                result['midi_bytes'] = midi_bytes

                # Duration
                duration_ms = 0
                if HAVE_MIDO:
                    try:
                        temp_mid = mido.MidiFile(file=io.BytesIO(midi_bytes), clip=True)
                        duration_ms = temp_mid.length * 1000
                    except Exception:
                        pass
                result['duration_ms'] = duration_ms

                # Parse lyrics
                lang_name = song.get('langName', 'OTHER')
                result['parsed'] = parse_midi_file(midi_bytes, lang_name)
                result['lang_name'] = lang_name

            elif s_type == 'mp3':
                vol_index = song['mp3_vol_index']
                mp3_filepath = task['megvol_files'][vol_index]

                mp3_pos_bytes = song['mp3_pos'] * SECTOR_SIZE
                mp3_size_bytes = song['mp3_size'] * SECTOR_SIZE

                with open(mp3_filepath, 'rb') as f:
                    f.seek(mp3_pos_bytes)
                    mp3_data = f.read(mp3_size_bytes)
                result['mp3_data'] = mp3_data

                # Guide MIDI (for chorus / lyric sync)
                guide_bytes = None
                guide_parsed = None
                if song.get('midi_size', 0) > 0 and task.get('megmid_handle'):
                    guide_start = song['midi_pos'] * SECTOR_SIZE
                    guide_length = song['midi_size'] * SECTOR_SIZE
                    with task['megmid_lock']:
                        task['megmid_handle'].seek(guide_start)
                        compressed_guide = task['megmid_handle'].read(guide_length)
                    decompressed = decode_midi_chunk(compressed_guide)
                    if decompressed[:4] == b'MThd':
                        guide_bytes = decompressed
                        lang_name = song.get('langName', 'OTHER')
                        guide_parsed = parse_midi_file(guide_bytes, lang_name)
                        result['lang_name'] = lang_name

                result['guide_bytes'] = guide_bytes
                result['guide_parsed'] = guide_parsed

            self.load_done.emit(result)

        except Exception as e:
            import traceback
            traceback.print_exc()
            self.load_error.emit(str(e))


ENTER_OPEN_SEARCH = 'search'
ENTER_PLAY_CODE = 'play'
ENTER_RESERVE_CODE = 'reserve'
ENTER_RESUME = 'resume'

