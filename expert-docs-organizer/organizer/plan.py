"""원본 폴더를 훑어 '무엇을 어디에 어떤 이름으로' 저장할지 계획서(엑셀)를 만든다."""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from . import ocr as ocr_mod
from .analyze import FileAnalysis, analyze_file, rrn_count
from .api import ApiFailure, ApiStop, call_json, make_client
from .classify import OTHER_LABELS
from .config import OTHER_LABEL, SOURCE_EXTS, UNKNOWN_LABEL, Config
from .convert import Converter
from .names import name_score
from .registry import VERSIONED, Ledger, Registry, allot_name
from .rrn import mask_rrn

HEADERS = ["번호", "처리", "상태", "이름", "구분", "문서종류", "원본파일", "쪽", "총쪽수", "문서일자",
           "검토사유", "판단근거", "주민번호", "ID(예정)", "저장 파일명(예정)", "원본해시"]
WIDTHS = [6, 6, 10, 10, 8, 16, 48, 8, 7, 12, 44, 40, 10, 9, 36, 12]
CORE_KINDS = ("resume", "profile", "bank", "id", "id_bank")
SAVE_KINDS = (*CORE_KINDS, "other")  # other = 수락서·동의서 같은 그 밖의 서류(서류 이름으로 저장)
EDITABLE = ("처리", "이름", "구분", "문서종류", "쪽", "문서일자")
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\s]')


@dataclass
class Row:
    action: str  # Y 저장 · N 보류(다음 계획에 다시 나옴) · X 제외(다시 안 나옴)
    name: str
    tag: str
    kind: str
    source: str
    pages: str
    total: int
    reasons: list[str] = field(default_factory=list)
    why: str = ""
    rrn: int = 0
    sha1: str = ""
    label: str = ""  # kind 가 other 일 때의 서류 이름
    date: str = ""  # 문서일자 YYYY-MM-DD

    def doc_label(self, cfg: Config) -> str:
        return cfg.label_of(self.kind, self.label)


def clean(text: str) -> str:
    """폴더·파일명에 쓸 수 없는 글자와 공백을 뺀다."""
    return _BAD_CHARS.sub("", text or "")


def valid_date(text: str) -> bool:
    try:
        return bool(datetime.strptime(text, "%Y-%m-%d"))
    except ValueError:
        return False


def target_names(cfg: Config, registry: Registry, ids: dict, rows: list[Row], taken: set[str] | None = None) -> list[str]:
    """줄마다 저장될 파일명(저장하지 않는 줄은 빈 문자열). 계획서 미리 보기와 실제 저장이 같은 규칙을 쓴다.

    이력서·프로필은 한 사람에게 여러 건이면 문서일자 순으로 -v1, -v2 … 를 붙인다(이미 저장된 것이 있으면 그 다음 번호).
    나머지는 같은 이름이 있으면 -2, -3 을 붙인다.
    """
    taken = set() if taken is None else taken
    names = [""] * len(rows)
    groups: dict[tuple, list[int]] = {}
    for i, r in enumerate(rows):
        pid = ids.get((r.name, r.tag))
        if not pid or r.action != "Y" or r.kind not in SAVE_KINDS:
            continue
        if r.kind in VERSIONED:
            groups.setdefault((pid, r.name, r.kind), []).append(i)
        else:
            folder = cfg.output / registry.folder_name(pid, r.name)
            base = f"{pid}{cfg.separator}{r.name}{cfg.separator}{clean(r.doc_label(cfg))}"
            names[i] = allot_name(folder, base, cfg.separator, taken)
    for (pid, name, kind), members in groups.items():
        folder = cfg.output / registry.folder_name(pid, name)
        base = f"{pid}{cfg.separator}{name}{cfg.separator}{cfg.label_of(kind)}"
        existing = len(list(folder.glob(f"{base}*.pdf")))
        members.sort(key=lambda i: (rows[i].date or "", i))
        if existing == 0 and len(members) == 1:
            names[members[0]] = allot_name(folder, base, cfg.separator, taken)
            continue
        number = existing
        for i in members:
            number += 1
            while (folder / f"{base}{cfg.separator}v{number}.pdf").exists():
                number += 1
            names[i] = f"{base}{cfg.separator}v{number}.pdf"
    return names


def pages_to_text(pages: list[int]) -> str:
    """[0,1,2,4] → '1-3,5'"""
    out, i = [], 0
    pages = sorted(pages)
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        out.append(str(pages[i] + 1) if i == j else f"{pages[i] + 1}-{pages[j] + 1}")
        i = j + 1
    return ",".join(out)


def text_to_pages(text: str, total: int) -> list[int]:
    """'1-3,5' → [0,1,2,4]. 범위를 벗어나면 ValueError."""
    out: list[int] = []
    for part in str(text).replace(" ", "").split(","):
        if not part:
            continue
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if not 1 <= lo <= hi <= total:
            raise ValueError(f"쪽 범위가 잘못됨: {part} (전체 {total}쪽)")
        out.extend(range(lo - 1, hi))
    if not out:
        raise ValueError("쪽이 비어 있음")
    return out


def list_sources(cfg: Config) -> list[Path]:
    files = []
    for p in sorted(cfg.input.rglob("*")):
        if p.is_file() and p.suffix.lower() in SOURCE_EXTS and not p.name.startswith(("~$", ".")):
            files.append(p)
    return files


_ASSIST_SCHEMA = {
    "type": "object",
    "properties": {
        "doc_type": {"type": "string", "enum": ["resume", "profile", "other"]},
        "doc_name": {"type": "string"},
        "person_name": {"type": "string"},
    },
    "required": ["doc_type", "doc_name", "person_name"],
    "additionalProperties": False,
}
_ASSIST_SYSTEM = (
    "전문가(강사·아나운서 등)에게서 받은 서류를 정리하는 일을 돕습니다. "
    "파일명과 문서 앞부분의 글자를 보고 세 가지를 판단합니다. "
    "doc_type: 학력·경력을 적은 이력서면 resume, 방송·행사 활동을 소개하는 프로필이면 profile, "
    "수락서·동의서·증명서·계획서처럼 둘 다 아니면 other. "
    "doc_name: doc_type이 other일 때 그 서류를 부르는 짧은 한글 이름(예: 수락서, 개인정보동의서, 강의계획서, 경력증명서). "
    "파일명 끝에 붙는 이름이므로 띄어쓰기 없이 12자 이내로 쓰고, 무슨 서류인지 알 수 없으면 '기타'로 둡니다. other가 아니면 빈 문자열. "
    "person_name: 이 문서의 주인공인 사람의 한글 이름. 문서에서 확인되지 않으면 빈 문자열로 두고 추측하지 않습니다. "
    "글자는 PDF에서 자동으로 뽑은 것이라 표의 칸 순서가 섞여 있을 수 있습니다."
)


def assist_with_api(cfg: Config, analyses: list[FileAnalysis]) -> int:
    """규칙으로 이름이나 종류를 못 정한 글 문서만 API에 물어본다. 신분증·통장 쪽은 보내지 않는다."""
    targets = []
    for fa in analyses:
        docs = [s for s in fa.segments if s.kind in ("resume", "profile", "other")]
        unsure_kind = [s for s in docs if s.kind == "other" and s.label == OTHER_LABEL]
        if docs and (not fa.name or unsure_kind):
            targets.append((fa, docs[0], bool(unsure_kind)))
    if not targets:
        return 0
    client = make_client(cfg)
    done = 0
    for fa, seg, unsure in targets:
        text, _ = mask_rrn(fa.text_of(seg)[:2500])
        try:
            ans = call_json(client, cfg, _ASSIST_SYSTEM,
                            f"파일명: {Path(fa.rel).name}\n\n<문서 앞부분>\n{text}\n</문서 앞부분>",
                            _ASSIST_SCHEMA, effort="low")
        except ApiStop as e:
            print(f"  ! API 보조를 건너뜁니다: {e}")
            break
        except ApiFailure as e:
            print(f"  ! {fa.rel}: {e}")
            continue
        done += 1
        name = ans["person_name"].replace(" ", "")
        if not fa.name and name_score(name):
            fa.name, fa.name_conf, fa.name_why = name, "보통", "API 판단"
            fa.blocking = [b for b in fa.blocking if "이름을 찾지 못함" not in b]
            fa.soft.append("이름을 API가 판단 — 확인 필요")
        if unsure:
            doc_name = clean(ans["doc_name"])[:12]
            if ans["doc_type"] != "other":
                seg.kind, seg.label = ans["doc_type"], ""
            elif doc_name and doc_name != OTHER_LABEL:
                seg.label = doc_name
            else:
                continue
            seg.why = ["API 판단"]
            seg.soft_flags = [f for f in seg.soft_flags if "'기타'로 저장" not in f] + ["종류를 API가 판단 — 확인 필요"]
    return done


def build_rows(cfg: Config, analyses: list[FileAnalysis], ledger: Ledger, registry: Registry,
               include_done: bool = False) -> list[Row]:
    rows: list[Row] = []
    for fa in analyses:
        if fa.error:
            rows.append(Row("N", fa.name, "", "unknown", fa.rel, "", fa.n_pages, list(fa.blocking), sha1=fa.sha1))
            continue
        handled = set() if include_done else ledger.handled_pages(fa.sha1)  # --all 이면 처리한 줄도 다시 보여 준다
        for seg in fa.segments:
            pages = pages_to_text(seg.pages)
            if pages in handled:
                continue
            blocking = list(fa.blocking)
            if seg.kind == "unknown":
                blocking.append("문서 종류를 가리지 못함")
            count = rrn_count(fa, seg) if seg.kind in ("resume", "profile", "other") else 0
            why = "; ".join(filter(None, [f"이름: {fa.name_why}({fa.name_conf})" if fa.name else "", *seg.why,
                                          f"문서일자: {fa.date_why}"]))
            rows.append(Row("N" if blocking else "Y", fa.name, "", seg.kind, fa.rel, pages, fa.n_pages,
                            blocking + fa.soft + seg.soft_flags, why, count, fa.sha1, seg.label, fa.doc_date))
    seen: dict[tuple[str, str, str], list[Row]] = {}
    for r in rows:
        if r.name and r.kind in SAVE_KINDS:
            seen.setdefault((r.name, r.kind, r.label), []).append(r)
    for (name, kind, label), group in seen.items():
        what = cfg.label_of(kind, label)
        pid = registry.find((name, ""))
        folder = cfg.output / registry.folder_name(pid, name) if pid else None
        saved = len(list(folder.glob(f"*{cfg.separator}{clean(what)}*.pdf"))) if folder and folder.exists() else 0
        total = saved + len(group)
        if total < 2:
            continue
        for r in group:
            count = f"{total}건(이미 저장된 {saved}건 포함)" if saved else f"{total}건"
            if kind in VERSIONED:
                r.reasons.append(
                    f"{what}가 {count} — 문서일자 순으로 버전(v1, v2…)을 붙여 모두 저장하고, 이력 분석에는 가장 최신본을 씁니다. "
                    "순서가 다르면 문서일자를 고치세요(동명이인이면 '구분' 칸에 표시)")
            else:
                r.reasons.append(f"{what}가 {count} — 번호를 붙여 모두 저장됩니다(동명이인이면 '구분' 칸에 표시)")
    return rows


def write_plan(cfg: Config, rows: list[Row], registry: Registry) -> Path:
    ids = registry.preview([(r.name, r.tag) for r in rows if r.name and r.action == "Y"])
    wb = Workbook()
    ws = wb.active
    ws.title = "계획"
    ws.append(HEADERS)
    review_fill = PatternFill("solid", start_color="FFF2CC")
    edit_fill = PatternFill("solid", start_color="DDEBF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
        if cell.value in EDITABLE:
            cell.fill = edit_fill
    targets = target_names(cfg, registry, ids, rows)
    for n, (r, target) in enumerate(zip(rows, targets, strict=True), 1):
        pid = ids.get((r.name, r.tag), "")
        ws.append([n, r.action, "검토필요" if r.reasons else "자동", r.name, r.tag, r.doc_label(cfg),
                   r.source, r.pages, r.total, r.date, " / ".join(r.reasons), r.why,
                   f"검출 {r.rrn}건" if r.rrn else "", pid, target, r.sha1])
        if r.reasons:
            for cell in ws[ws.max_row]:
                cell.fill = review_fill
    for i, w in enumerate(WIDTHS):
        ws.column_dimensions[chr(ord("A") + i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    last = max(ws.max_row, 2)
    # 문서종류는 목록에서 고르거나 서류 이름을 직접 적을 수 있다(목록에 없는 값도 허용)
    kinds = ",".join([cfg.label_of(k) for k in CORE_KINDS] + OTHER_LABELS[:12] + [OTHER_LABEL, UNKNOWN_LABEL])
    for col, formula, strict in (("B", '"Y,N,X"', True), ("F", f'"{kinds}"', False)):
        dv = DataValidation(type="list", formula1=formula, allow_blank=True, showErrorMessage=strict)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{last + 200}")

    # 사람별로 서류가 다 모였는지
    ps = wb.create_sheet("사람별 현황")
    ps.append(["이름", "구분", "ID(예정)", *[cfg.label_of(k) for k in CORE_KINDS], "그 밖의 서류", "누락"])
    for cell in ps[1]:
        cell.font = Font(bold=True)
    people: dict[tuple[str, str], dict[str, int]] = {}
    for r in rows:
        if r.name and r.kind in SAVE_KINDS:
            people.setdefault((r.name, r.tag), dict.fromkeys(SAVE_KINDS, 0))[r.kind] += 1
    for key in sorted(people):
        c = people[key]
        pid = ids.get(key) or registry.find(key) or ""
        if pid:  # 이전에 저장해 둔 서류도 센다
            saved = count_saved(cfg, cfg.output / registry.folder_name(pid, key[0]))
            for k in SAVE_KINDS:
                c[k] += saved[k]
        missing = []
        if not c["resume"] and not c["profile"]:
            missing.append("이력서")
        if not c["bank"] and not c["id_bank"]:
            missing.append("통장사본")
        if not c["id"] and not c["id_bank"]:
            missing.append("신분증사본")
        ps.append([key[0], key[1], pid, *[c[k] for k in SAVE_KINDS], ", ".join(missing)])
    for col, w in zip("ABCDEFGHIJ", [10, 8, 9, 8, 8, 9, 11, 14, 12, 28]):
        ps.column_dimensions[col].width = w
    ps.freeze_panes = "A2"

    guide = wb.create_sheet("안내")
    for line in [
        "■ 이 파일은 '정리 계획'입니다. 아직 아무 파일도 만들어지지 않았습니다.",
        "■ 노란 줄(검토필요)을 확인하고, 파란 머리글 칸(처리·이름·구분·문서종류·쪽·문서일자)만 고친 뒤 저장하세요.",
        "■ 처리 칸:  Y = 저장 /  N = 보류(다음 계획에 다시 나옵니다) /  X = 제외(다시 나오지 않습니다)",
        "■ 쪽 칸: 원본을 PDF로 바꿨을 때의 쪽 번호입니다. 예) 1-3  또는  1,3-4",
        "■ 한 파일을 다르게 나누려면 줄을 복사해 쪽과 문서종류를 고치면 됩니다(원본파일·총쪽수·원본해시는 그대로).",
        "■ 문서종류 칸: 목록에서 고르거나, 수락서·동의서처럼 서류 이름을 직접 적으면 그 이름으로 따로 저장됩니다.",
        "■ 문서일자 칸: 이력서·프로필이 여러 건일 때 버전 순서와 '최신본'을 정하는 날짜입니다(파일명의 날짜, 없으면 파일 수정일). 틀리면 고치세요.",
        "■ 동명이인은 '구분' 칸에 서로 다른 글자(예: 소속)를 적으면 다른 사람으로 처리되어 ID가 따로 붙습니다.",
        "■ ID(예정)·저장 파일명(예정)은 미리 보기입니다. 이름을 고치면 실행할 때 다시 계산됩니다.",
        "■ 고친 뒤 '3. 계획대로 실행'을 돌리면 결과 폴더에 저장됩니다. 원본 폴더는 바뀌지 않습니다.",
    ]:
        guide.append([line])
    guide.column_dimensions["A"].width = 110

    cfg.admin_dir.mkdir(parents=True, exist_ok=True)
    if cfg.plan_path.exists():  # 고쳐 둔 계획서를 실수로 잃지 않게 이전 것을 보관한다
        stamp = datetime.fromtimestamp(cfg.plan_path.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
        shutil.copy2(cfg.plan_path, cfg.admin_dir / f"계획서-이전-{stamp}.xlsx")
    wb.save(cfg.plan_path)
    return cfg.plan_path


def count_saved(cfg: Config, folder: Path) -> dict[str, int]:
    """사람 폴더에 저장된 PDF를 종류별로 센다. 기본 다섯 가지가 아닌 것은 그 밖의 서류."""
    counts = dict.fromkeys(SAVE_KINDS, 0)
    if not folder.exists():
        return counts
    for pdf in folder.glob("*.pdf"):
        kind = next((k for k in CORE_KINDS if f"{cfg.separator}{cfg.label_of(k)}" in pdf.stem), "other")
        counts[kind] += 1
    return counts


def read_plan(cfg: Config) -> list[Row]:
    if not cfg.plan_path.exists():
        raise SystemExit(f"계획서가 없습니다: {cfg.plan_path}\n먼저 '2. 계획 만들기'를 실행하세요.")
    ws = load_workbook(cfg.plan_path, data_only=True)["계획"]
    it = ws.iter_rows(values_only=True)
    col = {h: i for i, h in enumerate(next(it))}
    rows = []
    for v in it:
        def get(h: str, v=v) -> str:
            x = v[col[h]]
            return "" if x is None else str(x).strip()
        if not get("원본파일"):
            continue
        kind = cfg.code_of(get("문서종류"))
        day = get("문서일자")[:10] if "문서일자" in col else ""
        rows.append(Row(get("처리").upper() or "N", clean(get("이름")), get("구분"), kind,
                        get("원본파일"), get("쪽"), int(float(get("총쪽수") or 0)), sha1=get("원본해시"),
                        label=clean(get("문서종류")) if kind == "other" else "", date=day if valid_date(day) else ""))
    return rows


def make_plan(cfg: Config, include_done: bool = False, use_api: bool = True, limit: int = 0) -> Path:
    if not cfg.input.is_dir():
        raise SystemExit(f"원본 폴더가 없습니다: {cfg.input}")
    registry, ledger = Registry(cfg), Ledger(cfg)
    cfg.cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        engine = ocr_mod.make_engine(cfg.ocr_engine, cfg.tesseract_cmd)
        print(f"OCR: {engine.name}")
    except ocr_mod.OcrUnavailable as e:
        engine = None
        print(f"! OCR을 쓸 수 없습니다 — 스캔 문서는 파일명으로만 판단합니다. ({e})")
    sources = list_sources(cfg)
    if limit:
        sources = sources[:limit]
    print(f"원본 파일 {len(sources)}개를 확인합니다.")
    from .analyze import sha1_of

    converter = Converter()
    analyses: list[FileAnalysis] = []
    skipped = 0
    try:
        for n, src in enumerate(sources, 1):
            if not include_done and ledger.is_done(sha1_of(src)):
                skipped += 1
                continue
            print(f"  [{n}/{len(sources)}] {src.relative_to(cfg.input)}", flush=True)
            analyses.append(analyze_file(cfg, src, converter, engine))
    finally:
        converter.close()
    if skipped:
        print(f"이미 처리한 파일 {skipped}개는 건너뛰었습니다.")
    if use_api and cfg.api_enabled and cfg.api_classify:
        try:
            asked = assist_with_api(cfg, analyses)
            if asked:
                print(f"API 보조 판단 {asked}건")
        except Exception as e:  # API가 없어도 계획서는 만든다
            print(f"! API 보조를 건너뜁니다: {e}")
    rows = build_rows(cfg, analyses, ledger, registry, include_done)
    if not rows:
        print("\n새로 정리할 파일이 없습니다.")
        return cfg.plan_path
    path = write_plan(cfg, rows, registry)
    review = sum(1 for r in rows if r.reasons)
    print(f"\n계획서를 만들었습니다: {path}")
    print(f"  전체 {len(rows)}줄 · 자동 {len(rows) - review}줄 · 검토필요 {review}줄")
    return path


def read_plan_table(cfg: Config) -> list[dict[str, str]]:
    """계획서의 모든 줄을 머리글→값 사전으로 읽는다."""
    if not cfg.plan_path.exists():
        raise ValueError("계획서가 아직 없습니다. '2. 계획 만들기'를 먼저 실행해야 합니다.")
    ws = load_workbook(cfg.plan_path, data_only=True)["계획"]
    it = ws.iter_rows(values_only=True)
    headers = list(next(it))
    return [{h: "" if v is None else str(v) for h, v in zip(headers, row, strict=False)}
            for row in it if row[headers.index("원본파일")]]


def update_plan_row(cfg: Config, number: int, changes: dict[str, str]) -> dict[str, str]:
    """계획서 한 줄의 칸을 고쳐 저장하고, 고친 뒤의 줄을 돌려준다. 값이 잘못되면 ValueError."""
    wb = load_workbook(cfg.plan_path)
    ws = wb["계획"]
    col = {c.value: c.column for c in ws[1]}
    target = next((r for r in range(2, ws.max_row + 1) if str(ws.cell(r, col["번호"]).value) == str(number)), None)
    if target is None:
        raise ValueError(f"{number}번 줄이 계획서에 없습니다.")
    for name, value in changes.items():
        value = value.strip()
        if name not in EDITABLE:
            raise ValueError(f"'{name}' 칸은 고칠 수 없습니다. 고칠 수 있는 칸: {', '.join(EDITABLE)}")
        if name == "처리":
            value = value.upper()
            if value not in ("Y", "N", "X"):
                raise ValueError("처리는 Y, N, X 중 하나여야 합니다.")
        elif name == "문서종류":
            value = clean(value)
            if cfg.code_of(value) == "unknown":
                kinds = [cfg.label_of(k) for k in CORE_KINDS]
                raise ValueError(f"문서종류는 {', '.join(kinds)} 중 하나이거나 수락서·동의서 같은 서류 이름이어야 합니다.")
        elif name == "문서일자" and not valid_date(value):
            raise ValueError("문서일자는 2024-03-15 같은 형식이어야 합니다.")
        elif name == "쪽":
            text_to_pages(value, int(float(ws.cell(target, col["총쪽수"]).value or 0)))
        elif name == "이름":
            value = value.replace(" ", "")
        ws.cell(target, col[name]).value = value
    for stale in ("ID(예정)", "저장 파일명(예정)"):  # 미리 보기는 실행할 때 다시 계산된다
        ws.cell(target, col[stale]).value = ""
    if cfg.code_of(str(ws.cell(target, col["문서종류"]).value or "")) not in SAVE_KINDS \
            and str(ws.cell(target, col["처리"]).value) == "Y":
        raise ValueError("문서종류가 미분류인 줄은 처리를 Y로 둘 수 없습니다. 문서종류를 먼저 정해 주세요.")
    if str(ws.cell(target, col["처리"]).value) == "Y" and not ws.cell(target, col["이름"]).value:
        raise ValueError("이름이 비어 있는 줄은 처리를 Y로 둘 수 없습니다. 이름을 먼저 정해 주세요.")
    wb.save(cfg.plan_path)
    return {h: "" if ws.cell(target, c).value is None else str(ws.cell(target, c).value) for h, c in col.items()}
