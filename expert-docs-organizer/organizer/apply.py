"""계획서대로 결과 폴더에 저장한다. 원본은 읽기만 하고, 이미 있는 파일은 덮어쓰지 않는다."""
from __future__ import annotations

import csv
import shutil
from datetime import datetime

import pymupdf
from openpyxl import Workbook
from openpyxl.styles import Font

from .analyze import cached_pdf, sha1_of
from .config import EDITABLE_EXTS, Config
from .convert import ConvertError, Converter
from .plan import CORE_KINDS, SAVE_KINDS, Row, count_saved, read_plan, target_names, text_to_pages
from .registry import Ledger, Registry, latest_version
from .shrink import mb, shrink_pdf, shrink_saved


def apply_plan(cfg: Config) -> None:
    rows = read_plan(cfg)
    registry, ledger = Registry(cfg), Ledger(cfg)
    todo: list[Row] = []
    problems: list[str] = []
    for n, r in enumerate(rows, 1):
        if r.action != "Y":
            continue
        if not r.name:
            problems.append(f"{n}번 줄: 처리가 Y인데 이름이 비어 있음 — 건너뜀")
        elif r.kind not in SAVE_KINDS:
            problems.append(f"{n}번 줄: 처리가 Y인데 문서종류가 '{r.doc_label(cfg)}' — 건너뜀")
        elif r.pages not in ledger.files.get(r.sha1, {}).get("saved", {}):  # 이미 저장한 쪽은 다시 저장하지 않는다
            todo.append(r)

    ids = registry.assign([(r.name, r.tag) for r in todo])
    registry.save()
    targets = target_names(cfg, registry, ids, todo)
    converter = Converter()
    log: list[tuple[str, str, str, str]] = []
    saved = shrunk = 0
    try:
        for r, name in zip(todo, targets, strict=True):
            src = cfg.input / r.source
            pid = ids[(r.name, r.tag)]
            try:
                if not src.exists():
                    raise ValueError("원본 파일이 없음(이름이 바뀌었거나 옮겨짐) — 계획을 다시 만드세요")
                if sha1_of(src) != r.sha1:
                    raise ValueError("계획을 만든 뒤 원본이 바뀜 — 계획을 다시 만드세요")
                entry = ledger.entry(r.sha1, r.source)
                pdf = cached_pdf(cfg, r.sha1)
                if not pdf.exists():
                    converter.to_pdf(src, pdf)
                pages = text_to_pages(r.pages, r.total)
                folder = cfg.output / registry.folder_name(pid, r.name)
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / name
                if target.exists():
                    raise ValueError(f"같은 이름의 파일이 이미 있음: {name} — 계획을 다시 만드세요")
                with pymupdf.open(pdf) as doc, pymupdf.open() as out:
                    for i in pages:
                        out.insert_pdf(doc, from_page=i, to_page=i)
                    out.save(target, garbage=3, deflate=True)
                result = "저장"
                reduced = shrink_pdf(target, cfg.max_file_bytes)
                if reduced:
                    shrunk += 1
                    result = f"저장(용량 줄임 {mb(reduced[0])} → {mb(reduced[1])})"
                if cfg.max_file_bytes and target.stat().st_size > cfg.max_file_bytes:
                    result += f" — 줄여도 {mb(target.stat().st_size)}로 제한보다 큼"
                whole_file = len(pages) == r.total
                if cfg.keep_editable_original and whole_file and src.suffix.lower() in EDITABLE_EXTS:
                    shutil.copy2(src, target.with_suffix(src.suffix.lower()))
                rel_target = target.relative_to(cfg.output).as_posix()
                entry["saved"][r.pages] = rel_target
                entry.setdefault("dates", {})[r.pages] = r.date
                log.append((r.source, r.pages, rel_target, result))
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

    # 이전에 저장해 둔 파일 가운데 제한보다 큰 것도 줄인다
    for rel, before, after in shrink_saved(cfg):
        shrunk += 1
        log.append(("", "", rel, f"용량 줄임 {mb(before)} → {mb(after)}"))

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = cfg.admin_dir / f"적용기록-{stamp}.csv"
    with log_path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["원본파일", "쪽", "저장 위치", "결과"])
        w.writerows(log)
    write_roster(cfg, registry)

    held = sum(1 for r in rows if r.action == "N")
    print(f"\n저장 {saved}건 · 용량 줄임 {shrunk}건 · 보류 {held}줄 · 문제 {len(problems)}건")
    for p in problems:
        print(f"  ! {p}")
    for _, _, rel, result in log:
        if "제한보다 큼" in result:
            print(f"  ! {rel}: {result.split(' — ')[-1]}")
    print(f"명단: {cfg.output / '명단.xlsx'}\n기록: {log_path}")


def roster(cfg: Config, registry: Registry) -> list[dict]:
    """사람별 ID·폴더·서류 수·누락 서류·최신 이력서."""
    info = Ledger(cfg).saved_info()
    out = []
    for p in sorted(registry.people, key=lambda x: x["number"]):
        folder = cfg.output / registry.folder_name(p["id"], p["name"])
        c = count_saved(cfg, folder)
        missing = []
        if not c["resume"] and not c["profile"]:
            missing.append("이력서")
        if not c["bank"] and not c["id_bank"]:
            missing.append("통장사본")
        if not c["id"] and not c["id_bank"]:
            missing.append("신분증사본")
        latest = latest_version(cfg, folder, "resume", info) if folder.exists() else None
        others = sorted(f.stem.split(cfg.separator, 2)[-1] for f in folder.glob("*.pdf")
                        if not any(f"{cfg.separator}{cfg.label_of(k)}" in f.stem for k in CORE_KINDS)) if folder.exists() else []
        out.append({"id": p["id"], "name": p["name"], "tag": p.get("tag", ""), "folder": folder.name,
                    "counts": c, "missing": missing, "latest_resume": latest.name if latest else "", "others": others})
    return out


def write_roster(cfg: Config, registry: Registry) -> None:
    """ID·이름·폴더·서류 보유 현황을 명단.xlsx 로 쓴다."""
    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    ws.append(["ID", "이름", "구분", "폴더", *[cfg.label_of(k) for k in CORE_KINDS], "그 밖의 서류", "누락", "최신 이력서(분석 기준)"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for p in roster(cfg, registry):
        ws.append([p["id"], p["name"], p["tag"], p["folder"], *[p["counts"][k] for k in CORE_KINDS],
                   ", ".join(p["others"]), ", ".join(p["missing"]), p["latest_resume"]])
    for col, w in zip("ABCDEFGHIJKL", [8, 10, 8, 18, 8, 8, 9, 11, 14, 30, 28, 34]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    wb.save(cfg.output / "명단.xlsx")
