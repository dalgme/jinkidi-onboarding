"""사람별 이력서·프로필에서 이력 정보를 뽑아 엑셀로 모은다."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from . import ocr as ocr_mod
from .analyze import read_pages
from .api import ApiFailure, ApiStop, call_json, make_client
from .config import Config
from .plan import text_to_pages
from .registry import VERSIONED, Ledger, Registry, latest_version
from .rrn import find_rrn, mask_rrn

SCHEMA_VERSION = 1


def _arr(item: dict) -> dict:
    return {"type": "array", "items": item}


def _obj(**props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_S = {"type": "string"}
SCHEMA = _obj(
    name=_S, birth_year=_S, affiliation=_S, position=_S, specialties=_arr(_S),
    education=_arr(_obj(period=_S, school=_S, major=_S, degree=_S)),
    career=_arr(_obj(period=_S, organization=_S, role=_S, description=_S)),
    highlights=_arr(_S), certifications=_arr(_S), awards=_arr(_S), publications=_arr(_S),
    phone=_S, email=_S, notes=_S,
)

SYSTEM = """전문가(강사·아나운서·진행자 등)의 이력서와 프로필에서 이력 정보를 뽑아 정리합니다. \
결과는 여러 사람의 이력을 한 표로 모아 섭외·검토 담당자가 비교해 보는 데 쓰입니다.

문서에 적힌 내용만 옮깁니다. 문서에 없는 항목은 빈 문자열이나 빈 목록으로 두고, 추측해서 채우지 않습니다. \
기관명·학교명·직함은 문서의 표기를 그대로 씁니다.

- name: 한글 이름
- birth_year: 태어난 해 네 자리(문서에 있을 때만)
- affiliation, position: 현재 소속과 직위
- specialties: 전문 분야·강의 주제
- education: 학력. period는 문서에 적힌 기간(예: 2001.03~2005.02), degree는 학사·석사·박사·수료 등
- career: 직장·직책 경력. description에는 담당 업무를 짧게
- highlights: 경력 표에 넣기 어려운 주요 활동(방송 출연·진행, 행사 사회, 강의·강연, 프로젝트, 위원 활동 등)을 한 줄에 하나씩
- certifications, awards, publications: 자격증, 수상, 저서·논문
- phone, email: 문서에 적힌 연락처
- notes: 위 항목에 담지 못했지만 담당자가 알아야 할 점, 또는 문서끼리 서로 다른 내용

학력·경력·주요 활동은 문서에 적힌 순서를 따릅니다. 이력서와 프로필이 함께 주어지면 합쳐서 한 번만 적습니다. \
주어지는 문서는 그 사람의 여러 판 가운데 가장 최신본입니다.

입력은 PDF에서 자동으로 뽑은 글자라 표의 칸 순서가 섞이거나 줄이 끊겨 있을 수 있으니 문맥으로 바로잡아 읽습니다. \
'-*******'는 주민등록번호를 가린 자리이므로 무시합니다."""


def _pdf_text(cfg: Config, pdf: Path, info: dict[str, dict], engine) -> str:
    """저장한 PDF의 글자. 계획 때 읽어 둔 기록이 있으면 그것을 쓴다(용량을 줄인 스캔본을 다시 OCR하지 않는다)."""
    meta = info.get(pdf.relative_to(cfg.output).as_posix())
    cache = cfg.cache_dir / f"{meta['sha1']}.json" if meta else None
    if cache and cache.exists():
        data = json.loads(cache.read_text(encoding="utf-8"))
        by_index = {p["index"]: p["text"] for p in data["pages"]}
        try:
            wanted = text_to_pages(meta["pages"], data["total"])
            return "\n".join(by_index.get(i, "") for i in wanted).strip()
        except (ValueError, KeyError):
            pass
    pages, _, _ = read_pages(pdf, engine, cfg.ocr_dpi)
    return "\n".join(p.text for p in pages).strip()


def _person_text(cfg: Config, folder: Path, info: dict[str, dict], engine) -> tuple[str, list[str], int, dict[str, int]]:
    """사람 폴더의 최신 이력서·최신 프로필 글자(주민번호 가림), 출처 파일명, 가린 주민번호 수, 종류별 버전 수."""
    parts, sources, masked_total, versions = [], [], 0, {}
    for kind in VERSIONED:
        label = cfg.label_of(kind)
        versions[label] = len(list(folder.glob(f"*{cfg.separator}{label}*.pdf")))
        pdf = latest_version(cfg, folder, kind, info)
        if pdf is None:
            continue
        text = _pdf_text(cfg, pdf, info, engine)
        if not text:
            continue
        text, masked = mask_rrn(text)
        if find_rrn(text):  # 가린 뒤에도 남아 있으면 보내지 않는다
            raise RuntimeError(f"주민번호를 가리지 못했습니다: {pdf.name}")
        masked_total += masked
        parts.append(f'<문서 종류="{label}" 파일="{pdf.name}">\n{text}\n</문서>')
        sources.append(pdf.name)
    return "\n\n".join(parts), sources, masked_total, versions


def extract_all(cfg: Config, force: bool = False, only: str = "") -> None:
    registry = Registry(cfg)
    if not registry.people:
        raise SystemExit("명부가 비어 있습니다. 먼저 계획을 만들고 실행하세요.")
    if not cfg.api_enabled:
        raise SystemExit("config.toml 의 [api] enabled 가 false 입니다.")
    out_dir = cfg.admin_dir / "extract"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        engine = ocr_mod.make_engine(cfg.ocr_engine, cfg.tesseract_cmd)
    except ocr_mod.OcrUnavailable:
        engine = None
    client = None
    info = Ledger(cfg).saved_info()
    done = skipped = failed = rrn_people = 0
    people = [p for p in sorted(registry.people, key=lambda x: x["number"]) if not only or p["id"] == only]
    for p in people:
        folder = cfg.output / registry.folder_name(p["id"], p["name"])
        cache = out_dir / f"{p['id']}.json"
        if not folder.exists():
            continue
        text, sources, masked, versions = _person_text(cfg, folder, info, engine)
        if not text:
            continue
        digest = hashlib.sha1(f"{SCHEMA_VERSION}|{cfg.api_model}|{text}".encode()).hexdigest()
        if cache.exists() and not force and json.loads(cache.read_text(encoding="utf-8")).get("digest") == digest:
            skipped += 1
            continue
        if masked:
            rrn_people += 1
            print(f"  {p['id']} {p['name']}: 주민번호 {masked}건을 가리고 보냅니다.")
        client = client or make_client(cfg)
        try:
            data = call_json(client, cfg, SYSTEM, text, SCHEMA)
        except ApiStop as e:
            raise SystemExit(f"중단: {e}") from None
        except ApiFailure as e:
            failed += 1
            print(f"  ! {p['id']} {p['name']}: {e}")
            continue
        record = {"id": p["id"], "name": p["name"], "digest": digest, "sources": sources,
                  "rrn_masked": masked, "versions": versions, "model": cfg.api_model,
                  "extracted_at": datetime.now().isoformat(timespec="seconds"), "data": data}
        cache.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        if cfg.write_person_txt:
            (folder / f"{folder.name}{cfg.separator}이력정보.txt").write_text(to_text(record), encoding="utf-8")
        done += 1
        print(f"  {p['id']} {p['name']}: 추출 완료")
    path = write_summary(cfg, out_dir)
    print(f"\n추출 {done}명 · 변경 없어 건너뜀 {skipped}명 · 실패 {failed}명 · 주민번호 가림 {rrn_people}명")
    print(f"취합 파일: {path}")


def _edu_line(e: dict) -> str:
    return " ".join(x for x in (e["period"], e["school"], e["major"], e["degree"]) if x)


def _career_line(c: dict) -> str:
    head = " ".join(x for x in (c["period"], c["organization"], c["role"]) if x)
    return f"{head} — {c['description']}" if c["description"] else head


def to_text(record: dict) -> str:
    d = record["data"]
    lines = [f"[{record['id']}] {d['name'] or record['name']}"]
    for label, value in (("출생", d["birth_year"]), ("소속", d["affiliation"]), ("직위", d["position"]),
                         ("전문분야", ", ".join(d["specialties"])), ("전화", d["phone"]), ("이메일", d["email"])):
        if value:
            lines.append(f"{label}: {value}")
    for title, items in (("학력", [_edu_line(e) for e in d["education"]]),
                         ("경력", [_career_line(c) for c in d["career"]]),
                         ("주요 이력", d["highlights"]), ("자격증", d["certifications"]),
                         ("수상", d["awards"]), ("저서·논문", d["publications"])):
        if items:
            lines += ["", f"■ {title}", *[f"- {x}" for x in items]]
    if d["notes"]:
        lines += ["", f"■ 비고\n{d['notes']}"]
    lines += ["", f"(출처: {', '.join(record['sources'])} · 추출 {record['extracted_at']})"]
    return "\n".join(lines) + "\n"


def write_summary(cfg: Config, out_dir: Path) -> Path:
    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out_dir.glob("*.json"))]
    wb = Workbook()
    ws = wb.active
    ws.title = "요약"
    ws.append(["ID", "이름", "출생", "소속", "직위", "전문분야", "학력", "경력", "주요 이력", "자격증", "수상",
               "저서·논문", "전화", "이메일", "비고", "주민번호 가림", "분석에 쓴 파일(최신본)", "보유 버전", "추출 일시"])
    edu = wb.create_sheet("학력")
    edu.append(["ID", "이름", "기간", "학교", "전공", "학위"])
    car = wb.create_sheet("경력")
    car.append(["ID", "이름", "기간", "기관", "직위·역할", "내용"])
    hl = wb.create_sheet("주요 이력")
    hl.append(["ID", "이름", "내용"])
    for r in records:
        d, pid, name = r["data"], r["id"], r["name"]
        nl = "\n".join
        ws.append([pid, name, d["birth_year"], d["affiliation"], d["position"], ", ".join(d["specialties"]),
                   nl(_edu_line(e) for e in d["education"]), nl(_career_line(c) for c in d["career"]),
                   nl(d["highlights"]), nl(d["certifications"]), nl(d["awards"]), nl(d["publications"]),
                   d["phone"], d["email"], d["notes"], f"{r['rrn_masked']}건" if r["rrn_masked"] else "",
                   ", ".join(r["sources"]),
                   ", ".join(f"{k} {n}건" for k, n in r.get("versions", {}).items() if n), r["extracted_at"]])
        for e in d["education"]:
            edu.append([pid, name, e["period"], e["school"], e["major"], e["degree"]])
        for c in d["career"]:
            car.append([pid, name, c["period"], c["organization"], c["role"], c["description"]])
        for h in d["highlights"]:
            hl.append([pid, name, h])
    for sheet, widths in ((ws, [8, 10, 7, 22, 14, 24, 40, 50, 50, 24, 24, 30, 15, 24, 30, 10, 34, 18, 19]),
                          (edu, [8, 10, 20, 26, 22, 10]), (car, [8, 10, 20, 28, 20, 50]), (hl, [8, 10, 90])):
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for i, w in enumerate(widths):
            sheet.column_dimensions[chr(ord("A") + i)].width = w
        sheet.freeze_panes = "A2"
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    path = cfg.output / "이력취합.xlsx"
    wb.save(path)
    return path
