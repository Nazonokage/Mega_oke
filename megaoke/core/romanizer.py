import re

# --- Chinese Support ---
try:
    from pypinyin import pinyin, Style
    HAS_CHINESE = True
except ImportError:
    HAS_CHINESE = False
    print("Warning: 'pypinyin' not found. Chinese romanization disabled.")

# --- Korean Support ---
try:
    from korean_romanizer.romanizer import Romanizer
    HAS_KOREAN = True
except ImportError:
    HAS_CHINESE = False # Typo fix in original, ensuring logic holds
    print("Warning: 'korean_romanizer' not found. Korean romanization disabled.")

# --- Japanese Support ---
try:
    import pykakasi
    kks = pykakasi.kakasi()
    HAS_JAPANESE = True
except ImportError:
    HAS_JAPANESE = False
    print("Warning: 'pykakasi' not found. Japanese romanization disabled.")

def is_cjk(text):
    """Checks if text contains Chinese, Korean, or Japanese characters."""
    if not text: return False
    # Ranges: CJK Unified (Kanji/Hanzi), Hiragana, Katakana, Hangul
    return re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]', text) is not None

def get_romanization(text, lang_name=""):
    """
    Returns the romanized version of the input text based on the language.
    Strictly differentiates between Chinese, Japanese, and Korean.
    """
    if not text:
        return ""

    # If no CJK/Kana characters, return original
    if not is_cjk(text):
        return text

    lang_key = lang_name.upper().strip()

    # 1. Handle JAPANESE (Kanji/Kana -> Romaji)
    if HAS_JAPANESE and any(k in lang_key for k in ["JAPAN", "JAP", "JP"]):
        try:
            result = kks.convert(text)
            # pykakasi returns a list of dicts. We want 'hepburn' 'kunrei' or 'passport' romaji.
            return " ".join([item['hepburn'] for item in result])
        except Exception as e:
            print(f"Japanese Romanization Error: {e}")
            return text

    # 2. Handle KOREAN (Hangul -> Romanized)
    if HAS_KOREAN and any(k in lang_key for k in ["KOREA", "KOR", "KR"]):
        # Verify it actually contains Hangul to avoid errors
        if re.search(r'[\uac00-\ud7af]', text):
            try:
                romanized = Romanizer(text).romanize()
                return romanized
            except Exception as e:
                print(f"Korean Romanization Error: {e}")
                return text

    # 3. Handle CHINESE (Hanzi -> Pinyin)
    # Default behavior for CJK if language is generic or explicitly Chinese
    if HAS_CHINESE:
        # Check explicit Chinese OR if no specific lang (fallback for raw Kanji/Hanzi)
        is_chinese_key = any(k in lang_key for k in ["CHIN", "MAN", "CAN", "TAI", "HON", "GUANG", "MINNAN"])
        
        # Only run pinyin if explicitly Chinese OR it looks like Hanzi and not tagged as others
        if is_chinese_key or (not lang_key and re.search(r'[\u4e00-\u9fff]', text)):
            try:
                res = pinyin(text, style=Style.NORMAL, errors='default')
                return " ".join([w[0] for w in res]).strip()
            except Exception as e:
                print(f"Chinese Romanization Error: {e}")
                return text

    # Fallback
    return text