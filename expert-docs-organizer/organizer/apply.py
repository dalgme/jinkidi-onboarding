"""계획서대로 결과 폴더에 저장한다. 원본은 읽기만 하고, 이미 있는 파일은 덮어쓰지 않는다."""
from __future__ import annotations

import csv
import re
import shutil
from datetime import datetime

import pymupdf
from openpyxl import Workbook
from openpyxl.styles import Font

from .analyze import cached_pdf, sha1_of
from .config import EDITABLE_EXTS, Config
from .convert import ConvertError, Converter
from .plan import SAVE_KINDS, Row, read_plan, text_to_pages
from .registry import Ledger, Registry, allot_name

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\s]')


def apply_plan(cfg: Config) -> None:
    rows = read_plan(cfg)
    registry, ledger = Registry(cfg), Ledger(cfg)
    todo: list[Row] = []
    problems: list[str] = []
    for n, r in enumerate(rows, 1):
        r.name = _BAD_CHARS.sub("", r.name)
        if r.action != "Y":
            continue
        if not r.name:
            problems.append(f"{n}번 줄: 처리가 Y인데 이름이 비어 있음 — 건너뜀")
        elif r.kind not in SAVE_KINDS:
            problems.append(f"{n}번 줄: 처리가 Y인데 문서종류가 '{cfg.label_of(r.kind)}' — 건너뜀")
        else:
            todo.append(r)

    ids = registry.assign([(r.name, r.tag) for r in todo])
    registry.save()
    converter = Converter()
    log: list[tuple[str, str, str, str]] = []
    saved = 0
    try:
        for r in todo:
            src = cfg.input / r.source
            pid = ids[(r.name, r.tag)]
            try:
                if not src.exists():
                    raise ValueError("원본 파일이 없음(이름이 바뀌었거나 옮겨짐) — 계획을 다시 만드세요")
                if sha1_of(src) != r.sha1:
                    raise ValueError("계획을 만든 뒤 원본이 바뀜 — 계획을 다시 만드세요")
                entry = ledger.entry(r.sha1, r.source)
                if r.pages in entry["saved"]:
                    continue  # 이미 저장한 쪽
                pdf = cached_pdf(cfg, r.sha1)
                if not pdf.exists():
                    converter.to_pdf(src, pdf)
                pages = text_to_pages(r.pages, r.total)
                folder = cfg.output / registry.folder_name(pid, r.name)
                folder.mkdir(parents=True, exist_ok=True)
                base = f"{pid}{cfg.separator}{r.name}{cfg.separator}{cfg.label_of(r.kind)}"
                target = folder / allot_name(folder, base, cfg.separator, set())
                with pymupdf.open(pdf) as doc, pymupdf.open() as out:
                    for i in pages:
                        out.insert_pdf(doc, from_page=i, to_page=i)
                    out.save(target, garbage=3, deflate=True)
                whole_file = len(pages) == r.total
                if cfg.keep_editable_original and whole_file and src.suffix.lower() in EDITABLE_EXTS:
                    shutil.copy2(src, target.with_suffix(src.suffix.lower()))
                rel_target = target.relative_to(cfg.output).as_posix()
                entry["saved"][r.pages] = rel_target
                log.append((r.source, r.pages, rel_target, "저장"))
                saved += 1
            except (ValueError, ConvertError, OSError, RuntimeError) as e:
                problems.append(f"{r.source} ({r.pages}쪽): {e}")
                log.append((r.source, r.pages, "", f"실패: {e}"))
    finally:
        converter.close()

    # 보류(N)가 남지 않은 원본은 '처리 끝'으로 표시해 다음 계획에서 빼 준다
    by_file: dict[str, list[Row]] = {}
    for r in rows:
        by_file.setdefault(r.sha1, []).append(r)
    for sha1, group in by_file.items():
        if not sha1:
            continue
        entry = ledger.entry(sha1, group[0].source)
        for r in group:
            if r.action == "X" and r.pages not in entry["excluded"]:
                entry["excluded"].append(r.pages)
        handled = set(entry["saved"]) | set(entry["excluded"])
        entry["done"] = all(r.action != "N" and (r.pages in handled or not r.pages) for r in group)
    ledger.save()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = cfg.admin_dir / f"적용기록-{stamp}.csv"
    with log_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["원본파일", "쪽", "저장 위치", "결과"])
        w.writerows(log)
    write_roster(cfg, registry)

    held = sum(1 for r in rows if r.action == "N")
    print(f"\n저장 {saved}건 · 보류 {held}줄 · 문제 {len(problems)}건")
    for p in problems:
        print(f"  ! {p}")
    print(f"명단: {cfg.output / '명단.xlsx'}\n기록: {log_path}")


def roster(cfg: Config, registry: Registry) -> list[dict]:
    """사람별 ID·폴더·서류 수·누락 서류."""
    out = []
    for p in sorted(registry.people, key=lambda x: x["number"]):
        folder = cfg.output / registry.folder_name(p["id"], p["name"])
        c = {k: len(list(folder.glob(f"*{cfg.separator}{cfg.label_of(k)}*.pdf"))) for k in SAVE_KINDS}
        missing = []
        if not c["resume"] and not c["profile"]:
            missing.append("이력서")
        if not c["bank"] and not c["id_bank"]:
            missing.append("통장사본")
        if not c["id"] and not c["id_bank"]:
            missing.append("신분증사본")
        out.append({"id": p["id"], "name": p["name"], "tag": p.get("tag", ""), "folder": folder.name,
                    "counts": c, "missing": missing})
    return out


def write_roster(cfg: Config, registry: Registry) -> None:
    """ID·이름·폴더·서류 보유 현황을 명단.xlsx 로 쓴다."""
    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    kinds = list(SAVE_KINDS)
    ws.append(["ID", "이름", "구분", "폴더", *[cfg.label_of(k) for k in kinds], "누락"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for p in roster(cfg, registry):
        ws.append([p["id"], p["name"], p["tag"], p["folder"], *[p["counts"][k] for k in kinds], ", ".join(p["missing"])])
    for col, w in zip("ABCDEFGHIJ", [8, 10, 8, 18, 8, 8, 9, 11, 14, 28]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    wb.save(cfg.output / "명단.xlsx")
