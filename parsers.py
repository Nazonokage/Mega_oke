from config import *
from utils import *
import zlib
import glob
import unicodedata
import re
import struct
import os
import hashlib
import romanizer

# --- REMOTE UPGRADE: TEMPO UTILS IMPORT ---
from tempo_utils import build_tempo_map

# ------------------------------------------

try:
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad as _pkcs7_pad, unpad as _pkcs7_unpad

    _CRYPTO_OK = True
except ImportError:
    _CRYPTO_OK = False

# --- Constants for Writing ---
ALIGNMENT_SIZE = 2048
MAX_VOL_SIZE = 1.5 * 1024 * 1024 * 1024  # 1.5 GB Limit
ENC_VNI = 'iso-8859-1'
ENC_FALLBACK = 'iso-8859-1'
UINT16_MAX = 0xFFFF
UINT12_MAX = 0x0FFF

# =====================================================================
# --- Encrypted Database (.mgd) Support ---
#
# Mirrors the scheme implemented in mgok_db_tool.py exactly (same key,
# same static IV, same container magic numbers) so that databases
# produced/encrypted by that tool can be opened here for playback.
#
# NOTE: megaoke.py only ever needs to *decrypt* -- encrypted databases are
# treated as read-only in the player (see is_encrypted / CryptoError guard
# on MegidxFile.save below), so add/edit/delete song flows must check
# `MegidxFile.is_encrypted` and refuse before touching the database.
# =====================================================================
AES_KEY_PASSPHRASE = "p@kyUv!nC3nt_m3g@0k3"
AES_KEY = hashlib.sha256(AES_KEY_PASSPHRASE.encode('utf-8')).digest()  # 32 bytes -> AES-256

STATIC_IV_RAW = "JtNpObAv6714@*#&"  # must match the IV baked into mgok_db_tool.py


def _resolve_static_iv(raw):
    if isinstance(raw, (bytes, bytearray)):
        b = bytes(raw)
    elif isinstance(raw, str) and len(raw) == 32:
        try:
            b = bytes.fromhex(raw)
        except ValueError:
            b = raw.encode('utf-8')
    else:
        b = raw.encode('utf-8') if isinstance(raw, str) else bytes(raw)
    if len(b) < 16:
        b = b.ljust(16, b'\x00')
    elif len(b) > 16:
        b = b[:16]
    return b


STATIC_IV = _resolve_static_iv(STATIC_IV_RAW)

MEGIDX_MAGIC = b'MKIX'
MEGIDX_VERSION = 1
MIDCHUNK_MAGIC = b'MKMD'
MIDCHUNK_VERSION = 1


class CryptoError(Exception):
    pass


class AESCrypto:
    """AES-256-CBC with a fixed key (derived from AES_KEY_PASSPHRASE) and a
    fixed static IV (STATIC_IV) -- required for compatibility with
    databases produced by mgok_db_tool.py."""

    @staticmethod
    def available():
        return _CRYPTO_OK

    @staticmethod
    def _require_crypto():
        if not _CRYPTO_OK:
            raise CryptoError(
                "The 'pycryptodome' package is required to open encrypted (.mgd) "
                "databases but is not installed. Install it with: pip install pycryptodome"
            )

    @classmethod
    def encrypt(cls, plaintext: bytes) -> bytes:
        cls._require_crypto()
        try:
            cipher = AES.new(AES_KEY, AES.MODE_CBC, STATIC_IV)
            padded = _pkcs7_pad(plaintext, AES.block_size)
            return cipher.encrypt(padded)
        except Exception as e:
            raise CryptoError(f"AES encryption failed: {e}") from e

    @classmethod
    def decrypt(cls, ciphertext: bytes) -> bytes:
        cls._require_crypto()
        if not ciphertext:
            raise CryptoError("Cannot decrypt empty data.")
        if len(ciphertext) % AES.block_size != 0:
            raise CryptoError(
                f"Ciphertext length ({len(ciphertext)}) is not a multiple of the AES "
                f"block size ({AES.block_size}); data is truncated or corrupt."
            )
        try:
            cipher = AES.new(AES_KEY, AES.MODE_CBC, STATIC_IV)
            padded = cipher.decrypt(ciphertext)
            return _pkcs7_unpad(padded, AES.block_size)
        except CryptoError:
            raise
        except ValueError as e:
            raise CryptoError(f"AES decryption failed (bad padding / wrong key or corrupt data): {e}") from e
        except Exception as e:
            raise CryptoError(f"AES decryption failed: {e}") from e


class MidiChunkCodec:
    """Per-song MIDI chunk pipeline used by encrypted databases: raw MIDI ->
    zlib compress -> AES-256-CBC encrypt -> sector-padded on-disk chunk.
    Mirrors mgok_db_tool.py exactly so chunks it writes can be read here."""
    _HEADER_FMT = '<4sBII'
    _HEADER_SIZE = struct.calcsize(_HEADER_FMT)

    @classmethod
    def encode(cls, raw_midi: bytes) -> bytes:
        if raw_midi is None:
            raise CryptoError("No MIDI data provided to encode.")
        try:
            cobj = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15, memLevel=9, strategy=4)
            compressed = cobj.compress(raw_midi) + cobj.flush()
        except Exception as e:
            raise CryptoError(f"zlib compression failed: {e}") from e

        header = struct.pack(cls._HEADER_FMT, MIDCHUNK_MAGIC, MIDCHUNK_VERSION, len(raw_midi), len(compressed))
        ciphertext = AESCrypto.encrypt(compressed)
        return header + ciphertext

    @classmethod
    def decode(cls, chunk_data: bytes) -> bytes:
        if not chunk_data or len(chunk_data) < cls._HEADER_SIZE:
            raise CryptoError(f"MIDI chunk too short ({len(chunk_data) if chunk_data else 0} bytes) to contain a valid header.")

        header = chunk_data[:cls._HEADER_SIZE]
        try:
            magic, version, raw_len, comp_len = struct.unpack(cls._HEADER_FMT, header)
        except struct.error as e:
            raise CryptoError(f"Malformed MIDI chunk header: {e}") from e

        if magic != MIDCHUNK_MAGIC:
            raise CryptoError(
                f"MIDI chunk magic mismatch (got {magic!r}, expected {MIDCHUNK_MAGIC!r}). "
                "This container may be unencrypted, from an older format, or corrupt."
            )
        if version != MIDCHUNK_VERSION:
            raise CryptoError(f"Unsupported MIDI chunk version {version} (expected {MIDCHUNK_VERSION}).")
        if raw_len < 0 or comp_len < 0 or comp_len > len(chunk_data):
            raise CryptoError(f"MIDI chunk header sanity check failed (raw_len={raw_len}, comp_len={comp_len}).")

        # Trim the ciphertext to the exact AES-padded size of comp_len.
        # chunk_data may include trailing sector-alignment padding (zero bytes
        # added to round up to a 2048-byte boundary), making the raw slice
        # non-divisible by the AES block size (16 bytes) and causing CBC
        # decryption to fail with "Data must be padded to 16 byte boundary".
        #
        # IMPORTANT: PKCS7 padding always adds between 1 and 16 bytes -- if
        # comp_len is already a multiple of 16, the encoder still appended a
        # full extra 16-byte padding block. A plain ceil-to-16 computation
        # misses that case (off by one block), so we must explicitly add the
        # extra block when comp_len % 16 == 0, exactly like the encoder side.
        block = 16
        aes_padded_size = ((comp_len // block) + 1) * block
        ciphertext = chunk_data[cls._HEADER_SIZE : cls._HEADER_SIZE + aes_padded_size]
        compressed = AESCrypto.decrypt(ciphertext)[:comp_len]
        try:
            return zlib.decompress(compressed, -15)[:raw_len]
        except Exception as e:
            raise CryptoError(f"zlib decompression of MIDI chunk failed: {e}") from e


def is_mgd_path(path):
    """True if `path` points at an encrypted MegaOke database (*.songfile.mgd)."""
    return bool(path) and os.path.splitext(path)[1].lower() == '.mgd'


def decrypt_mgd_payload(raw_blob: bytes) -> bytes:
    """Decrypt a raw .mgd file's bytes and return the inner MEGIDX binary
    payload -- the same layout a plain .megidx/.idx file has -- ready to be
    handed to parse_megidx() or MegidxFile's block parser."""
    if not raw_blob:
        raise CryptoError("Encrypted database file is empty.")
    plaintext = AESCrypto.decrypt(raw_blob)
    if len(plaintext) < 5 or plaintext[:4] != MEGIDX_MAGIC:
        raise CryptoError(
            f"Decrypted database does not start with the expected magic marker "
            f"({MEGIDX_MAGIC!r}). File is corrupt or not a MegaOke .mgd database."
        )
    version = plaintext[4]
    if version != MEGIDX_VERSION:
        raise CryptoError(f"Unsupported database version {version} (expected {MEGIDX_VERSION}).")
    return plaintext[5:]


def decode_midi_chunk(raw_data: bytes) -> bytes:
    """Decode a MIDI chunk read from a megmid container. Transparently
    supports both encrypted chunks (MidiChunkCodec, used by .mgd song
    packs) and legacy plain-zlib chunks, falling back automatically."""
    try:
        return MidiChunkCodec.decode(raw_data)
    except CryptoError:
        pass
    try:
        return zlib.decompress(raw_data, -15)
    except Exception:
        return zlib.decompress(raw_data)
        
# =====================================================================

def clamp_u16(value):
    return max(0, min(UINT16_MAX, int(value or 0)))


def clamp_u12(value):
    return max(0, min(UINT12_MAX, int(value or 0)))


def get_encoding_for_language(lang_name):
    """
    Determines the encoding based on the language name.
    """
    if not lang_name: return ENC_VNI

    lname = lang_name.lower().strip()

    # ALWAYS check for UTF-8 (U variants) first to avoid partial matches
    if any(tag in lname for tag in ['korean u', 'china u', 'japan u', 'vietnam u', 'taiwan u', 'user midi']):
        return 'utf-8'

    # General language matches
    if 'chinese' in lname or 'china' in lname or 'mandarin' in lname or 'cantonese' in lname:
        return 'gbk'
    elif 'korea' in lname:
        return 'euc-kr'
    elif 'japan' in lname:
        return 'shift_jis'
    elif 'taiwan' in lname or 'hongkong' in lname:
        return 'big5'
    elif 'russian' in lname:
        return 'cp1251'
    elif 'vietnam' in lname:
        if 'california' in lname or 'hotdog' in lname or '1258' in lname:
            return 'cp1258'
        return 'iso-8859-1'

    return 'cp1252'  # Default for English/OPM/Pop


def safe_decode(data, encoding):
    try:
        return data.decode(encoding).strip('\x00')
    except:
        try:
            return data.decode(ENC_FALLBACK).strip('\x00')
        except:
            return data.decode('utf-8', 'ignore').strip('\x00')


def safe_encode(text, encoding):
    if not text: return b""
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        # If specific encoding fails, try a fallback chain based on the target intent
        try:
            return text.encode('iso-8859-1')  # Fallback to system default
        except:
            try:
                return text.encode('utf-8')
            except:
                return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore')


def normalize_sort_key(text):
    if not text: return ""
    try:
        return text.upper()
    except:
        return ""


# --- Class Definitions for Modification/Saving ---

class MegidxHeader:
    def __init__(self):
        self.reset()

    def reset(self):
        self.pSingerType = 0;
        self.pLanguageType = 0;
        self.pSongType = 0;
        self.pSingerCode = 0
        self.pSongInfo = 0;
        self.pSongWord = 0;
        self.pSingerWord = 0
        self.SingerNum = 0;
        self.SongNum = 0;
        self.SongWordNum = 0;
        self.SingerWordNum = 0
        self.SongNameNumFlag = 0;
        self.SingerNameNumFlag = 0
        self.pSingerPos = 0;
        self.pSongPos = 0;
        self.pNumIndexPos = 0;
        self.pIndexStart = 0
        self.pAscii = [0] * 26
        self.is_legacy = False

    # Header layout (v2 extended):
    #   Offsets 0–27  : 7 x uint32  (pSingerType … pSingerWord)       — unchanged
    #   Offsets 28–35 : SingerNum, SongNum  as uint32 each             — WAS uint16
    #   Offsets 36–39 : SongWordNum, SingerWordNum  as uint16 each     — unchanged
    #   Offsets 40–43 : SongNameNumFlag, SingerNameNumFlag  as uint16  — unchanged
    #   Offsets 44–59 : 4 x uint32  (pSingerPos … pIndexStart)        — unchanged
    #   Offsets 60–111: 26 x uint16 (pAscii)                           — unchanged
    # Total fixed header = 112 bytes (was 108)
    HEADER_FMT = '<7I 2I 2H 2H 4I'  # 7+2 uint32s, 2+2 uint16s, 4 uint32s
    HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 60 bytes fixed part
    ASCII_OFFSET = HEADER_SIZE  # pAscii starts right after

    def parse(self, data):
        min_size = self.HEADER_SIZE + 52  # 60 + 52 (26 × uint16)
        if len(data) < min_size:
            # Legacy 108-byte header: SingerNum/SongNum were uint16 — read it anyway
            if len(data) >= 56:
                legacy_fmt = '<7I 4H 2H 4I'
                unpacked = struct.unpack(legacy_fmt, data[:56])
                (self.pSingerType, self.pLanguageType, self.pSongType, self.pSingerCode,
                 self.pSongInfo, self.pSongWord, self.pSingerWord,
                 self.SingerNum, self.SongNum, self.SongWordNum, self.SingerWordNum,
                 self.SongNameNumFlag, self.SingerNameNumFlag,
                 self.pSingerPos, self.pSongPos, self.pNumIndexPos, self.pIndexStart) = unpacked
                if len(data) >= 108:
                    self.pAscii = list(struct.unpack('<26H', data[56:108]))
            return
        unpacked = struct.unpack(self.HEADER_FMT, data[:self.HEADER_SIZE])
        (self.pSingerType, self.pLanguageType, self.pSongType, self.pSingerCode,
         self.pSongInfo, self.pSongWord, self.pSingerWord,
         self.SingerNum, self.SongNum,
         self.SongWordNum, self.SingerWordNum,
         self.SongNameNumFlag, self.SingerNameNumFlag,
         self.pSingerPos, self.pSongPos, self.pNumIndexPos, self.pIndexStart) = unpacked
        ascii_end = self.ASCII_OFFSET + 52
        if len(data) >= ascii_end:
            self.pAscii = list(struct.unpack('<26H', data[self.ASCII_OFFSET:ascii_end]))

    def pack(self):
        data = struct.pack(self.HEADER_FMT,
                           self.pSingerType, self.pLanguageType, self.pSongType, self.pSingerCode,
                           self.pSongInfo, self.pSongWord, self.pSingerWord,
                           self.SingerNum, self.SongNum,
                           clamp_u16(self.SongWordNum), clamp_u16(self.SingerWordNum),
                           clamp_u16(self.SongNameNumFlag), clamp_u16(self.SingerNameNumFlag),
                           self.pSingerPos, self.pSongPos, self.pNumIndexPos, self.pIndexStart)
        data += struct.pack('<26H', *[clamp_u16(x) for x in self.pAscii])
        return data


class BaseBlock:
    def __init__(self, block_id):
        self.id = block_id;
        self.raw_name = b""

    @property
    def name(self): return safe_decode(self.raw_name, ENC_VNI)

    @name.setter
    def name(self, val): self.raw_name = safe_encode(val, ENC_VNI)


class SongWord(BaseBlock):
    def __init__(self): super().__init__(0x02); self.number = 0; self.char = 0; self.count = 0

    def parse(self, f, size):
        self.number = ord(f.read(1));
        self.char = ord(f.read(1))
        self.count = struct.unpack('<H', f.read(2))[0];
        self.raw_name = f.read(size - 6)

    def pack(self):
        head = struct.pack('<BBH', self.number, self.char, clamp_u16(self.count))
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class SingerWord(BaseBlock):
    def __init__(self): super().__init__(0x03); self.count = 0; self.number = 0

    def parse(self, f, size):
        self.count, self.number = struct.unpack('<HH', f.read(4));
        self.raw_name = f.read(size - 6)

    def pack(self):
        head = struct.pack('<HH', clamp_u16(self.count), clamp_u16(self.number))
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class SingerType(BaseBlock):
    def __init__(self): super().__init__(0x06); self.count = 0

    def parse(self, f, size):
        self.count = struct.unpack('<H', f.read(2))[0];
        self.raw_name = f.read(size - 4)

    def pack(self):
        head = struct.pack('<H', clamp_u16(self.count))
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class SongLanguage(BaseBlock):
    def __init__(self): super().__init__(0x07); self.count = 0

    @property
    def name(self): return safe_decode(self.raw_name, ENC_VNI)

    @name.setter
    def name(self, val): self.raw_name = safe_encode(val, ENC_VNI)

    def parse(self, f, size):
        self.count = struct.unpack('<H', f.read(2))[0];
        self.raw_name = f.read(size - 4)

    def pack(self):
        head = struct.pack('<H', clamp_u16(self.count))
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class SongStyle(BaseBlock):
    def __init__(self): super().__init__(0x04); self.code = 0; self.count = 0

    @property
    def name(self): return safe_decode(self.raw_name, ENC_VNI)

    @name.setter
    def name(self, val): self.raw_name = safe_encode(val, ENC_VNI)

    def parse(self, f, size):
        self.code = ord(f.read(1));
        self.count = struct.unpack('<H', f.read(2))[0];
        self.raw_name = f.read(size - 5)

    def pack(self):
        head = struct.pack('<BH', self.code, clamp_u16(self.count))
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class SingerName(BaseBlock):
    def __init__(self):
        super().__init__(0x05)
        self.number = 0
        self.count = 0
        self.style = 0
        # Default fallback
        self.preferred_encoding = ENC_VNI

    @property
    def name(self):
        return safe_decode(self.raw_name, self.preferred_encoding)

    @name.setter
    def name(self, val):
        # Encodes the artist name using the preferred encoding (e.g. GBK for Chinese)
        self.raw_name = safe_encode(val, self.preferred_encoding)

    def parse(self, f, size):
        packed = struct.unpack('<H', f.read(2))[0]
        self.number = packed >> 12
        self.count = packed & 0xFFF
        self.style = ord(f.read(1))
        self.raw_name = f.read(size - 5)

    def pack(self):
        packed = ((self.number & 0xF) << 12) | clamp_u12(self.count)
        head = struct.pack('<HB', packed, self.style)
        return struct.pack('BB', self.id, len(head) + len(self.raw_name) + 2) + head + self.raw_name


class Song(BaseBlock):
    def __init__(self):
        super().__init__(0x01)
        self.style = 0;
        self.lang_id = 0;
        self.lang_type = 1
        self.singer_packed = 0;
        self.midi_size = 0;
        self.midi_pos = 0
        self.mp3_pos = 0;
        self.mp3_vol = 0;
        self.mp3_size = 0
        self.is_mp3 = False;
        self.code = 0;
        self.singer_idx = 0
        self.current_encoding = ENC_VNI

    def set_encoding_from_lang(self, lang_name):
        self.current_encoding = get_encoding_for_language(lang_name)

    @property
    def name(self):
        return safe_decode(self.raw_name, self.current_encoding)

    @name.setter
    def name(self, val):
        self.raw_name = safe_encode(val, self.current_encoding)

    # --- midi_size / mp3_size extended format ---
    # The on-disk uint16 field holds values 0x0000–0xFFFD as-is.
    # 0xFFFF is already reserved for the MTV marker.
    # 0xFFFE is our new sentinel meaning "real size stored in 4-byte extension
    #         appended after the name bytes".
    # This keeps full backward compatibility with old files.
    _SIZE_SENTINEL = 0xFFFE
    _SINGER_IDX_SENTINEL = 0x3FFF

    def parse(self, f, size):
        self.style = ord(f.read(1));
        lang_byte = ord(f.read(1))
        self.lang_type = 2 if (lang_byte & 0x80) else 1;
        self.lang_id = lang_byte & 0x7F
        self.singer_packed = struct.unpack('<H', f.read(2))[0]
        self.singer_idx = self.singer_packed & 0x3FFF
        singer_needs_ext = (self.singer_packed == 0xFFFF)
        raw_midi_size = struct.unpack('<H', f.read(2))[0]
        self.midi_pos = struct.unpack('<I', f.read(4))[0]
        bytes_read_fixed = 10;
        self.is_mp3 = False
        raw_mp3_size = 0
        if self.lang_type == 2:
            raw_mp3_pos = struct.unpack('<I', f.read(4))[0]
            self.mp3_vol = (raw_mp3_pos >> 24) & 0xF;
            self.mp3_pos = raw_mp3_pos & 0xFFFFFF
            raw_mp3_size = struct.unpack('<H', f.read(2))[0];
            self.is_mp3 = True;
            bytes_read_fixed += 6
        name_len = size - 2 - bytes_read_fixed
        if name_len < 0: name_len = 0
        # Read the extended size extension bytes before the name if sentinels are present
        ext_bytes = 0
        if raw_midi_size == self._SIZE_SENTINEL: ext_bytes += 4
        if raw_mp3_size == self._SIZE_SENTINEL:  ext_bytes += 4
        if singer_needs_ext: ext_bytes += 4
        # Adjust name_len to exclude any extension bytes
        name_len = max(0, name_len - ext_bytes)
        self.raw_name = f.read(name_len)
        # Now read the actual extended sizes (stored after the name in the block)
        if singer_needs_ext:
            self.singer_idx = struct.unpack('<I', f.read(4))[0]
        if raw_midi_size == self._SIZE_SENTINEL:
            self.midi_size = struct.unpack('<I', f.read(4))[0]
        else:
            self.midi_size = raw_midi_size
        if raw_mp3_size == self._SIZE_SENTINEL:
            self.mp3_size = struct.unpack('<I', f.read(4))[0]
        else:
            self.mp3_size = raw_mp3_size

    def pack(self):
        lang_byte = self.lang_id & 0x7F
        if self.lang_type == 2: lang_byte |= 0x80
        singer_needs_ext = self.singer_idx >= self._SINGER_IDX_SENTINEL
        packed_singer_idx = self._SINGER_IDX_SENTINEL if singer_needs_ext else self.singer_idx
        self.singer_packed = 0xFFFF if singer_needs_ext else (
                    (self.singer_packed & 0xC000) | (packed_singer_idx & 0x3FFF))

        # Determine whether we need the extended size fields
        midi_needs_ext = self.midi_size > 0xFFFD  # 0xFFFE and 0xFFFF are sentinels
        mp3_needs_ext = self.mp3_size > 0xFFFD

        midi_field = self._SIZE_SENTINEL if midi_needs_ext else self.midi_size
        head = struct.pack('<BBHHI', self.style, lang_byte, self.singer_packed, midi_field, self.midi_pos)

        if self.lang_type == 2:
            mp3_field = self._SIZE_SENTINEL if mp3_needs_ext else self.mp3_size
            packed_mp3_pos = ((self.mp3_vol & 0xF) << 24) | (self.mp3_pos & 0xFFFFFF)
            head += struct.pack('<IH', packed_mp3_pos, mp3_field)

        # Build the payload: name bytes first, then any size extension(s) at the tail
        payload = self.raw_name
        if singer_needs_ext: payload += struct.pack('<I', self.singer_idx)
        if midi_needs_ext: payload += struct.pack('<I', self.midi_size)
        if mp3_needs_ext:  payload += struct.pack('<I', self.mp3_size)

        return struct.pack('BB', self.id, len(head) + len(payload) + 2) + head + payload


class MegDataImporter:
    def __init__(self, megmid_files, megvol_files, base_dir):
        self.megmid_files = sorted(megmid_files) if megmid_files else []
        self.megvol_files = sorted(megvol_files) if megvol_files else []
        self.base_dir = base_dir

    def _get_write_target(self, file_list, prefix_name):
        was_created = False

        # 1. If list is empty, determine the target path
        if not file_list:
            target_path = os.path.join(self.base_dir, prefix_name)

            # CRITICAL FIX: Check if file exists on disk to avoid wiping it
            if os.path.exists(target_path):
                # File exists, append to it
                file_list.append(target_path)
            else:
                # File doesn't exist, create new
                with open(target_path, 'wb') as f:
                    pass
                file_list.append(target_path)
                was_created = True

            return target_path, 0, 0, was_created, 0

        # 2. Existing logic for volume splitting
        target_file = file_list[-1]
        file_index = len(file_list) - 1
        current_size = os.path.getsize(target_file)

        if current_size >= MAX_VOL_SIZE:
            if file_index < 15:
                file_index += 1
                new_filename = f"{prefix_name}{file_index:02d}"
                # Handle suffixes correctly if prefix has extension
                if '.' in prefix_name:
                    base, ext = os.path.splitext(prefix_name)
                    new_filename = f"{base}{file_index:02d}{ext}"

                target_file = os.path.join(self.base_dir, new_filename)
                with open(target_file, 'wb') as f:
                    pass
                file_list.append(target_file)
                was_created = True
                current_size = 0
            else:
                print(f"Warning: Max volume limit (15) reached for {prefix_name}. Continuing to fill last volume.")

        padding_needed = 0
        if current_size % ALIGNMENT_SIZE != 0:
            padding_needed = ALIGNMENT_SIZE - (current_size % ALIGNMENT_SIZE)

        global_offset_bytes = sum(os.path.getsize(f) for f in file_list[:-1])
        return target_file, global_offset_bytes, padding_needed, was_created, file_index

    def _pad_data(self, data):
        rem = len(data) % ALIGNMENT_SIZE
        return data if rem == 0 else data + (b'\x00' * (ALIGNMENT_SIZE - rem))

    def import_midi(self, source_midi_path):
        prefix = "songdata.dat"
        if self.megmid_files:
            existing_name = os.path.basename(self.megmid_files[0])
            lower_name = existing_name.lower()
            if "megmid" in lower_name:
                prefix = "megmid"
            elif "songdata" in lower_name:
                prefix = "songdata.dat"
            else:
                prefix = re.sub(r'\d+$', '', existing_name)

        target_file, global_file_base, start_padding, created, vol_idx = self._get_write_target(self.megmid_files,
                                                                                                prefix)

        with open(source_midi_path, 'rb') as f:
            raw_data = f.read()
        cobj = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15, memLevel=9, strategy=4)
        final_data_block = self._pad_data(cobj.compress(raw_data) + cobj.flush())

        with open(target_file, 'ab') as f:
            if start_padding > 0: f.write(b'\x00' * start_padding)
            file_start_pos = f.tell()
            f.write(final_data_block)
            f.flush()
            os.fsync(f.fileno())

        total_pos = (global_file_base + file_start_pos) // ALIGNMENT_SIZE
        size_sect = len(final_data_block) // ALIGNMENT_SIZE
        return total_pos, max(1, size_sect), created

    def import_mp3(self, source_mp3_path):
        target_file, global_file_base, start_padding, created, vol_idx = self._get_write_target(self.megvol_files,
                                                                                                "megvol")
        with open(source_mp3_path, 'rb') as f: raw_data = f.read()
        final_data_block = self._pad_data(raw_data)

        with open(target_file, 'ab') as f:
            if start_padding > 0: f.write(b'\x00' * start_padding)
            file_start_pos = f.tell()
            f.write(final_data_block)
            f.flush()
            os.fsync(f.fileno())

        local_pos = (file_start_pos + start_padding) // ALIGNMENT_SIZE
        size_sect = max(1, len(final_data_block) // ALIGNMENT_SIZE)
        return local_pos, size_sect, created, vol_idx


class MegidxFile:
    def __init__(self):
        self.header = MegidxHeader()
        self.songs = [];
        self.singers = [];
        self.song_words = [];
        self.singer_words = []
        self.singer_types = [];
        self.languages = [];
        self.styles = [];
        self.index_table = [];
        self.style_map = {}
        # True when this instance was loaded from an encrypted (.mgd) database.
        # Encrypted databases are read-only for now -- callers (megaoke.py)
        # must check this flag and refuse to add/edit/delete songs when set,
        # and save() below will also refuse as a defense-in-depth guard.
        self.is_encrypted = False

    def initialize_defaults(self):
        # Default languages list including specific Vietnamese variations
        default_langs = ["OPM", "POP", "Spanish", "Regional", "MP3", "MTV", "China U", "China G", "Taiwan U",
                         "Taiwan B", "Japan S", "Japan U", "Vietnam U", "Vietnam V", "Vietnam C", "Korean E",
                         "Korean U", "Indonesia", "India", "Russian"]
        for n in default_langs:
            l = SongLanguage();
            l.name = n;
            self.languages.append(l)

        for i, n in enumerate(
                ["Pop", "Rock", "Ballad", "Jazz", "Disco", "Country", "Folk", "R&B", "OPM", "Remix", "Gospel",
                 "Electronic", "Latin", "Bollywood", "TV movie theme", "Game", "Other"]):
            s = SongStyle();
            s.name = n;
            s.code = i + 1;
            self.styles.append(s);
            self.style_map[s.code] = s.name
        for n in [1, 2, 3, 4, 5, 6, 7, 8, 9, 0]:
            sw = SongWord();
            sw.name = f"{n} WORDS";
            sw.number = n;
            self.song_words.append(sw)
            siw = SingerWord();
            siw.name = f"{n} WORDS";
            siw.count = n;
            self.singer_words.append(siw)
        for n in ["Male", "Female", "Duet", "VIETNAM", "Group", "Other"]:
            st = SingerType();
            st.name = n;
            self.singer_types.append(st)

    def _parse_blocks(self, f, body_size):
        """Shared block-parsing logic used for both plaintext databases and
        the decrypted body of an encrypted (.mgd) database. `f` is any
        readable/seekable stream positioned right after the header, and
        `body_size` bounds how far into it we're allowed to read."""
        if self.header.pSongWord > 0:
            f.seek(self.header.pSongWord)
            while f.tell() < body_size:
                b = f.read(1)
                if not b or ord(b) != 0x02:
                    if b: f.seek(-1, 1)
                    break
                blk = SongWord();
                blk.parse(f, ord(f.read(1)));
                self.song_words.append(blk)
        if self.header.pSingerWord > 0:
            f.seek(self.header.pSingerWord)
            while f.tell() < body_size:
                b = f.read(1)
                if not b or ord(b) != 0x03:
                    if b: f.seek(-1, 1)
                    break
                blk = SingerWord();
                blk.parse(f, ord(f.read(1)));
                self.singer_words.append(blk)
        if self.header.pIndexStart > 0:
            f.seek(self.header.pIndexStart)
            while f.tell() < body_size:
                b_id = ord(f.read(1))
                if b_id == 0: continue
                if b_id == 0x09:
                    rest = f.read(3)
                    if len(rest) == 3:
                        val = 0x09 | (rest[0] << 8) | (rest[1] << 16) | (rest[2] << 24)
                        self.index_table.append(((val & 0xFF00) << 8) | ((val >> 16) & 0xFFFF))
                    continue
                b_size = ord(f.read(1))
                if b_id == 0x06:
                    blk = SingerType(); blk.parse(f, b_size); self.singer_types.append(blk)
                elif b_id == 0x07:
                    blk = SongLanguage(); blk.parse(f, b_size); self.languages.append(blk)
                elif b_id == 0x04:
                    blk = SongStyle(); blk.parse(f, b_size); self.styles.append(blk)
                elif b_id == 0x05:
                    blk = SingerName(); blk.parse(f, b_size); self.singers.append(blk)
                elif b_id == 0x01:
                    blk = Song(); blk.parse(f, b_size); self.songs.append(blk)
                else:
                    f.read(b_size - 2 if b_size >= 2 else 0)

    def _load_encrypted(self, filepath):
        """Load an encrypted (.mgd) database: decrypt it, verify the magic
        marker, then parse the same internal binary layout a plaintext
        .megidx/.idx file uses. mgok_db_tool.py always writes encrypted
        databases with the legacy 108-byte header, so no header-version
        heuristics are needed here."""
        self.is_encrypted = True
        with open(filepath, 'rb') as fh:
            raw_blob = fh.read()

        try:
            data = decrypt_mgd_payload(raw_blob)
        except CryptoError as e:
            raise CryptoError(
                f"Failed to decrypt database '{os.path.basename(filepath)}': {e}\n"
                "This file may not be a valid encrypted MegaOke database, or it was "
                "encrypted with a different key/IV."
            ) from e

        body_size = len(data)
        if body_size < 108:
            raise CryptoError(f"Decrypted database is too short to contain a valid header ({body_size} bytes).")

        import io
        f = io.BytesIO(data)
        self.header.parse(f.read(108))
        self.header.is_legacy = True
        f.seek(108)
        self._parse_blocks(f, body_size)

    def load(self, filepath):
        self.__init__()

        if is_mgd_path(filepath):
            self._load_encrypted(filepath)
        else:
            self.is_encrypted = False
            file_size = os.path.getsize(filepath)
            with open(filepath, 'rb') as f:
                # Read enough bytes to cover both the legacy (108) and new (112) header
                new_header_size = self.header.HEADER_SIZE + 52  # HEADER_SIZE + 26×uint16 pAscii
                legacy_header_size = 108
                header_bytes = f.read(new_header_size)

                def _valid_index_start(pos):
                    if pos <= 0 or pos >= file_size:
                        return False
                    here = f.tell()
                    try:
                        f.seek(pos)
                        b = f.read(1)
                        return bool(b) and b[0] in (0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x09)
                    finally:
                        f.seek(here)

                legacy_p_index = struct.unpack('<I', header_bytes[52:56])[0] if len(header_bytes) >= 56 else 0
                extended_p_index = struct.unpack('<I', header_bytes[56:60])[0] if len(header_bytes) >= 60 else 0
                p_singer_word = struct.unpack('<I', header_bytes[24:28])[0] if len(header_bytes) >= 28 else 0
                legacy_valid = legacy_p_index > p_singer_word and _valid_index_start(legacy_p_index)
                extended_valid = extended_p_index > p_singer_word and _valid_index_start(extended_p_index)
                is_legacy = legacy_valid and not extended_valid

                self.header.parse(header_bytes[:legacy_header_size] if is_legacy else header_bytes)
                self.header.is_legacy = is_legacy
                # Seek past the header before reading blocks
                f.seek(legacy_header_size if is_legacy else new_header_size)
                self._parse_blocks(f, file_size)

        for s in self.styles: self.style_map[s.code] = s.name
        for i in range(min(len(self.songs), len(self.index_table))): self.songs[i].code = self.index_table[i]

        # 1. Map language IDs to their correct encodings
        lang_enc_map = {}
        for i, l in enumerate(self.languages):
            lang_enc_map[i] = get_encoding_for_language(l.name)

        # 2. Apply encoding to songs AND their associated singers
        for s in self.songs:
            if s.lang_id in lang_enc_map:
                target_enc = lang_enc_map[s.lang_id]
                s.current_encoding = target_enc

                # Update the singer's encoding based on the song's language
                if 0 <= s.singer_idx < len(self.singers):
                    self.singers[s.singer_idx].preferred_encoding = target_enc

    def find_gap_code(self):
        codes = sorted([s.code for s in self.songs])
        for i in range(len(codes) - 1):
            if codes[i + 1] != codes[i] + 1: return codes[i] + 1
        return codes[-1] + 1 if codes else 1

    def save(self, filepath):
        if self.is_encrypted:
            # Safety net: even if a caller forgets to check is_encrypted before
            # letting the user add/edit/delete songs, never silently overwrite
            # (or corrupt) an encrypted .mgd database. Encrypted DB write
            # support isn't implemented yet -- these stay read-only for now.
            raise CryptoError(
                "This database was loaded from an encrypted (.mgd) file. Encrypted "
                "databases are read-only for now and cannot be modified or saved."
            )
        # Update references and counters
        for s in self.songs: s._ref = self.singers[s.singer_idx] if 0 <= s.singer_idx < len(self.singers) else None
        self.singers.sort(key=lambda x: normalize_sort_key(x.name))
        s_map = {s: i for i, s in enumerate(self.singers)}
        for s in self.songs:
            s.singer_idx = s_map.get(s._ref, 0)
            if hasattr(s, '_ref'): del s._ref

        self.songs.sort(key=lambda x: normalize_sort_key(x.name))

        s_counts = {};
        l_counts = {};
        sty_counts = {}
        for s in self.songs:
            s_counts[s.singer_idx] = s_counts.get(s.singer_idx, 0) + 1
            l_counts[s.lang_id] = l_counts.get(s.lang_id, 0) + 1
            sty_counts[s.style] = sty_counts.get(s.style, 0) + 1
        for i, s in enumerate(self.singers): s.count = s_counts.get(i, 0)
        for i, l in enumerate(self.languages): l.count = l_counts.get(i, 0)
        for s in self.styles: s.count = sty_counts.get(s.code, 0)

        sw_map = {i: 0 for i in range(11)};
        siw_map = {i: 0 for i in range(11)}
        for s in self.songs:
            c = len(s.name.split()) if len(s.name.split()) <= 9 else 0
            sw_map[c] += 1
        for s in self.singers:
            c = len(s.name.split()) if len(s.name.split()) <= 9 else 0
            siw_map[c] += 1
        for x in self.song_words: x.count = sw_map.get(x.number, 0)
        for x in self.singer_words: x.number = siw_map.get(x.count, 0)

        ascii_t = [0] * 26;
        curr = 0
        for i, s in enumerate(self.songs):
            nm = normalize_sort_key(s.name)
            if nm and 'A' <= nm[0] <= 'Z':
                code = ord(nm[0]) - ord('A')
                while curr <= code: ascii_t[curr] = i; curr += 1
        while curr < 26: ascii_t[curr] = len(self.songs); curr += 1
        self.header.pAscii = ascii_t

        with open(filepath, 'wb') as f:
            # Reserve space for the new larger header (HEADER_SIZE + 26×2 bytes for pAscii)
            header_placeholder_size = self.header.HEADER_SIZE + 52  # 52 = 26 × uint16
            f.write(b'\x00' * header_placeholder_size)
            pSinPos = f.tell();
            f.write(b'\x00' * (((len(self.singers) + 9) // 10) * 4))
            pSonPos = f.tell();
            f.write(b'\x00' * (((len(self.songs) + 99) // 100) * 4))
            pSonW = f.tell() if self.song_words else 0;
            [f.write(x.pack()) for x in self.song_words]
            pSinW = f.tell() if self.singer_words else 0;
            [f.write(x.pack()) for x in self.singer_words]
            pIdx = f.tell()
            r_st = f.tell() - pIdx;
            [f.write(x.pack()) for x in self.singer_types]
            r_lt = f.tell() - pIdx;
            [f.write(x.pack()) for x in self.languages]
            r_sot = f.tell() - pIdx;
            [f.write(x.pack()) for x in self.styles]
            r_sc = f.tell() - pIdx
            sin_off = [];
            son_off = []
            for i, s in enumerate(self.singers):
                if i % 10 == 0: sin_off.append(f.tell() - pIdx)
                f.write(s.pack())
            r_si = f.tell() - pIdx
            for i, s in enumerate(self.songs):
                if i % 100 == 0: son_off.append(f.tell() - pIdx)
                f.write(s.pack())
            pNumIdx = f.tell() - pIdx
            for s in self.songs:
                val = ((s.code & 0xFFFF) << 16) | ((s.code >> 8) & 0xFF00) | 0x09
                f.write(struct.pack('<I', val))

            cur = f.tell()
            if sin_off: f.seek(pSinPos); [f.write(struct.pack('<I', x)) for x in sin_off]
            if son_off: f.seek(pSonPos); [f.write(struct.pack('<I', x)) for x in son_off]
            f.seek(cur)

            self.header.pSingerType = r_st;
            self.header.pLanguageType = r_lt;
            self.header.pSongType = r_sot
            self.header.pSingerCode = r_sc;
            self.header.pSongInfo = r_si;
            self.header.pSongWord = pSonW
            self.header.pSingerWord = pSinW;
            self.header.SingerNum = len(self.singers);
            self.header.SongNum = len(self.songs)
            self.header.SongWordNum = len(self.song_words);
            self.header.SingerWordNum = len(self.singer_words)
            self.header.SongNameNumFlag = len(self.song_words);
            self.header.SingerNameNumFlag = len(self.singer_words)
            self.header.pSingerPos = pSinPos;
            self.header.pSongPos = pSonPos;
            self.header.pNumIndexPos = pNumIdx
            self.header.pIndexStart = pIdx
            f.seek(0);
            f.write(self.header.pack())


# --- Existing Parsing Functions below ---

def parse_megidx(buffer, log_func):
    """Port of the JavaScript parseMegIdx function."""
    stream = ByteStream(buffer)
    new_db = {"songs": [], "artists": [], "languages": []}
    languages_map = {}
    artists_map = {}
    midi_count, mp3_count, mtv_count = 0, 0, 0

    if len(buffer) < 34:
        raise ValueError("File is too small to be a MEGIDX file.")

    p_song_word = struct.unpack('<I', buffer[20:24])[0]
    # SongNum is now a uint32 at offset 32 (after 7×uint32=28 bytes + SingerNum uint32=4 bytes).
    # For backward compatibility we also try the legacy uint16 at offset 30, and pick
    # whichever reading is consistent with the actual number of song blocks found.
    song_num_v2 = struct.unpack('<I', buffer[32:36])[0] if len(buffer) >= 36 else 0
    song_num_v1 = struct.unpack('<H', buffer[30:32])[0] if len(buffer) >= 32 else 0
    # Heuristic: if the v2 value is plausible (non-zero and reasonable) use it,
    # otherwise fall back to v1.  A value > 5_000_000 is almost certainly noise.
    song_num = song_num_v2 if (0 < song_num_v2 <= 5_000_000) else song_num_v1

    stream.seek_to(p_song_word)
    block_id = stream.get_byte(0)

    # Skip unused blocks
    while block_id in (2, 3, 4, 6):
        length = stream.get_byte(1)
        if length < 4 or stream.is_over(): break
        stream.read_array(length)
        block_id = stream.get_byte(0)

    # Parse Languages (Block 7)
    while block_id == 7:
        length = stream.get_byte(1)
        if length < 4 or stream.is_over(): break
        stream.read_u8()
        stream.read_u8()
        stream.read_le_u16()
        name_bytes = stream.read_array(length - 4)
        name = translate_text(name_bytes, "GBK")
        lang_id = len(new_db["languages"])
        new_db["languages"].append({"id": lang_id, "name": name})
        languages_map[lang_id] = name
        block_id = stream.get_byte(0)

    # Skip SongType again
    while block_id == 4:
        length = stream.get_byte(1)
        if length < 5 or stream.is_over(): break
        stream.read_array(length)
        block_id = stream.get_byte(0)

    # Parse Artists (Block 5) - MODIFIED
    while block_id == 5:
        length = stream.get_byte(1)
        if length < 5 or stream.is_over(): break
        stream.read_u8()
        stream.read_u8()
        stream.read_le_u16()
        stream.read_u8()
        name_bytes = stream.read_array(length - 5)
        artist_id = len(new_db["artists"])

        # --- FIX START: Huwag i-decode agad dito para hindi maging Chinese ---
        artist = {"id": artist_id, "name_bytes": name_bytes}
        # --- FIX END ---

        new_db["artists"].append(artist)
        artists_map[artist_id] = artist
        block_id = stream.get_byte(0)
    log_func(f"Parsed {len(new_db['artists'])} Artist blocks.")

    # Parse Songs (Block 1) - MODIFIED
    while block_id == 1:
        length = stream.get_byte(1)
        if length < 12 or stream.is_over():
            actual_length = stream.read_array(1)[0] if length == 0 else length
            if actual_length == 0: actual_length = 12
            stream.seek_to(stream.get_pos() + actual_length - 1)
            block_id = stream.get_byte(0)
            continue

        stream.read_u8()
        stream.read_u8()
        stream.read_u8()
        lang_id_byte = stream.read_u8()
        singer_id = stream.read_le_u16() & 0x3FFF

        b_is_mp3 = (lang_id_byte & 0x80) != 0
        lang_id = lang_id_byte & 0x7F

        # Get Language Name
        lang_name = languages_map.get(lang_id, "OTHER")

        # --- FIX START: Decode Singer based on Language ---
        artist_entry = artists_map.get(singer_id, {})
        raw_artist_bytes = artist_entry.get("name_bytes", b"UNKNOWN")

        if lang_name == "VIETNAM":
            # Kapag Vietnam, gamitin ang VNI Converter para sa Singer Name (readable text)
            decoded_artist = g_vietnam_converter.to_string(raw_artist_bytes, lang_name)
        else:
            # Kapag Chinese/Other, gamitin ang standard translate (GBK/ISO)
            decoded_artist = translate_text(raw_artist_bytes, lang_name)
        # --- FIX END ---

        song = {
            "type": "unknown", "code": 0, "name": "",
            "artistName": decoded_artist,  # Updated Artist Name
            "langName": lang_name, "lang_id": lang_id,
            "midi_pos": 0, "midi_size": 0, "mp3_vol_index": 0, "mp3_pos": 0, "mp3_size": 0
        }

        name_len = 0
        if not b_is_mp3:
            song["type"] = "midi"
            song["midi_size"] = stream.read_le_u16()
            song["midi_pos"] = stream.read_le_u32()
            name_len = length - 12
            midi_count += 1
        else:
            megmid_size = stream.read_le_u16()
            megmid_pos = stream.read_le_u32()
            if megmid_size == 0xFFFF:
                song["type"] = "mtv"
                song["midi_pos"] = megmid_pos
                song["midi_size"] = 0xFFFF
                name_len = length - 12
                mtv_count += 1
            else:
                if length < 18:
                    stream.read_array(length - 12)
                    block_id = stream.get_byte(0)
                    continue
                song["type"] = "mp3"
                song["midi_pos"] = megmid_pos
                song["midi_size"] = megmid_size
                val_raw = stream.read_le_u32()
                song["mp3_vol_index"] = (val_raw >> 24) & 0xF
                song["mp3_pos"] = val_raw & 0xFFFFFF
                song["mp3_size"] = stream.read_le_u16()
                name_len = length - 18
                mp3_count += 1

        # Decode Song Title - Hayaan lang ang logic ni `utils.py` (ISO-8859-1 para sa Vietnam)
        name_bytes = stream.read_array(name_len)
        song["name"] = translate_text(name_bytes, song["langName"])

        # Sort Char Logic
        song_name_upper = song["name"].upper().strip()
        if song_name_upper:
            fc = song_name_upper[0]
            if 'A' <= fc <= 'Z':
                song["sort_char"] = fc
            elif '0' <= fc <= '9':
                song["sort_char"] = '#'
            else:
                song["sort_char"] = '?'
        else:
            song["sort_char"] = '?'

        new_db["songs"].append(song)
        block_id = stream.get_byte(0)

    log_func(f"Found {len(new_db['songs'])} songs.")

    # Read Codes
    code_count = 0
    while code_count < song_num and not stream.is_over():
        try:
            id_val = stream.read_u8()
            if id_val == 0: continue
            if id_val != 9: break
            v1, v2, v3 = stream.read_u8(), stream.read_u8(), stream.read_u8()
            code = 80000 + (((v3 - 0x38) * 256) + (v2 - 0x80)) if v1 == 0x01 else (v1 << 16) | (v3 << 8) | v2
            if code_count < len(new_db["songs"]): new_db["songs"][code_count]["code"] = code
            code_count += 1
        except:
            break

    new_db["languages"] = languages_map
    return new_db


def load_and_parse_megidx(buffer, log_func):
    """Port of the JS fallback logic for parsing."""
    try:
        log_func("Attempt 1: Parsing as Flat File (from byte 0)...")
        return parse_megidx(buffer, log_func)
    except Exception as e1:
        log_func(f"Flat File parse failed: {e1}. Trying fallback...", "warn")
        try:
            log_func("Attempt 2: Parsing with 2048-byte offset...")
            return parse_megidx(buffer[2048:], log_func)
        except Exception as e2:
            log_func(f"Fallback parse also failed: {e2}", "error")
            raise e2


# -----------------------
# Helpers
# -----------------------
def read_be16(b, i): return int.from_bytes(b[i:i + 2], 'big')


def read_be32(b, i): return int.from_bytes(b[i:i + 4], 'big')


def read_vlq(b, i):
    val = 0
    while True:
        byte = b[i]
        i += 1
        val = (val << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            break
    return val, i


# In parsers.py

def _looks_like_lyric(txt: str) -> bool:
    # Check explicitly for space events before stripping
    if txt == " ":
        return True

    s = txt.strip()
    if not s:
        if '\r' in txt or '\n' in txt:
            return True
        return False

    # Support / as a line break
    if s.startswith('/') or s.startswith('\\'):
        return True

    # Filter specific garbage start chars often found in track names
    if s[0] in ('#'):
        return False

    # --- FIX: Handle @ specifically ---
    # By default, @ lines are treated as metadata (e.g., @TITLE, @KMIDI).
    # However, we MUST allow speaker tags (@m, @w, @c).
    if s[0] == '@':
        # Check if the second character is a valid speaker code (m, w, c)
        # e.g., "@m", "@mWhen", "@w..."
        if len(s) > 1 and s[1].lower() in ('m', 'w', 'c'):
            return True
        return False
    # ----------------------------------

    alpha_count = sum(1 for c in s if c.isalpha())
    digit_count = sum(1 for c in s if c.isdigit())

    if alpha_count == 0 and digit_count == 0:
        if all(char in ":!?%().,'`’\"-~ " for char in s):
            return True
        return False

    return True


def extract_metadata_from_marker(s: str, is_lyric_event: bool = False) -> dict:
    tags = ['lag', 'lan', 'sty', 't', 's', 'l', 'm', 'x']

    metadata = {}
    i = 0
    length = len(s)
    while True:
        at = s.find('@', i)
        if at == -1:
            break

        found = None
        content_start = -1

        start = at + 1
        for tag in sorted(tags, key=lambda x: -len(x)):
            end = start + len(tag)
            if end <= length and s[start:end].lower() == tag:
                if is_lyric_event and tag == 'm':
                    # Prevent @m speaker tags from being consumed as metadata
                    continue

                found = tag
                content_start = end
                break

        if not found:
            i = at + 1
            continue

        k = s.find('@', content_start)
        if k == -1:
            content = s[content_start:].strip()
            i = length
        else:
            content = s[content_start:k].strip()
            i = k

        if found:
            metadata[found] = content

    return metadata


# ---------------------------------------------------------------------------
# Chord-track detection
# ---------------------------------------------------------------------------
# Some MIDI files ship a dedicated track (separate from LYRICS) whose track
# name (Meta 0x03) identifies it as holding chord names instead of sung
# lyrics — e.g. "CHORD NAME", "Chords", "Chord". These tracks encode chord
# symbols ("G ", "D ", "Em ", ...) using the exact same Lyric (0x05) meta
# event type as real lyrics, so without special-casing them they leak
# straight into the lyric display.
#
# Any track whose name matches is EXCLUDED from lyric_events entirely and
# routed into its own chord_events_ticks list instead, so the caller can
# feed it into the authored "Chords Display" method (see
# MegaOke._update_chord_display) rather than showing it as sung lyrics.
_CHORD_TRACK_NAME_RE = re.compile(r'^(chord|chords|chordname|chord name)$', re.IGNORECASE)

def _is_chord_track_name(name: str) -> bool:
    if not name:
        return False
    n = name.strip().lower()
    if not n:
        return False
    if _CHORD_TRACK_NAME_RE.match(n):
        return True
    # Normalize away punctuation/whitespace variants, e.g. "Chord-Name", "CHORD_NAME:"
    n_clean = re.sub(r'[^a-z]', '', n)
    return n_clean in ("chord", "chords", "chordname", "CHORD NAME", "Chords")


def parse_midi_file(path_or_bytes, lang_name: str = "OTHER"):
    """
    Parses MIDI file with strict encoding based on lang_name.
    Accepts either a file path (str) or raw bytes already in memory.
    """
    # 1. Determine Encoding based on strict Language Map
    lang_key = lang_name.upper().strip()
    target_charset = LANGUAGE_TO_CHARSET.get(lang_key, "iso-8859-1")

    # Map internal charset names to Python codec names if necessary
    if target_charset == "VNI-WIN":
        # Lyrics in MIDI for Vietnam are usually just VNI-encoded bytes treated as Latin1
        # We decode as latin1 here, and the Painter font (if set to VNI) handles display,
        # OR we convert them if your font is Unicode.
        # Assuming we convert to Unicode for display:
        lyric_encoding = "iso-8859-1"
        should_convert_vni = True
    else:
        lyric_encoding = target_charset
        should_convert_vni = False

    # 2. Load raw bytes — from RAM (bytes) or from disk (str path)
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes)
    else:
        data = open(path_or_bytes, 'rb').read()

    if data[0:4] != b'MThd':
        raise ValueError("Not a valid MIDI file")

    hdr_len = read_be32(data, 4)
    format_type = read_be16(data, 8)
    ntrks = read_be16(data, 10)
    division = read_be16(data, 12)
    ticks_per_beat = division

    offset = 8 + hdr_len
    tracks = []
    for t in range(ntrks):
        if data[offset:offset + 4] != b'MTrk':
            raise ValueError("Expected MTrk at offset %d" % offset)
        trk_len = read_be32(data, offset + 4)
        trk_start = offset + 8
        trk_end = trk_start + trk_len
        tracks.append((trk_start, trk_end))
        offset = trk_end

    lyric_events = []
    text_events_raw = []
    tempo_events = []
    text_meta_events = []
    chord_events = []   # (abs_tick, chord_text) — from a dedicated CHORD/CHORDS/"CHORD NAME" track

    def _scan_track_name(start, end):
        """Cheap pre-pass over one track's byte range: return its Meta 0x03
        Track Name text (or "" if none / on any parse hiccup). Used only to
        decide whether the track's 0x05 events are lyrics or chord names."""
        i = start
        try:
            while i < end:
                _delta, i = read_vlq(data, i)
                status = data[i]; i += 1
                if status == 0xFF:
                    meta_type = data[i]; i += 1
                    length, i = read_vlq(data, i)
                    if meta_type == 0x03:
                        raw = data[i:i + length]
                        try:
                            return raw.decode(lyric_encoding, errors='ignore')
                        except Exception:
                            return raw.decode('iso-8859-1', errors='ignore')
                    i += length
                elif status in (0xF0, 0xF7):
                    length, i = read_vlq(data, i)
                    i += length
                elif status >= 0x80:
                    ttype = status & 0xF0
                    if ttype in (0xC0, 0xD0): i += 1
                    else: i += 2
                else:
                    # Running status without a prior status byte in this
                    # pre-pass — bail out quietly, name-scan is best-effort.
                    break
        except Exception:
            pass
        return ""

    for ti, (start, end) in enumerate(tracks):
        track_is_chord = _is_chord_track_name(_scan_track_name(start, end))

        i = start
        abs_tick = 0
        running_status = None
        while i < end:
            delta, i = read_vlq(data, i)
            abs_tick += delta
            status = data[i];
            i += 1
            if status == 0xFF:
                meta_type = data[i];
                i += 1
                length, i = read_vlq(data, i)
                meta_data = data[i:i + length]

                # Tempo
                if meta_type == 0x51 and length == 3:
                    tempo = int.from_bytes(meta_data, 'big')
                    tempo_events.append((abs_tick, tempo))

                # Text/Lyrics/Marker
                if meta_type in (0x01, 0x05, 0x06):
                    # --- APPLIED STRICT ENCODING HERE ---
                    try:
                        if should_convert_vni:
                            # Special case: Decode bytes to raw string, then apply VNI converter
                            txt = g_vietnam_converter.to_string(meta_data, g_vietnam_converter.CHARSET_VNIWIN)
                        else:
                            txt = meta_data.decode(lyric_encoding)
                            if lyric_encoding == "cp1258":
                                txt = unicodedata.normalize('NFC', txt)
                    except UnicodeDecodeError:
                        # If strict encoding fails, fallback gracefully to Latin1
                        txt = meta_data.decode('iso-8859-1', errors='ignore')
                    except Exception:
                        txt = ""

                    # txt = txt.replace('\x00', '')
                    txt = txt.replace('<', ' ')

                    # 0x05 is STRICTLY Lyrics — UNLESS this track is a
                    # dedicated chord-name track ("CHORD NAME" / "Chords" /
                    # "Chord"), in which case route it to chord_events and
                    # keep it completely out of the lyric display.
                    if meta_type == 0x05:
                        if track_is_chord:
                            # Some chord tracks embed CR/LF (0x0D 0x0A) bytes
                            # inside the chord text itself, not just at the
                            # edges — strip() alone won't remove those, so
                            # explicitly scrub \r and \n from anywhere in
                            # the string before using it as a chord symbol.
                            chord_txt = txt.replace('\r', '').replace('\n', '').strip()
                            if chord_txt:
                                chord_events.append((abs_tick, chord_txt))
                        else:
                            parsed_tags = extract_metadata_from_marker(txt, is_lyric_event=True)
                            if parsed_tags:
                                for k, v in parsed_tags.items():
                                    text_meta_events.append((abs_tick, f"@{k}{v}"))
                                cleaned = txt
                                for k in parsed_tags:
                                    cleaned = re.sub(r'(?i)@' + re.escape(k) + r'[^@]*', '', cleaned)
                                if cleaned.strip() or '\r' in cleaned or '\n' in cleaned:
                                    lyric_events.append((abs_tick, cleaned))
                            else:
                                lyric_events.append((abs_tick, txt))

                    # 0x01 (Text) — normally raw text, BUT some MIDI exports
                    # (e.g. "Selos - Shaira") encode the chord symbols using
                    # Meta 0x01 instead of 0x05. For a track already
                    # identified as a chord track, route 0x01 the same way
                    # as 0x05 (incl. CR/LF scrubbing) so those chords aren't
                    # silently dropped.
                    elif meta_type == 0x01:
                        if track_is_chord:
                            chord_txt = txt.replace('\r', '').replace('\n', '').strip()
                            if chord_txt:
                                chord_events.append((abs_tick, chord_txt))
                        else:
                            text_events_raw.append((abs_tick, txt))

                    # 0x06 (Marker) — skip entirely for chord tracks
                    elif meta_type == 0x06:
                        if not track_is_chord and txt.strip():
                            text_meta_events.append((abs_tick, txt))

                i += length
                running_status = None
            elif status in (0xF0, 0xF7):
                length, i = read_vlq(data, i)
                i += length
                running_status = None
            elif status >= 0x80:
                running_status = status
                ttype = status & 0xF0
                if ttype in (0xC0, 0xD0):
                    i += 1
                else:
                    i += 2
            else:
                if running_status is None: raise ValueError("Running status error")
                ttype = running_status & 0xF0
                if ttype in (0xC0, 0xD0):
                    pass
                else:
                    i += 1

    # --- KAR / Soft Karaoke Fallback Logic ---
    # If no standard lyrics (0x05) were found, assume it might be a KAR file using 0x01 Text events for lyrics.
    if not lyric_events and text_events_raw:
        for abs_tick, txt in text_events_raw:
            # Filter metadata starting with @ (Soft Karaoke standard)
            # e.g. @KMIDI, @TTitle, @L, etc.
            if txt.startswith('@'):
                # Treat as potential metadata
                parsed_tags = extract_metadata_from_marker(txt, is_lyric_event=True)
                if parsed_tags:
                    for k, v in parsed_tags.items():
                        text_meta_events.append((abs_tick, f"@{k}{v}"))

                    cleaned = txt
                    for k in parsed_tags:
                        cleaned = re.sub(r'(?i)@' + re.escape(k) + r'[^@]*', '', cleaned)

                    # If empty after removing tags, it's just metadata
                    if not cleaned.strip() and not ('\r' in cleaned or '\n' in cleaned):
                        continue

                    # If content remains, use it as lyric
                    lyric_events.append((abs_tick, cleaned))
                else:
                    # Starts with @ but didn't match specific tags?
                    # KAR files use @T for title, @L for Lang, @T for Artist.
                    # extract_metadata_from_marker handles specific tags.
                    # We'll treat generic @ lines as metadata just in case to avoid showing junk on screen.
                    text_meta_events.append((abs_tick, txt))
            else:
                # Normal text lines in 0x01 in the absence of 0x05 are treated as lyrics
                lyric_events.append((abs_tick, txt))

    # If we DID have standard lyrics, then 0x01 events are typically Track Names or Comments.
    # Add them to metadata so we can scan for Title/Artist if missing.
    if not lyric_events and text_events_raw:
        for abs_tick, txt in text_events_raw:
            if txt.startswith('@'):
                text_meta_events.append((abs_tick, txt))  # Simplified for brevity, keep your original KAR logic
            else:
                lyric_events.append((abs_tick, txt))
    elif lyric_events and text_events_raw:
        for abs_tick, txt in text_events_raw:
            if txt.strip(): text_meta_events.append((abs_tick, txt))

    lyric_events.sort(key=lambda x: x[0])
    tempo_events.sort(key=lambda x: x[0])
    text_meta_events.sort(key=lambda x: x[0])

    if not tempo_events or tempo_events[0][0] != 0:
        tempo_events.insert(0, (0, 500000))

    metadata = {}
    if text_meta_events:
        # --- FIX: Filter out untagged markers ---
        # Only combine text events that specifically contain a metadata tag marker ('@').
        # This prevents untagged events (e.g., "Verse 1", "Copyright", "Bridge")
        # from being appended to the Title or Singer.
        filtered_events = [txt for (_tick, txt) in text_meta_events if '@' in txt]
        combined = " ".join(filtered_events)

        parsed = extract_metadata_from_marker(combined, is_lyric_event=False)
        for key in ['t', 's', 'l', 'm', 'lag', 'lan', 'sty']:
            if key in parsed: metadata[key] = parsed[key].strip()

    cleaned_lyric_events = []
    for (abs_tick, txt) in lyric_events:
        # (Clean tags logic from previous code)
        tags_to_remove = ['lag', 'lan', 'sty', 't', 's', 'l', 'x']
        cleaned = txt
        for tag in tags_to_remove:
            cleaned = re.sub(r'(?i)@' + re.escape(tag) + r'[^@]*', '', cleaned)

        if cleaned or '\r' in cleaned or '\n' in cleaned:
            if _looks_like_lyric(cleaned):
                cleaned_lyric_events.append((abs_tick, cleaned))

    def ticks_to_ms(abs_tick):
        # (Same calculation logic)
        ms = 0.0
        tpb = ticks_per_beat
        for idx in range(len(tempo_events)):
            start_tick, tempo = tempo_events[idx]
            if idx + 1 < len(tempo_events):
                end_tick = tempo_events[idx + 1][0]
            else:
                end_tick = abs_tick
            if abs_tick <= start_tick: break
            seg_end = min(abs_tick, end_tick)
            seg_ticks = seg_end - start_tick
            ms_per_tick = tempo / tpb / 1000.0
            ms += seg_ticks * ms_per_tick
            if abs_tick <= end_tick: break
        return ms

    lyric_tuples = [(abs_tick, ticks_to_ms(abs_tick), text) for (abs_tick, text) in cleaned_lyric_events]

    chord_events.sort(key=lambda x: x[0])
    chord_tuples = [(abs_tick, ticks_to_ms(abs_tick), text) for (abs_tick, text) in chord_events]

    # --- REMOTE UPGRADE: PRECOMPUTE FULL TEMPO MAP ---
    built_tempo_map = build_tempo_map(tempo_events, ticks_per_beat)
    # -------------------------------------------------

    return {
        'ticks_per_beat': ticks_per_beat,
        'tempo_map': built_tempo_map,
        'lyric_events_ticks': lyric_tuples,
        'chord_events_ticks': chord_tuples,
        'metadata': metadata
    }


class Fragment:
    def __init__(self, abs_tick, abs_ms, text):
        self.abs_tick = abs_tick
        self.abs_ms = abs_ms
        self.text = text  # This will hold CLEAN text (e.g. "止")
        self.ruby_data = []  # List of tuples: (char_index_in_text, ruby_string)
        self.width_px = 0.0

        # --- NEW PROPERTIES FOR SMOOTH LYRICS ---
        self.duration_ticks = 0
        self.end_tick = 0
        self.end_ms = 0.0
        self.inv_duration = 0.0


class LyricLine:
    def __init__(self, start_ms):
        self.start_ms = start_ms
        self.end_ms = start_ms
        self.fragments: List[Fragment] = []
        self.total_width_px = 0.0
        self.speaker_tag = ''
        self.romanized = ""  # <--- NEW: Store Romanization Text

    def full_text(self):
        return ''.join(f.text for f in self.fragments)


def build_lines_from_fragments(lyric_tuples: List[Tuple[int, float, str]], lang_name: str = "", ticks_per_beat: int = 480) -> List[LyricLine]:
    lines = []
    cur_line = None
    last_speaker_tag = ''

    # Check if language implies Japanese
    is_japanese = lang_name and any(x in lang_name.upper() for x in ['JAPAN', 'JP', 'JAP'])

    for abs_tick, abs_ms, text in lyric_tuples:
        text_clean = text.replace('^', '').replace('<', ' ')

        # --- Speaker Tag Logic (Kept same) ---
        has_tag_this_event = False
        m = re.match(r'(?i)^\s*@([mwc])\s*(.*)', text_clean, re.DOTALL)
        m_alt = None
        if not m: m_alt = re.match(r'(?i)^\s*([MFBD]):\s*(.*)', text_clean, re.DOTALL)

        if m:
            tag_char = m.group(1).lower()
            last_speaker_tag = f'@{tag_char}'
            text_clean = m.group(2)
            has_tag_this_event = True
        elif m_alt:
            raw_tag = m_alt.group(1).upper()
            if raw_tag == 'M':
                last_speaker_tag = '@m'
            elif raw_tag == 'F':
                last_speaker_tag = '@w'
            elif raw_tag in ('B', 'D'):
                last_speaker_tag = '@c'
            text_clean = m_alt.group(2)
            has_tag_this_event = True

        if has_tag_this_event and cur_line is not None:
            cur_line.speaker_tag = last_speaker_tag

        content_text = text_clean

        # Filter garbage
        has_break_char = any(c in content_text for c in ['\r', '\n', '/', '\\'])
        if (not content_text and not has_break_char): continue
        if not content_text.strip() and not has_break_char and content_text != " ": continue
        if not has_tag_this_event:
            if (content_text.strip().lower() in () or
                    (abs_ms < 1000 and content_text.isupper() and len(content_text) < 30 and not has_break_char)):
                continue

        if cur_line is None:
            cur_line = LyricLine(abs_ms)
            cur_line.speaker_tag = last_speaker_tag

        # --- Helper to process Ruby Tags in text ---
        def process_fragment_text(raw_text, auto_generate=False):
            # 1. Standard Bracket Parsing
            pattern = re.compile(r'([^\[]*)\[([^\]]+)\]')
            clean_str = ""
            ruby_list = []

            # Check if brackets exist
            if '[' in raw_text and ']' in raw_text:
                last_pos = 0
                for match in pattern.finditer(raw_text):
                    prefix = match.group(1)
                    ruby = match.group(2)
                    pre_match = raw_text[last_pos:match.start()]
                    clean_str += pre_match
                    target_index = len(clean_str)
                    clean_str += prefix
                    ruby_list.append({'index': target_index, 'text': ruby, 'kanji': prefix})
                    last_pos = match.end()
                clean_str += raw_text[last_pos:]
            else:
                clean_str = raw_text
                # 2. Auto-Generate if requested and no explicit brackets found
                if auto_generate and is_japanese:
                    generated = romanizer.generate_ruby_structure(clean_str)
                    if generated:
                        ruby_list = generated

            return clean_str, ruby_list

        if has_break_char:
            normalized_text = content_text.replace('\r', '\n').replace('/', '\n').replace('\\', '\n')
            parts = normalized_text.split('\n')

            if parts[0]:
                # Enable auto_generate
                final_txt, rubies = process_fragment_text(parts[0], auto_generate=True)
                frag = Fragment(abs_tick, abs_ms, final_txt)
                frag.ruby_data = rubies
                cur_line.fragments.append(frag)
                cur_line.end_ms = abs_ms

            if len(parts) > 1:
                if cur_line.fragments: lines.append(cur_line)
                cur_line = None

            for i, part in enumerate(parts[1:]):
                if part and part.strip():
                    cur_line = LyricLine(abs_ms)
                    cur_line.speaker_tag = last_speaker_tag

                    # Enable auto_generate
                    final_txt, rubies = process_fragment_text(part, auto_generate=True)
                    frag = Fragment(abs_tick, abs_ms, final_txt)
                    frag.ruby_data = rubies

                    cur_line.fragments.append(frag)
                    cur_line.end_ms = abs_ms

                    is_last_part = (i == len(parts[1:]) - 1)
                    if not is_last_part:
                        if cur_line.fragments: lines.append(cur_line)
                        cur_line = None
                else:
                    if cur_line is not None:
                        if cur_line.fragments: lines.append(cur_line)
                        cur_line = None
        else:
            if content_text:
                # Enable auto_generate
                final_txt, rubies = process_fragment_text(content_text, auto_generate=True)
                frag = Fragment(abs_tick, abs_ms, final_txt)
                frag.ruby_data = rubies
                cur_line.fragments.append(frag)
                cur_line.end_ms = abs_ms

    if cur_line and cur_line.fragments:
        lines.append(cur_line)

        # --- PASS 3: Calculate Smooth Durations and Inject MS (JS 1:1 Port) ---
    all_frags = []
    for line in lines:
        if line.fragments:
            all_frags.extend(line.fragments)

    tpb = ticks_per_beat
    for i, curr in enumerate(all_frags):
        nxt = all_frags[i + 1] if i + 1 < len(all_frags) else None

        if nxt:
            gap = nxt.abs_tick - curr.abs_tick
            # FIX: Hard cap the lyric fill duration!
            if gap > tpb * 4:
                curr.duration_ticks = tpb * 2
            else:
                curr.duration_ticks = gap
        else:
            curr.duration_ticks = tpb * 2

        curr.inv_duration = 1.0 / curr.duration_ticks if curr.duration_ticks > 0 else 0.0
        curr.end_tick = curr.abs_tick + curr.duration_ticks

        # Estimate end_ms based on actual gap ratio to maintain sync
        if nxt and nxt.abs_tick > curr.abs_tick:
            gap_ms = nxt.abs_ms - curr.abs_ms
            ratio = curr.duration_ticks / (nxt.abs_tick - curr.abs_tick)
            curr.end_ms = curr.abs_ms + (gap_ms * ratio)
        else:
            curr.end_ms = curr.abs_ms + 1000.0  # Safe fallback for last syllable

    # Assign line-level bounds
    for line in lines:
        if line.fragments:
            line.start_ms = line.fragments[0].abs_ms
            line.end_ms = line.fragments[-1].end_ms

    return [line for line in lines if line.fragments]