"""주민등록번호·외국인등록번호 검출과 가림."""
from __future__ import annotations

import re

# 생년월일 6자리 + (구분기호) + 성별 1자리 + 6자리. OCR에서 끼어드는 공백도 허용.
# 검증번호는 따지지 않는다(2020년 10월 이후 발급분과 OCR 오독은 검증번호가 맞지 않는다).
_RRN = re.compile(
    r"(?<!\d)(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])"
    r"\s*[-–—‐~.·]?\s*"
    r"([1-8])(\d{6})(?!\d)"
)


def find_rrn(text: str) -> list[str]:
    """텍스트에서 주민번호 형태를 모두 찾는다."""
    return [m.group(0) for m in _RRN.finditer(text or "")]


def mask_rrn(text: str) -> tuple[str, int]:
    """주민번호 뒤 7자리를 가린 텍스트와 가린 건수를 돌려준다."""
    return _RRN.subn(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}-*******", text or "")
