from megaoke.core.config import *
import unicodedata

class ByteStream:
    """Python port of the JavaScript ByteStream class."""
    def __init__(self, buffer):
        self.stream = io.BytesIO(buffer)
        self.len = len(buffer)

    def get_pos(self):
        return self.stream.tell()

    def seek_to(self, pos):
        self.stream.seek(pos)

    def is_over(self):
        return self.stream.tell() >= self.len

    def get_byte(self, offset=0):
        current_pos = self.stream.tell()
        if current_pos + offset >= self.len:
            return 0
        self.stream.seek(current_pos + offset)
        val = self.stream.read(1)
        self.stream.seek(current_pos)
        return int.from_bytes(val, 'little') if val else 0

    def read_u8(self):
        if self.is_over():
            return 0
        return int.from_bytes(self.stream.read(1), 'little')

    def read_le_u16(self):
        if self.stream.tell() + 2 > self.len:
            self.stream.seek(self.stream.tell() + 2)
            return 0
        return struct.unpack('<H', self.stream.read(2))[0]

    def read_le_u32(self):
        if self.stream.tell() + 4 > self.len:
            self.stream.seek(self.stream.tell() + 4)
            return 0
        return struct.unpack('<I', self.stream.read(4))[0]

    def read_array(self, length):
        if self.stream.tell() + length > self.len:
            length = self.len - self.stream.tell()
        if length < 0:
            length = 0
        return self.stream.read(length)

class VietnamCode:
    """Port of the JavaScript VietnamCode class for VNI-WIN encoding."""
    CHARSET_VNIWIN = 1
    CHARSET_UNICODE = 6

    SINGLE_BYTE_TABLES = [
        None,
        bytes([
            65,97,193,225,128,224,129,228,130,227,229,229,194,226,131,195,132,192,
            133,196,197,197,198,198,136,230,141,161,142,162,143,163,240,164,165,
            165,66,98,67,99,68,100,241,199,69,101,201,233,215,232,222,200,254,235,
            203,203,202,234,144,137,147,138,148,139,149,205,140,140,70,102,71,103,
            72,104,73,105,180,237,181,236,183,204,184,239,206,206,74,106,75,107,
            76,108,77,109,78,110,79,111,185,243,188,242,189,211,190,245,134,134,
            212,244,150,213,151,214,152,176,153,135,182,182,247,216,157,167,158,
            169,159,170,166,171,174,174,80,112,81,113,82,114,83,115,84,116,85,
            117,218,250,172,249,209,251,177,219,248,248,208,220,179,217,178,221,
            175,186,187,187,191,191,86,118,87,119,88,120,89,121,221,154,178,255,
            253,155,179,207,156,156,90,122,0,0,0,0,0,0,0,0,0,0,0,0,142,145,146,0,
            0,0,0,0,0,0,0,0,0,158,0
        ])
    ]

    DOUBLE_BYTE_TABLES = [
        None,
        [
            193,225,192,224,7842,7843,195,227,7840,7841,194,226,7844,7845,7846,7847,
            7848,7849,7850,7851,7852,7853,258,259,7854,7855,7856,7857,7858,7859,
            7860,7861,7862,7863,66,98,67,99,68,100,272,273,69,101,201,233,200,232,
            7866,7867,7868,7869,7864,7865,202,234,7870,7871,7872,7873,7874,7875,
            7876,7877,7878,7879,70,102,71,103,72,104,73,105,205,237,204,236,7880,
            7881,296,297,7882,7883,74,106,75,107,76,108,77,109,78,110,79,111,211,
            243,210,242,7886,7887,213,245,7884,7885,212,244,7888,7889,7890,7891,
            7892,7893,7894,7895,7896,7897,416,417,7898,7899,7900,7901,7902,7903,
            7904,7905,7906,7907,80,112,81,113,82,114,83,115,84,116,85,117,218,250,
            217,249,7910,7911,360,361,7908,7909,431,432,7912,7913,7914,7915,7916,
            7917,7918,7919,7920,7921,86,118,87,119,88,120,89,121,221,253,7922,7923,
            7926,7927,7928,7929,7924,7925,90,122,8364,8353,402,8222,8230,8224,8225,
            710,8240,352,8249,338,381,8216,8217,8220,8221,8226,8211,8212,732,8482,
            353,8250,339,382,376
        ]
    ]

    def __init__(self):
        self.lookup_tables = {}
        self.charset_map = {
            self.CHARSET_VNIWIN: 1,
            self.CHARSET_UNICODE: 6
        }
        self.all_tables = [
            None, self.SINGLE_BYTE_TABLES[1], None, None, None, None, self.DOUBLE_BYTE_TABLES[1]
        ]
        self.fast_found_init()

    def fast_found_init(self):
        for i, table in enumerate(self.all_tables):
            if not table:
                continue
            lookup = {}
            for index, code in enumerate(table):
                if code != 0:
                    lookup[code & (0xFF if i == 1 else 0xFFFF)] = index
            self.lookup_tables[i] = lookup

    def to_string(self, data, from_charset):
        from_table_index = self.charset_map.get(from_charset)
        to_table_index = self.charset_map.get(self.CHARSET_UNICODE)

        if from_table_index is None or to_table_index is None:
            return data.decode('iso-8859-1')

        from_lookup = self.lookup_tables.get(from_table_index)
        to_table = self.all_tables[to_table_index]
        
        if from_lookup is None or to_table is None:
            return data.decode('iso-8859-1')

        output_codes = []
        for char_code in data:
            index = from_lookup.get(char_code)
            if index is not None:
                new_char_code = to_table[index] if index < len(to_table) else 0
                output_codes.append(new_char_code if new_char_code != 0 else char_code)
            else:
                output_codes.append(char_code)
        
        final_buffer = struct.pack(f'<{len(output_codes)}H', *output_codes)
        return final_buffer.decode('utf-16-le').rstrip('\x00')

g_vietnam_converter = VietnamCode()

LANGUAGE_TO_CHARSET = {
    # --- Chinese ---
    "CHINA U": "utf-8",
    "CHINA G": "gbk",
    # --- Chinese Fallback ---
    "CHINESE": "gbk",
    "GUANGDONG": "gbk",
    "MINNAN": "gbk",
    "CHINA": "gbk",
    "MANDARIN": "gbk",
    "CANTONESE": "gbk",
    "MP3": "gbk", # MP3 tags in these systems are often GBK
    
    # --- Taiwan/Hong Kong ---
    "TAIWAN B": "big5",
    "TAIWAN U": "utf-8",
    # --- Taiwan/Hong Kong fallback ---
    "TAIWAN": "big5",
    "HONGKONG": "big5",
    "BIG5": "big5",

    # --- Korean ---
    "KOREAN U": "utf-8", #utf8 for kumyoung and other
    "KOREAN E": "euc-kr", #euckr for another system
    # --- Korean fallback for old database ver ---
    "KOREA": "euc-kr",
    "KOREAN": "utf-8",

    # --- Russian (Windows-1251) ---
    "RUSSIA": "windows-1251",
    "RUSSIAN": "windows-1251",
    "Russian": "windows-1251",
    "UZBEK": "windows-1251",

    # --- Japanese ---
    "JAPAN U": "utf-8",
    "JAPAN S": "shift_jis",
    # --- Japanese fallback for old database ver. ---
    "JAPAN": "shift_jis",
    "Japan": "shift_jis",
    "JAPANESE": "shift_jis",

    # --- Thai (CP874) ---
    "THAI": "cp874",
    "THAILAND": "cp874",

    # --- Vietnamese midi ---
    "VIETNAM U": "utf-8",  # utf8 for modern midi
    "VIETNAM V": "iso-8859-1",  #iso-8859-1 for vni font
    "VIETNAM C": "cp1258",  #windows-1258 for california
    # --- Vietnamese fallback for old database ver ---
    "VIETNAM": "iso-8859-1", 
    "VIE": "iso-8859-1", 
    "VIETNAMESE": "iso-8859-1",
    "REMIX": "iso-8859-1",
    "CA SI": "iso-8859-1",
    "CALIFORNIA": "cp1258",
    "VIETNAM (CALIFORNIA)": "cp1258",
    
    # --- Latino songs ---
    "SPANISH": "cp1252",
    "PORTUGUESE": "cp1252",
    "PORTUGUES": "cp1252", 
    "ESPANA": "cp1252", 
    "ESPANOL": "cp1252", 
    "ITALY": "cp1252",
    "ITALIANO": "cp1252",
    
    # --- Standard / Western / OPM (CP1252) ---
    "ENGLISH": "cp1252",
    "TAGALOG": "cp1252",
    "FILIPINO": "cp1252",
    "PHILIPPINE": "cp1252",
    "INDONESIA": "cp1252",
    "MALAYSIA": "cp1252",
    "OTHER": "cp1252",
    "POP": "cp1252",
    "OPM": "cp1252",
    "NEW SONG": "cp1252",
    "GOSPEL": "cp1252",   # Added explicit entry for Gospel
    "REGIONAL": "cp1252"  # Added explicit entry for Regional
}

DEFAULT_CHARSET = "cp1252"

# Substring fallbacks for language labels that carry a suffix or a dialect name
# the exact table does not list (e.g. "THAI U", "KOREAN POP", "JAPAN ANIME").
# Order matters: UTF-8 "U" variants must win before the language prefix matches.
_CHARSET_SUBSTRINGS = (
    ("korean u", "utf-8"), ("china u", "utf-8"), ("japan u", "utf-8"),
    ("vietnam u", "utf-8"), ("taiwan u", "utf-8"), ("user midi", "utf-8"),
    ("chinese", "gbk"), ("china", "gbk"), ("mandarin", "gbk"),
    ("cantonese", "gbk"), ("guangdong", "gbk"), ("minnan", "gbk"),
    ("korea", "euc-kr"),
    ("japan", "shift_jis"),
    ("taiwan", "big5"), ("hongkong", "big5"),
    ("russia", "cp1251"), ("uzbek", "cp1251"),
    ("thai", "cp874"),
    ("vietnam", "iso-8859-1"),
)


def resolve_charset(lang_name):
    """Single source of truth for "which codepage is this language label?".

    Exact table first, then the substring rules, then DEFAULT_CHARSET.
    Used by both the song-database decoder (translate_text) and the MIDI
    lyric decoder (parsers.get_encoding_for_language) so the two can never
    disagree again.
    """
    key = (lang_name or "").upper().strip()
    if not key:
        return "iso-8859-1"          # VNI-WIN / legacy Vietnamese default
    if key in LANGUAGE_TO_CHARSET:
        return LANGUAGE_TO_CHARSET[key]
    lowered = key.lower()
    for tag, charset in _CHARSET_SUBSTRINGS:
        if tag in lowered:
            return charset
    return DEFAULT_CHARSET


def translate_text(data, lang_name):
    """
    Decodes bytes into string based on the language metadata.
    Strictly follows the mapping in LANGUAGE_TO_CHARSET.
    """
    # Normalize language name
    lang_key = lang_name.upper().strip()
    
    # Clean trailing null bytes
    end = len(data)
    while end > 0 and data[end - 1] == 0:
        end -= 1
    clean_data = data[:end]

    # Get target encoding, default to cp1252 for unknown/Western text
    charset = resolve_charset(lang_key)

    # Special handling for Vietnam VNI
    if charset == "VNI-WIN":
        return g_vietnam_converter.to_string(clean_data, g_vietnam_converter.CHARSET_VNIWIN)

    # Standard Decoding
    try:
        decoded = clean_data.decode(charset)
        # FIX: Normalize CP1258 specifically to combine separated accents
        if charset == "cp1258":
            return unicodedata.normalize('NFC', decoded)
        return decoded
    except UnicodeDecodeError:
        # Fallback 1: Try GBK 
        try:
            return clean_data.decode('gbk')
        except UnicodeDecodeError:
            # Fallback 2: ISO-8859-1
            return clean_data.decode('iso-8859-1', errors='ignore')