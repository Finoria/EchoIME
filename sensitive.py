"""Local sensitivity markers. Imported content is normalized only for detection."""

import re
import unicodedata

COMMON = (
    r"验证码|动态码|校验码|授权码|密码|口令|密钥|账号|帐号|身份证|银行卡|信用卡|安全码|助记词|恢复码"
    r"|password|passcode|api[_ -]?key|access[_ -]?token|private[_ -]?key"
)
LABELS = COMMON + r"|token|secret|\botp\b|\bpin\b"
INPUT = re.compile(
    COMMON
    + r"|(?:token|secret|otp|pin)\s*[:：=]|bearer\s+\S+|\d{6}|[\w.+-]+@[\w.-]+\.\w+",
    re.IGNORECASE,
)
DOCUMENT = re.compile(
    LABELS + r"|bearer\s+\S+|\d{6}|@|[A-Za-z0-9_-]{28,}", re.IGNORECASE
)
MESSAGE = re.compile(DOCUMENT.pattern + r"|电话|https?://", re.IGNORECASE)
EMPTY_LABEL = re.compile(
    rf"(?:{LABELS})\s*[:=]\s*$|^\s*(?:{LABELS})\s*$", re.IGNORECASE
)
INVISIBLE = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff*")


def detection_text(text):
    return unicodedata.normalize("NFKC", text).translate(INVISIBLE)
