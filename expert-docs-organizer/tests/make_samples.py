"""가짜 사람·가짜 번호로 시험용 원본 폴더를 만든다. 사용: python tests/make_samples.py <폴더>"""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

FONT = next(p for p in [
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
] if Path(p).exists())


def text_pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for body in pages:
        page = doc.new_page()
        page.insert_font(fontname="kr", fontfile=FONT)
        page.insert_textbox(pymupdf.Rect(50, 50, 545, 790), body, fontname="kr", fontsize=11)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


def scan(lines: list[str], size=(1240, 1754), rotate=0) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 44)
    y = 200
    for line in lines:
        d.text((120, y), line, font=font, fill="black")
        y += 90 if line else 60
    return img.rotate(rotate, expand=True) if rotate else img


def image_pdf(path: Path, images: list[Image.Image]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(path, save_all=True, append_images=images[1:], resolution=150)


def resume(name: str, rrn: str = "") -> list[str]:
    p1 = (f"이 력 서\n\n성 명  {name}\n생년월일  1980. 01. 01\n"
          + (f"주민등록번호  {rrn}\n" if rrn else "")
          + "연락처  010-0000-0000\n\n학력\n1998.03 ~ 2002.02  가나대학교 신문방송학과 졸업(학사)\n"
            "2002.03 ~ 2004.02  가나대학교 대학원 언론학 석사\n\n경력\n2004.03 ~ 2010.12  다라방송 아나운서\n"
            "2011.01 ~ 현재  마바스피치 대표")
    p2 = "주요 강의\n2015  공공기관 스피치 교육\n2018  기업 임원 발표 코칭\n2021  대학 특강 다수\n\n위 내용은 사실과 다름없습니다."
    return [p1, p2]


def ID(name: str, rrn: str) -> list[str]:
    return ["주민등록증", "", f"{name} (가짜)", rrn, "서울특별시 가나구 다라로 1", "", "2015. 01. 01", "서울특별시 가나구청장"]


def BANK(name: str) -> list[str]:
    return ["통장사본", "", "가나은행", f"예금주  {name}", "계좌번호  000-000-000000", "예금종류  보통예금"]


def build(root: Path) -> None:
    # 1) 사람 폴더 안에 서류가 따로따로
    text_pdf(root / "홍길동" / "이력서.pdf", resume("홍길동", "800101-1234568"))
    image_pdf(root / "홍길동" / "통장.pdf", [scan(BANK("홍길동"))])
    scan(ID("홍길동", "800101-1234568")).save(root / "홍길동" / "신분증.jpg")
    # 2) 한 파일에 이력서 + 신분증 + 통장
    doc = pymupdf.open()
    tmp = root / "_tmp.pdf"
    text_pdf(tmp, resume("김영희"))
    doc.insert_pdf(pymupdf.open(tmp))
    for img in (scan(ID("김영희", "850505-2234567")), scan(BANK("김영희"))):
        p = root / "_tmp_img.pdf"
        image_pdf(p, [img])
        doc.insert_pdf(pymupdf.open(p))
        p.unlink()
    doc.save(root / "김영희_제출서류(통합).pdf")
    tmp.unlink()
    # 3) 이력서와 프로필이 둘 다 있는 아나운서
    text_pdf(root / "박지민 이력서.pdf", resume("박지민"))
    text_pdf(root / "아나운서 박지민 프로필.pdf",
             ["PROFILE\n\n아나운서 박지민\n\n2012 다라방송 공채 아나운서\n2015 뉴스 진행\n2019 기업 행사 사회 다수\n2022 지역 축제 MC"])
    # 4) 신분증과 통장이 한 쪽에
    image_pdf(root / "이철수 신분증 통장.pdf", [scan(ID("이철수", "790303-1234567") + [""] + BANK("이철수"))])
    # 5) 스캔한 이력서(옆으로 누운 쪽)
    image_pdf(root / "스캔" / "최민수.pdf", [scan(resume("최민수")[0].split("\n"), rotate=90)])
    # 6) 종류별 폴더에 이름만 있는 파일
    image_pdf(root / "통장사본" / "정우성.pdf", [scan(BANK("정우성"))])
    # 7) 정리 대상이 아닌 문서
    text_pdf(root / "기타" / "개인정보 수집 이용 동의서.pdf", ["개인정보 수집·이용 동의서\n\n본인은 개인정보 수집에 동의합니다."])
    # 8) 이름 단서가 전혀 없는 스캔
    image_pdf(root / "scan0001.pdf", [scan(["가나다라 마바사", "아무 단서 없는 문서"])])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
    print("샘플 생성 완료:", sys.argv[1])
