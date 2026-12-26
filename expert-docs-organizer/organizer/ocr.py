"""스캔 쪽 글자 읽기(OCR). 모두 PC 안에서만 처리한다."""
from __future__ import annotations

import os
import re
import shutil
import sys

from PIL import Image


class OcrUnavailable(RuntimeError):
    pass


class _WindowsOcr:
    """Windows에 내장된 OCR(한국어 언어 팩 필요, 한국어 Windows에는 기본 포함)."""

    name = "Windows 내장 OCR"

    def __init__(self) -> None:
        import winocr  # noqa: F401
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        self._lang = os.environ.get("ORGANIZER_OCR_LANG", "ko")  # 시험할 때만 다른 언어로 바꾼다
        if not OcrEngine.is_language_supported(Language(self._lang)):
            raise OcrUnavailable("Windows에 한국어 OCR 언어 팩이 없습니다.")
        self._winocr = winocr

    def read(self, image: Image.Image) -> str:
        result = self._winocr.recognize_pil_sync(image, self._lang)
        return "\n".join(line["text"] for line in result["lines"])


class _Tesseract:
    name = "Tesseract"

    def __init__(self, cmd: str = "") -> None:
        import pytesseract

        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        elif not shutil.which("tesseract"):
            default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
            if sys.platform == "win32" and os.path.exists(default):
                pytesseract.pytesseract.tesseract_cmd = default
            else:
                raise OcrUnavailable("Tesseract가 설치되어 있지 않습니다.")
        if "kor" not in pytesseract.get_languages(config=""):
            raise OcrUnavailable("Tesseract에 한국어(kor) 데이터가 없습니다.")
        self._t = pytesseract

    def read(self, image: Image.Image) -> str:
        text = self._t.image_to_string(image, lang="kor+eng", config="--psm 4")
        if len("".join(text.split())) < 200:
            # 글자가 적은 쪽(신분증·통장)은 띄엄띄엄 놓인 글자를 놓치기 쉬워 다른 방식으로 한 번 더 읽어 합친다
            text += "\n" + self._t.image_to_string(image, lang="kor+eng", config="--psm 11")
        return text


def make_engine(kind: str = "auto", tesseract_cmd: str = ""):
    """설정에 맞는 OCR 엔진을 만든다. 쓸 수 있는 엔진이 없으면 OcrUnavailable."""
    if kind == "none":
        raise OcrUnavailable("설정에서 OCR을 껐습니다.")
    order = {"auto": ["windows", "tesseract"], "windows": ["windows"], "tesseract": ["tesseract"]}.get(kind)
    if order is None:
        raise OcrUnavailable(f"알 수 없는 ocr_engine 값: {kind}")
    errors = []
    for k in order:
        if k == "windows" and sys.platform != "win32":
            continue
        try:
            return _WindowsOcr() if k == "windows" else _Tesseract(tesseract_cmd)
        except Exception as e:  # 설치 여부는 실행해 봐야 알 수 있다
            errors.append(f"{k}: {e}")
    raise OcrUnavailable(" / ".join(errors) or "쓸 수 있는 OCR 엔진이 없습니다.")


def _quality(text: str) -> int:
    """두 글자 이상 이어진 한글의 글자 수 — 제대로 읽혔는지의 어림값."""
    return sum(len(w) for w in re.findall(r"[가-힣]{2,}", text))


def read_best(engine, image: Image.Image) -> str:
    """글자를 읽는다. 옆으로 누웠거나 거의 안 읽히면 돌려서 다시 읽고 가장 잘 읽힌 것을 쓴다."""
    best = engine.read(image)
    angles: list[int] = []
    if _quality(best) < 10:
        angles = [90, 270, 180]
    elif image.width > image.height:
        angles = [90, 270]
    for angle in angles:
        text = engine.read(image.rotate(angle, expand=True))
        if _quality(text) > _quality(best) * 1.2:
            best = text
    return best
