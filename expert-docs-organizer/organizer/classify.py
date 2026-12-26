"""쪽 단위로 문서 종류를 가리고, 이어진 쪽을 한 문서로 묶는다."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .rrn import find_rrn

# (낱말, 점수). 공백을 모두 뺀 본문에서 찾는다(OCR이 글자 사이를 띄우는 경우 대비).
_KEYWORDS: dict[str, list[tuple[str, int]]] = {
    "id": [
        ("주민등록증", 6), ("운전면허증", 6), ("자동차운전면허", 6), ("외국인등록증", 6),
        ("신분증", 4), ("PASSPORT", 5), ("여권", 3), ("경찰청장", 3), ("구청장", 2),
        ("DRIVERLICEN", 4),
    ],
    "bank": [
        ("통장사본", 6), ("계좌번호", 4), ("예금주", 4), ("통장", 3), ("보통예금", 3), ("저축예금", 3),
        ("입출금", 2), ("예금", 2), ("은행", 2), ("계좌", 2), ("카카오뱅크", 3), ("토스뱅크", 3),
        ("새마을금고", 3), ("우체국", 2), ("농협", 2), ("신협", 2), ("수협", 2), ("계좌개설", 2),
    ],
    "resume": [
        ("이력서", 5), ("약력", 3), ("학력", 3), ("경력", 3), ("주요경력", 2), ("학위", 2), ("졸업", 2),
        ("자격", 1), ("수상", 1), ("저서", 1), ("논문", 1), ("생년월일", 1), ("연락처", 1),
        ("CURRICULUMVITAE", 5), ("RESUME", 4),
    ],
    "profile": [("프로필", 5), ("PROFILE", 5), ("프로파일", 4)],
    "other": [
        ("동의서", 4), ("서약서", 4), ("증명서", 4), ("확인서", 3), ("자격증", 3), ("수료증", 4),
        ("사업자등록증", 6), ("학위기", 4), ("위촉장", 4), ("계획서", 3), ("견적서", 4), ("계약서", 4),
    ],
}

# 파일명·폴더명에 들어 있는 종류 단서
_HINTS: dict[str, list[str]] = {
    "resume": ["이력서", "약력", "경력기술서", "resume", "curriculumvitae"],
    "profile": ["프로필", "프로파일", "profile"],
    "bank": ["통장", "계좌", "bankbook"],
    "id": ["신분증", "주민등록증", "주민증", "민증", "운전면허", "면허증", "여권", "passport", "외국인등록증"],
}
_CV = re.compile(r"(?<![a-z])cv(?![a-z])")
_YEAR = re.compile(r"(?<!\d)(?:19[5-9]\d|20[0-4]\d)(?!\d)")

THRESHOLD = 4


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "").upper()


def score_text(text: str) -> tuple[dict[str, int], dict[str, list[str]]]:
    """본문의 종류별 점수와 근거 낱말."""
    c = compact(text)
    scores: dict[str, int] = {}
    found: dict[str, list[str]] = {}
    for kind, words in _KEYWORDS.items():
        total, hits = 0, []
        for word, weight in words:
            if word in c:
                total += weight
                hits.append(word)
        scores[kind] = total
        found[kind] = hits
    if find_rrn(text or ""):  # 주민번호 형태는 신분증의 강한 단서(스캔 쪽에서만 쓴다)
        scores["rrn"] = 1
    if len(_YEAR.findall(text or "")) >= 5:  # 연도가 여러 번 나오면 이력·프로필류
        scores["resume"] += 3
        found["resume"].append("연도 나열")
    return scores, found


def hints_from_path(filename: str, parents: list[str]) -> list[str]:
    """파일명에서 종류 단서를 찾고, 없으면 가까운 상위 폴더명에서 찾는다."""
    for text in [filename, *parents]:
        low = re.sub(r"\s+", "", text).lower()
        hits = [k for k, words in _HINTS.items() if any(w in low for w in words)]
        if _CV.search(text.lower()) and "resume" not in hits:
            hits.append("resume")
        if "사업자" in low and "id" in hits:
            hits.remove("id")
        if hits:
            return hits
    return []


@dataclass
class Page:
    index: int  # 0부터
    text: str
    scanned: bool  # 글자층이 없어 OCR로 읽은 쪽
    label: str = ""
    why: list[str] = field(default_factory=list)


@dataclass
class Segment:
    pages: list[int]
    kind: str  # resume | profile | bank | id | id_bank | other | unknown
    why: list[str] = field(default_factory=list)
    soft_flags: list[str] = field(default_factory=list)


def label_page(page: Page) -> None:
    """한 쪽의 종류를 정한다. doc = 이력서·프로필 같은 글 문서(둘의 구분은 나중에)."""
    scores, found = score_text(page.text)
    n = len(compact(page.text))
    is_id, is_bank = scores["id"] >= THRESHOLD, scores["bank"] >= THRESHOLD
    docish = scores["resume"] + scores["profile"]

    def set_(label: str, kinds: list[str]) -> None:
        page.label = label
        page.why = [w for k in kinds for w in found[k]]

    if page.scanned:
        if scores["resume"] >= 8 or (n > 400 and scores["resume"] >= 5):  # 스캔한 이력서
            set_("doc", ["resume", "profile"])
            return
        if scores.get("rrn") and not is_id:  # OCR이 '주민등록증' 글자를 놓쳐도 번호 형태로 알아본다
            is_id = True
            found["id"].append("주민번호 형태")
        if is_id and is_bank:
            set_("id_bank", ["id", "bank"])
        elif is_id:
            set_("id", ["id"])
        elif is_bank:
            set_("bank", ["bank"])
        elif scores["other"] >= THRESHOLD:
            set_("other", ["other"])
        elif docish >= 5 or (docish >= 3 and n > 150):
            set_("doc", ["resume", "profile"])
        else:
            set_("unknown", [])
        return
    # 글자층이 있는 쪽: 이력서 양식에 '계좌번호' 칸이 있을 수 있으므로 글 문서를 우선한다
    if docish >= 3:
        set_("doc", ["resume", "profile"])
    elif n < 300 and (is_id or is_bank):
        set_("id_bank" if is_id and is_bank else "id" if is_id else "bank", ["id", "bank"])
    elif scores["other"] >= THRESHOLD:
        set_("other", ["other"])
    else:
        set_("text", [])


def _doc_kind(pages: list[Page], hints: list[str], ext: str) -> tuple[str, list[str]]:
    """글 문서 묶음이 이력서인지 프로필인지."""
    head = compact(pages[0].text)[:200]
    whole = "\n".join(p.text for p in pages)
    scores, found = score_text(whole)
    profile_title = any(w in head for w in ("프로필", "PROFILE", "프로파일"))
    resume_title = "이력서" in head[:100] or "CURRICULUMVITAE" in head or "RESUME" in head[:100]
    if "resume" in hints and "profile" not in hints:
        return "resume", ["파일명: 이력서"]
    if "profile" in hints and "resume" not in hints:
        return "profile", ["파일명: 프로필"]
    if resume_title:
        return "resume", ["제목: 이력서"]
    if profile_title:
        return "profile", ["제목: 프로필"]
    if ext in (".ppt", ".pptx"):
        return "profile", ["파워포인트 문서"]
    if scores["resume"] >= 3:
        return "resume", ["본문: " + "·".join(found["resume"][:4])]
    return "other", ["이력서·프로필로 볼 근거 없음"]


def segment_pages(pages: list[Page], hints: list[str], ext: str) -> list[Segment]:
    """쪽 라벨을 이어 붙여 문서 단위로 나눈다."""
    for p in pages:
        label_page(p)
    labels = [p.label for p in pages]
    if ext in (".ppt", ".pptx"):  # 발표 자료의 사진만 있는 장은 같은 문서의 일부로 본다
        labels = ["text" if lab == "unknown" else lab for lab in labels]
    # 글 문서 사이·뒤의 일반 글 쪽은 같은 문서의 이어지는 쪽으로 본다
    for i, lab in enumerate(labels):
        if lab == "text":
            prev = labels[i - 1] if i else None
            nxt = next((x for x in labels[i + 1:] if x != "text"), None)
            labels[i] = "doc" if prev == "doc" or (prev is None and nxt == "doc") else "text"
    for i in range(len(labels) - 2, -1, -1):  # 맨 앞 표지 쪽
        if labels[i] == "text" and labels[i + 1] == "doc":
            labels[i] = "doc"
    # 글 문서 쪽 사이에 낀 미분류 쪽(사진만 있는 쪽 등)은 같은 문서로 본다
    for i in range(1, len(labels) - 1):
        if labels[i] == "unknown" and labels[i - 1] == "doc" and "doc" in labels[i + 1:] \
                and all(x in ("unknown", "doc") for x in labels[i:labels.index("doc", i + 1)]):
            labels[i] = "doc"
    # 스캔한 이력서의 이어지는 쪽(글이 많은 미분류 스캔)
    for i in range(1, len(labels)):
        if labels[i] == "unknown" and labels[i - 1] == "doc" and pages[i - 1].scanned \
                and len(compact(pages[i].text)) > 300:
            labels[i] = "doc"

    groups: list[tuple[str, list[int]]] = []
    for i, lab in enumerate(labels):
        if groups and groups[-1][0] == lab:
            groups[-1][1].append(i)
        else:
            groups.append((lab, [i]))

    segments: list[Segment] = []
    for lab, idxs in groups:
        seg_pages = [pages[i] for i in idxs]
        idxs = [p.index for p in seg_pages]  # 빈 쪽을 뺀 뒤에도 원래 쪽 번호를 쓴다
        why = sorted({w for p in seg_pages for w in p.why})
        if lab in ("doc", "text"):
            kind, reason = _doc_kind(seg_pages, hints, ext)
            body = "본문: " + "·".join(why[:4])
            seg = Segment(idxs, kind, reason + ([body] if why and body not in reason else []))
            if lab == "text" and kind in ("resume", "profile"):
                seg.soft_flags.append("본문 근거가 약함(파일명으로 판단)")
        elif lab == "unknown":
            seg = Segment(idxs, "unknown", ["글자를 읽지 못했거나 단서 없음"])
        else:
            seg = Segment(idxs, lab, ["본문: " + "·".join(why[:4])] if why else [])
            if lab == "id_bank":
                seg.soft_flags.append("신분증과 통장이 한 쪽에 함께 있음")
        segments.append(seg)

    _apply_hints(segments, hints)
    return segments


def _apply_hints(segments: list[Segment], hints: list[str]) -> None:
    """본문으로 못 가린 묶음을 파일명 단서로 메운다."""
    unknown = [s for s in segments if s.kind == "unknown"]
    if not unknown:
        return
    scan_hints = [h for h in hints if h in ("id", "bank")]
    present = {s.kind for s in segments}
    if "id_bank" in present:
        present |= {"id", "bank"}
    missing = [h for h in scan_hints if h not in present]
    if len(missing) == 1 and len(unknown) == 1:
        unknown[0].kind = missing[0]
        unknown[0].why = ["파일명 단서로 판단"]
        unknown[0].soft_flags.append("본문을 읽지 못해 파일명으로 판단")
    elif len(missing) == 2 and len(unknown) == 1 and len(unknown[0].pages) == 1:
        unknown[0].kind = "id_bank"
        unknown[0].why = ["파일명 단서로 판단"]
        unknown[0].soft_flags.append("본문을 읽지 못해 파일명으로 판단(신분증+통장)")
