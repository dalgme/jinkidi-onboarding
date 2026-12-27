"""용량이 큰 PDF를 줄인다(안 쓰는 글꼴 글자 덜기 + 그림 다시 압축). 글자와 쪽 구성은 그대로 둔다."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from .config import Config

# (해상도 dpi, JPEG 품질). 제한 아래로 내려갈 때까지 차례로 시도한다.
# 신분증·통장의 작은 글자가 읽히도록 110dpi 아래로는 내리지 않는다.
STEPS = [(150, 75), (130, 65), (110, 55)]


def _texts(path: Path) -> list[str]:
    with pymupdf.open(path) as doc:
        return [page.get_text() for page in doc]


def shrink_pdf(path: Path, limit: int) -> tuple[int, int] | None:
    """limit(바이트)보다 큰 PDF를 줄여 같은 이름으로 다시 저장한다.

    먼저 문서에 통째로 들어 있는 글꼴에서 쓰지 않는 글자를 덜어 내고, 그래도 크면 그림을 낮은 해상도로 다시 압축한다.
    줄였으면 (전, 후) 크기를 돌려주고, 손대지 않았으면 None. 줄여도 5% 미만이면 원래 파일을 둔다.
    """
    before = path.stat().st_size
    if limit <= 0 or before <= limit:
        return None
    tmp, best = path.with_name(path.stem + ".줄이는중.pdf"), path.with_name(path.stem + ".줄인것.pdf")
    best_size = before
    original_text = _texts(path)

    def attempt(fonts: bool, image_step: tuple[int, int] | None) -> bool:
        """한 가지 방법으로 줄여 본다. 글자가 달라지면 버린다. 가장 작은 결과를 best에 남긴다."""
        nonlocal best_size
        with pymupdf.open(path) as doc:  # 매번 원래 파일에서 다시 만든다(거듭 압축하면 화질이 더 나빠진다)
            if fonts:
                doc.subset_fonts()
            if image_step:
                doc.rewrite_images(dpi_threshold=image_step[0] + 1, dpi_target=image_step[0], quality=image_step[1])
            doc.save(tmp, garbage=4, deflate=True)
        if _texts(tmp) != original_text:
            return False
        if tmp.stat().st_size < best_size:
            tmp.replace(best)
            best_size = tmp.stat().st_size if tmp.exists() else best.stat().st_size
        return True

    try:
        try:
            fonts_ok = attempt(True, None)
        except Exception:  # 글꼴을 다루지 못하는 PDF면 글꼴은 그대로 둔다
            fonts_ok = False
        for step in STEPS:
            if best_size <= limit:
                break
            attempt(fonts_ok, step)
        if best_size > before * 0.95:
            return None
        best.replace(path)
        return before, best_size
    finally:
        tmp.unlink(missing_ok=True)
        best.unlink(missing_ok=True)


def mb(size: int) -> str:
    return f"{size / 1024 / 1024:.1f}MB"


def shrink_saved(cfg: Config) -> list[tuple[str, int, int]]:
    """결과 폴더에 이미 있는 PDF 가운데 제한보다 큰 것을 줄인다(이전 버전에서 저장한 파일 포함).

    한 번 시도한 파일은 크기가 바뀌지 않는 한 다시 시도하지 않는다.
    """
    limit = cfg.max_file_bytes
    if limit <= 0:
        return []
    state_path = cfg.admin_dir / "shrink.json"
    try:
        state: dict[str, list[int]] = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    done = []
    for pdf in sorted(cfg.output.glob("*/*.pdf")):
        if pdf.parent.name.startswith("_"):
            continue
        rel, size = pdf.relative_to(cfg.output).as_posix(), pdf.stat().st_size
        if size <= limit or state.get(rel) == [size, limit]:
            continue
        try:
            result = shrink_pdf(pdf, limit)
        except Exception as e:  # 손상된 PDF 하나가 전체를 멈추지 않게 한다
            print(f"  ! 용량을 줄이지 못함: {rel} ({e})")
            result = None
        if result:
            done.append((rel, *result))
        state[rel] = [pdf.stat().st_size, limit]
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return done
