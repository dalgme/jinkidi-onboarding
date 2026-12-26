"""실행 환경 점검: 한글·파워포인트·OCR·API가 이 PC에서 실제로 동작하는지 하나씩 돌려 본다."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import ocr as ocr_mod
from .config import Config

_FONTS = [
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]


def _ok(label: str, detail: str = "") -> bool:
    print(f"  [정상] {label}" + (f" — {detail}" if detail else ""))
    return True


def _bad(label: str, detail: str) -> bool:
    print(f"  [문제] {label} — {detail}")
    return False


def sample_image(text: str) -> Image.Image | None:
    font_path = next((f for f in _FONTS if Path(f).exists()), None)
    if not font_path:
        return None
    img = Image.new("RGB", (1000, 300), "white")
    ImageDraw.Draw(img).text((40, 100), text, font=ImageFont.truetype(font_path, 64), fill="black")
    return img


def run(cfg: Config) -> bool:
    results = []
    print("1) 폴더")
    results.append(_ok("원본 폴더", str(cfg.input)) if cfg.input.is_dir()
                   else _bad("원본 폴더", f"없음: {cfg.input}"))
    try:
        cfg.admin_dir.mkdir(parents=True, exist_ok=True)
        results.append(_ok("결과 폴더", str(cfg.output)))
    except OSError as e:
        results.append(_bad("결과 폴더", f"만들 수 없음: {e}"))

    print("2) 글자 읽기(OCR)")
    try:
        engine = ocr_mod.make_engine(cfg.ocr_engine, cfg.tesseract_cmd)
        img = sample_image("주민등록증 홍길동")
        if img is None:
            results.append(_ok(engine.name, "시험용 글꼴이 없어 읽기 시험은 생략"))
        else:
            read = "".join(engine.read(img).split())
            results.append(_ok(engine.name, f"읽은 글자: {read}") if "주민등록증" in read
                           else _bad(engine.name, f"시험 글자를 잘못 읽음: '{read}'"))
    except Exception as e:
        results.append(_bad("OCR", f"{e} → 스캔한 통장·신분증을 구분할 수 없습니다(README의 OCR 항목 참고)."))

    if sys.platform == "win32":
        from .convert import Converter

        conv = Converter()
        with tempfile.TemporaryDirectory() as td:
            print("3) 한글(HWP → PDF)")
            try:
                from pyhwpx import Hwp

                hwp = Hwp(new=True, visible=False)
                src = Path(td) / "test.hwp"
                hwp.insert_text("환경 점검")
                hwp.save_as(str(src))
                hwp.quit()
                conv.to_pdf(src, Path(td) / "hwp.pdf")
                results.append(_ok("한글", "HWP를 PDF로 바꿨습니다."))
            except Exception as e:
                results.append(_bad("한글", f"{type(e).__name__}: {e}"))
            print("4) 파워포인트(PPT → PDF)")
            try:
                import win32com.client

                app = win32com.client.DispatchEx("PowerPoint.Application")
                pres = app.Presentations.Add(0)
                pres.Slides.Add(1, 12)
                src = Path(td) / "test.pptx"
                pres.SaveAs(str(src))
                pres.Close()
                app.Quit()
                conv.to_pdf(src, Path(td) / "ppt.pdf")
                results.append(_ok("파워포인트", "PPT를 PDF로 바꿨습니다."))
            except Exception as e:
                results.append(_bad("파워포인트", f"{type(e).__name__}: {e}"))
        conv.close()
    else:
        print("3) 한글·파워포인트: Windows가 아니어서 점검을 생략합니다.")

    print("5) Claude API")
    if not cfg.api_enabled:
        print("  [생략] config.toml 에서 API를 껐습니다.")
    else:
        try:
            from .api import make_client

            model = make_client(cfg).models.retrieve(cfg.api_model)
            results.append(_ok("API", f"모델 확인: {model.id}"))
        except Exception as e:
            results.append(_bad("API", f"{type(e).__name__}: {e} → README의 'API 연결' 항목을 확인하세요."))
    good = all(results)
    print("\n모두 정상입니다." if good else "\n[문제]로 표시된 항목을 먼저 해결하세요.")
    return good
