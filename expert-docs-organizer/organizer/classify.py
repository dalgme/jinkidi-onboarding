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
}

# 그 밖의 서류: (저장할 이름, 모두 들어 있어야 하는 낱말, 서식 제목 여부). 위에서부터 먼저 맞는 것을 쓴다.
# '서식 제목'인 낱말은 쪽 첫머리에 있으면 이력서·신분증 단서보다 우선한다
# (수락서·동의서 서식에는 학력·경력·주민번호·계좌번호 칸이 흔히 들어 있다).
OTHER_DOCS: list[tuple[str, tuple[str, ...], bool]] = [
    ("개인정보동의서", ("개인정보", "동의서"), True),
    ("수락서", ("수락서",), True), ("승낙서", ("승낙서",), True), ("동의서", ("동의서",), True),
    ("보안서약서", ("보안", "서약서"), True), ("청렴서약서", ("청렴", "서약서"), True), ("서약서", ("서약서",), True),
    ("확약서", ("확약서",), True), ("위촉장", ("위촉장",), True), ("사업자등록증", ("사업자등록증",), True),
    ("졸업증명서", ("졸업증명서",), True), ("재직증명서", ("재직증명서",), True), ("경력증명서", ("경력증명서",), True),
    ("학위증명서", ("학위증명서",), True), ("성적증명서", ("성적증명서",), True), ("증명서", ("증명서",), True),
    ("강의확인서", ("강의확인서",), True), ("경력확인서", ("경력확인서",), True), ("확인서", ("확인서",), True),
    ("강의계획서", ("강의계획서",), True), ("계획서", ("계획서",), True), ("계약서", ("계약서",), True),
    ("견적서", ("견적서",), True), ("추천서", ("추천서",), True), ("신청서", ("신청서",), True),
    ("청구서", ("청구서",), True), ("원천징수영수증", ("원천징수",), True), ("영수증", ("영수증",), True),
    ("자격증", ("자격증",), False), ("수료증", ("수료증",), False), ("학위기", ("학위기",), False),
]
OTHER_LABELS = [label for label, _, _ in OTHER_DOCS]
TITLE_CHARS = 80  # 쪽 첫머리로 보는 글자 수(공백 제외)
_ID_CARDS = ("주민등록증", "운전면허증", "자동차운전면허", "외국인등록증", "PASSPORT")


def find_other(compact_text: str, forms_only: bool = False) -> str:
    """글에 들어 있는 '그 밖의 서류' 이름. 없으면 빈 문자열."""
    for label, words, is_form in OTHER_DOCS:
        if (is_form or not forms_only) and all(w in compact_text for w in words):
            return label
    return ""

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


def other_hint_from_path(filename: str, parents: list[str]) -> str:
    """파일명(없으면 가까운 상위 폴더명)에 들어 있는 '그 밖의 서류' 이름."""
    for text in [filename, *parents]:
        label = find_other(compact(text))
        if label:
            return label
    return ""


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
    label: str = ""  # doc · text · id · bank · id_bank · unknown · other:<서류 이름>
    why: list[str] = field(default_factory=list)


@dataclass
class Segment:
    pages: list[int]
    kind: str  # resume | profile | bank | id | id_bank | other | unknown
    label: str = ""  # kind 가 other 일 때의 서류 이름(수락서·동의서 …)
    why: list[str] = field(default_factory=list)
    soft_flags: list[str] = field(default_factory=list)


def label_page(page: Page) -> None:
    """한 쪽의 종류를 정한다. doc = 이력서·프로필 같은 글 문서(둘의 구분은 나중에)."""
    scores, found = score_text(page.text)
    c = compact(page.text)
    n = len(c)
    is_id, is_bank = scores["id"] >= THRESHOLD, scores["bank"] >= THRESHOLD
    docish = scores["resume"] + scores["profile"]
    title = c[:TITLE_CHARS]
    resume_title = any(w in title for w in ("이력서", "프로필", "PROFILE", "CURRICULUMVITAE"))
    form_in_title = "" if resume_title else find_other(title, forms_only=True)
    if page.scanned and (any(w in c for w in _ID_CARDS) or "통장" in c):
        form_in_title = ""  # 신분증·통장 사본에 찍힌 글자일 수 있으니 서식 제목으로 단정하지 않는다

    def set_(label: str, kinds: list[str]) -> None:
        page.label = label
        page.why = [w for k in kinds for w in found[k]]

    def set_other(name: str) -> None:
        page.label, page.why = f"other:{name}", [name]

    if form_in_title:  # 서식 제목이 첫머리에 있으면 그 서류다
        set_other(form_in_title)
        return
    if page.scanned:
        if scores["resume"] >= 8 or (n > 400 and scores["resume"] >= 5):  # 스캔한 이력서
            set_("doc", ["resume", "profile"])
            return
        form = find_other(c, forms_only=True)
        if form and not any(w in c for w in _ID_CARDS) and "통장" not in c:
            set_other(form)  # OCR은 글자 순서가 뒤섞이므로 첫머리가 아니어도 서식으로 본다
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
        elif find_other(c):
            set_other(find_other(c))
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
    elif find_other(c):
        set_other(find_other(c))
    else:
        set_("text", [])


def _doc_kind(pages: list[Page], hints: list[str], ext: str, other_hint: str = "") -> tuple[str, list[str], str]:
    """글 문서 묶음이 이력서인지 프로필인지, 아니면 그 밖의 서류인지. (종류, 근거, 서류 이름)"""
    head = compact(pages[0].text)[:200]
    whole = "\n".join(p.text for p in pages)
    scores, found = score_text(whole)
    profile_title = any(w in head for w in ("프로필", "PROFILE", "프로파일"))
    resume_title = "이력서" in head[:100] or "CURRICULUMVITAE" in head or "RESUME" in head[:100]
    if "resume" in hints and "profile" not in hints:
        return "resume", ["파일명: 이력서"], ""
    if "profile" in hints and "resume" not in hints:
        return "profile", ["파일명: 프로필"], ""
    if resume_title:
        return "resume", ["제목: 이력서"], ""
    if profile_title:
        return "profile", ["제목: 프로필"], ""
    if other_hint and not hints:
        return "other", [f"파일명: {other_hint}"], other_hint
    if ext in (".ppt", ".pptx"):
        return "profile", ["파워포인트 문서"], ""
    if scores["resume"] >= 3:
        return "resume", ["본문: " + "·".join(found["resume"][:4])], ""
    return "other", ["이력서·프로필로 볼 근거 없음"], "기타"


def segment_pages(pages: list[Page], hints: list[str], ext: str, other_hint: str = "") -> list[Segment]:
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
            if prev == "doc" or (prev is None and nxt == "doc"):
                labels[i] = "doc"
            elif prev and prev.startswith("other:"):
                labels[i] = prev  # 제목 없는 다음 쪽은 앞 서류의 이어지는 쪽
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
            kind, reason, name = _doc_kind(seg_pages, hints, ext, other_hint)
            body = "본문: " + "·".join(why[:4])
            seg = Segment(idxs, kind, name, reason + ([body] if why and body not in reason else []))
            if lab == "text" and kind in ("resume", "profile"):
                seg.soft_flags.append("본문 근거가 약함(파일명으로 판단)")
            if name == "기타":
                seg.soft_flags.append("서류 종류를 알 수 없어 '기타'로 저장 — 문서종류 칸에 서류 이름을 적어 주세요")
        elif lab.startswith("other:"):
            seg = Segment(idxs, "other", lab[6:], [f"제목·본문: {lab[6:]}"])
        elif lab == "unknown":
            seg = Segment(idxs, "unknown", "", ["글자를 읽지 못했거나 단서 없음"])
        else:
            seg = Segment(idxs, lab, "", ["본문: " + "·".join(why[:4])] if why else [])
            if lab == "id_bank":
                seg.soft_flags.append("신분증과 통장이 한 쪽에 함께 있음")
        segments.append(seg)

    _apply_hints(segments, hints, other_hint)
    return segments


def _apply_hints(segments: list[Segment], hints: list[str], other_hint: str = "") -> None:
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
    # 그래도 남은 것은 파일명의 서류 이름(수락서 등)으로 메운다
    unknown = [s for s in segments if s.kind == "unknown"]
    if other_hint and not scan_hints and len(unknown) == 1:
        unknown[0].kind, unknown[0].label = "other", other_hint
        unknown[0].why = [f"파일명: {other_hint}"]
        unknown[0].soft_flags.append("본문을 읽지 못해 파일명으로 판단")
