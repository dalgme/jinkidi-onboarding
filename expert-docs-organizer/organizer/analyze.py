"""원본 파일 하나를 읽어 쪽별 글자·문서 종류·사람 이름을 판단한다."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pymupdf
from PIL import Image

from . import ocr as ocr_mod
from .classify import Page, Segment, compact, hints_from_path, other_hint_from_path, segment_pages
from .config import Config
from .convert import Converter
from .names import candidates_from_string, name_from_content
from .rrn import find_rrn

CACHE_VERSION = 1


@dataclass
class FileAnalysis:
    rel: str
    sha1: str
    ext: str
    n_pages: int = 0
    pages: list[Page] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    name: str = ""
    name_conf: str = ""  # 확실 / 보통 / 낮음
    name_why: str = ""
    doc_date: str = ""  # 문서일자(YYYY-MM-DD): 파일명의 날짜, 없으면 파일 수정일
    date_why: str = ""
    blocking: list[str] = field(default_factory=list)  # 사람이 정해 줘야 하는 문제
    soft: list[str] = field(default_factory=list)  # 확인만 하면 되는 문제
    error: str = ""

    def text_of(self, seg: Segment) -> str:
        by_index = {p.index: p for p in self.pages}
        return "\n".join(by_index[i].text for i in seg.pages if i in by_index)


def sha1_of(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_DATE_PATTERNS = [
    re.compile(r"(?<!\d)(20[0-4]\d)[.\-_/년 ]{0,2}(0[1-9]|1[0-2])[.\-_/월 ]{0,2}(0[1-9]|[12]\d|3[01])(?!\d)"),  # 2024-03-15
    re.compile(r"(?<!\d)([0-4]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"),  # 240315
    re.compile(r"(?<!\d)(20[0-4]\d)[.\-_/년 ]{0,2}(0?[1-9]|1[0-2])(?:월|(?!\d))"),  # 2024.03 / 2024년 3월
    re.compile(r"(?<!\d)(20[0-4]\d)(?!\d)"),  # 2024
]


def date_from_name(name: str) -> str:
    """파일명에 적힌 날짜(YYYY-MM-DD). 없거나 말이 안 되는 날짜면 빈 문자열."""
    for pattern in _DATE_PATTERNS:
        m = pattern.search(name)
        if not m:
            continue
        year = int(m.group(1))
        year = year + 2000 if year < 100 else year
        month = int(m.group(2)) if m.lastindex >= 2 else 1
        day = int(m.group(3)) if m.lastindex >= 3 else 1
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if date(2000, 1, 1) <= found <= date.today():
            return found.isoformat()
    return ""


def read_pages(pdf: Path, engine, dpi: int) -> tuple[list[Page], int, bool]:
    """PDF의 쪽별 글자를 읽는다. (내용 있는 쪽들, 전체 쪽수, OCR이 필요했는데 못 쓴 쪽이 있는지)"""
    pages: list[Page] = []
    missed_ocr = False
    with pymupdf.open(pdf) as doc:
        total = doc.page_count
        for i, page in enumerate(doc):
            layer = page.get_text("text")
            n = len(compact(layer))
            has_image = bool(page.get_images(full=True))
            if n == 0 and not has_image and not page.get_drawings():
                continue  # 빈 쪽
            text, scanned = layer, n < 30  # 글자층이 거의 없으면 스캔 쪽
            if scanned or (n < 200 and has_image):  # 제목만 있고 사본 그림을 붙인 쪽도 그림 속 글자를 읽는다
                if engine is None:
                    missed_ocr = True
                else:
                    pix = page.get_pixmap(dpi=dpi)
                    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    text = layer + "\n" + ocr_mod.read_best(engine, image)
            pages.append(Page(index=i, text=text, scanned=scanned))
    return pages, total, missed_ocr


def cached_pdf(cfg: Config, sha1: str) -> Path:
    return cfg.cache_dir / f"{sha1}.pdf"


def analyze_file(cfg: Config, src: Path, converter: Converter, engine) -> FileAnalysis:
    rel = src.relative_to(cfg.input).as_posix()
    fa = FileAnalysis(rel=rel, sha1=sha1_of(src), ext=src.suffix.lower())
    fa.doc_date, fa.date_why = date_from_name(src.stem), "파일명의 날짜"
    if not fa.doc_date:
        fa.doc_date, fa.date_why = date.fromtimestamp(src.stat().st_mtime).isoformat(), "파일 수정일"
    pdf = cached_pdf(cfg, fa.sha1)
    text_cache = cfg.cache_dir / f"{fa.sha1}.json"
    try:
        if not pdf.exists():
            converter.to_pdf(src, pdf)
        cached = json.loads(text_cache.read_text(encoding="utf-8")) if text_cache.exists() else None
        if cached and cached.get("version") == CACHE_VERSION and not (cached["missed_ocr"] and engine):
            fa.pages = [Page(**p) for p in cached["pages"]]
            fa.n_pages, missed_ocr = cached["total"], cached["missed_ocr"]
        else:
            fa.pages, fa.n_pages, missed_ocr = read_pages(pdf, engine, cfg.ocr_dpi)
            text_cache.write_text(json.dumps({
                "version": CACHE_VERSION, "total": fa.n_pages, "missed_ocr": missed_ocr,
                "pages": [{"index": p.index, "text": p.text, "scanned": p.scanned} for p in fa.pages],
            }, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # 한 파일의 실패가 전체를 멈추지 않게 한다
        fa.error = f"PDF로 바꾸거나 읽는 데 실패: {e}"
        fa.blocking.append(fa.error)
        return fa
    if not fa.pages:
        fa.error = "내용이 없는 파일"
        fa.blocking.append(fa.error)
        return fa
    if missed_ocr:
        fa.soft.append("OCR을 쓸 수 없어 스캔 쪽을 읽지 못함")
    parts = Path(rel).parts
    parents = list(reversed(parts[:-1]))[:3]
    hints = hints_from_path(Path(rel).stem, parents)
    fa.segments = segment_pages(fa.pages, hints, fa.ext, other_hint_from_path(Path(rel).stem, parents))
    _decide_name(fa, Path(rel).stem, parents)
    return fa


def _decide_name(fa: FileAnalysis, stem: str, parents: list[str]) -> None:
    file_cands = candidates_from_string(stem, "파일명")
    folder_cands = next((c for c in (candidates_from_string(d, "폴더명") for d in parents) if c), [])
    path_cands = file_cands or folder_cands
    if file_cands and folder_cands and folder_cands[0].score > file_cands[0].score:
        path_cands = folder_cands  # 파일명의 후보가 약하면 폴더명을 믿는다
    strong, weak = [], []  # 본문에서 찾은 이름: 글자층 / OCR
    by_index = {p.index: p for p in fa.pages}
    for seg in fa.segments:
        kind = {"resume": "doc", "profile": "doc", "other": "doc", "bank": "bank", "id": "id", "id_bank": "bank"}.get(seg.kind)
        if kind is None:
            continue
        found = name_from_content(fa.text_of(seg), kind)
        if found:
            scanned = any(by_index[i].scanned for i in seg.pages)
            (weak if scanned else strong).append(found)
    whole = compact("\n".join(p.text for p in fa.pages))

    if path_cands:
        names = [c.name for c in path_cands]
        src = path_cands[0].source
        match = next((n for n in strong + weak if n in names), None)
        if match:
            fa.name, fa.name_conf, fa.name_why = match, "확실", f"{src}과 본문이 일치"
            return
        top = [c for c in path_cands if c.score == path_cands[0].score]
        if len(top) > 1:
            in_text = [c for c in top if c.name in whole]
            in_folder = [c for c in top if c.name in [f.name for f in folder_cands]]
            pick = in_text if len(in_text) == 1 else in_folder if len(in_folder) == 1 else None
            if pick is None:
                fa.name, fa.name_conf = top[0].name, "낮음"
                fa.name_why = f"{src}에 이름 후보가 여러 개"
                fa.blocking.append("이름 후보가 여러 개: " + ", ".join(c.name for c in top))
                return
            top = pick
        cand = top[0]
        fa.name, fa.name_why = cand.name, src
        if cand.name in whole:
            fa.name_conf, fa.name_why = "확실", f"{src}, 본문에도 있음"
        else:
            fa.name_conf = "보통" if cand.score >= 3 else "낮음"
        if strong and strong[0] != cand.name:
            fa.blocking.append(f"이름 불일치({src}: {cand.name} / 본문: {strong[0]})")
        elif fa.name_conf == "낮음":
            fa.soft.append("이름 확인 필요")
        return
    if strong:
        fa.name, fa.name_conf, fa.name_why = strong[0], "보통", "본문의 성명 칸"
        if len(set(strong)) > 1:
            fa.blocking.append("본문에서 찾은 이름이 여러 개: " + ", ".join(sorted(set(strong))))
    elif weak:
        fa.name, fa.name_conf, fa.name_why = weak[0], "낮음", "스캔 본문(OCR)"
        fa.soft.append("OCR로 읽은 이름 — 확인 필요")
    else:
        fa.blocking.append("이름을 찾지 못함")


def rrn_count(fa: FileAnalysis, seg: Segment) -> int:
    return len(find_rrn(fa.text_of(seg)))
