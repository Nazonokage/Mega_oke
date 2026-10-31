"""Console output that cannot crash on the peso sign.

Windows consoles default to a legacy codepage (cp437/cp1252) which cannot encode
U+20B1 (₱). Voucher messages contain "₱10/₱15", so a plain print() raised
UnicodeEncodeError *after* the credit had already been saved - the customer paid,
the balance was written, but the screen never updated and the crash dialog
appeared. Everything user-visible goes through safe_print().
"""
import sys


def safe_print(*args, **kwargs) -> None:
    """print(), but degrade unencodable characters instead of raising."""
    try:
        print(*args, **kwargs)
        return
    except UnicodeEncodeError:
        pass
    try:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        text = kwargs.get("sep", " ").join(str(arg) for arg in args)
        if kwargs.get("file") is not None:
            stream = kwargs["file"]
        else:
            stream = sys.stdout
        if stream is None:
            return
        stream.write(text.encode(encoding, "replace").decode(encoding, "replace") +
                     kwargs.get("end", "\n"))
    except Exception:
        # Console logging must never take the app down; the in-app logger still
        # receives the message.
        pass
