"""파일명·폴더명·본문에서 사람 이름 후보를 찾는다."""
from __future__ import annotations

import re
from dataclasses import dataclass

SURNAMES = set(
    "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진지엄채원천방공"
    "현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경사부가복태목형계피두감음빈동온"
)
DOUBLE_SURNAMES = ("남궁", "황보", "제갈", "선우", "서문", "독고", "사공", "동방", "망절")

# 이름이 아닌 낱말. 파일명에서 통째로 일치하면 버리고, 긴 낱말의 앞뒤에 붙어 있으면 떼어 낸다.
STOPWORDS = set(
    """
    이력서 이력 약력 경력 경력기술서 프로필 프로파일 소개서 자기소개서 통장 통장사본 계좌 계좌사본 사본
    신분증 신분증사본 주민등록증 주민증 민증 운전면허증 운전면허 면허증 여권 외국인등록증
    교수 교수님 강사 강사님 박사 박사님 대표 대표님 원장 소장 이사 팀장 작가 아나운서 쇼호스트 진행자 사회자
    전문가 위원 변호사 회계사 의사 기자 피디 감독 배우 가수 선생님 선생 님
    최종 최종본 수정 수정본 스캔 스캔본 사진 자료 서류 제출 제출용 양식 붙임 첨부 기타 통합 전체 원본 복사 복사본
    은행 국민 국민은행 신한 신한은행 우리 우리은행 하나 하나은행 농협 기업 기업은행 카카오 카카오뱅크 토스 새마을 우체국 신협 수협
    개인정보 동의서 증명서 확인서 자격증 한글 파일 문서 정보 강의 교육 행사 방송 프리랜서 주민 등록 면허 운전
    한국 서울 부산 대구 인천 광주 대전 울산 경기 강원 제주 전국 진행 소개 안내 신청 지원 선정 명단 목록 정리
    전문 분야 주제 내용 양성 과정 최신 신규 추가 변경 이전 이후 현재 기존 완료 예정 공유 전달 송부 회신 요청
    확인 검토 승인 수신 발신 제목 문의 연락 주소 성명 이름 성함 연도 상반기 하반기 정산 지급 강사료 원고료
    이용 수집 동의 가나 기본 고객 신규 지점
    계약 계약서 견적 견적서 사업자 등록증 사업자등록증 연락처 생년월일 소속 직위 전화 휴대폰 이메일 성별 한자 영문
    """.split()
)
_STOP_BY_LEN = sorted(STOPWORDS, key=len, reverse=True)

# 본문에서 이름 앞에 오는 표지와, 표지 바로 뒤에 올 수 있는 다른 표지
_CONTENT_LABELS = {
    "doc": [r"성\s*명", r"이\s*름", r"성\s*함"],
    "bank": [r"예\s*금\s*주\s*명?", r"고\s*객\s*명", r"성\s*명"],
    "id": [r"주\s*민\s*등\s*록\s*증", r"성\s*명"],
}
_SPACED = re.compile(r"(?<![가-힣])([가-힣])\s([가-힣])\s([가-힣])(?![가-힣])")
_SPACED2 = re.compile(r"(?<![가-힣])([가-힣])\s([가-힣])(?![가-힣])")


@dataclass
class NameCandidate:
    name: str
    score: int  # 3 높음 · 2 보통 · 1 낮음
    source: str  # 파일명 / 폴더명 / 본문 / 본문(OCR)


def name_score(token: str) -> int:
    """낱말이 한국 사람 이름일 가능성. 0이면 이름으로 보지 않는다."""
    if not re.fullmatch(r"[가-힣]{2,4}", token) or token in STOPWORDS:
        return 0
    if token[:2] in DOUBLE_SURNAMES and len(token) in (3, 4):
        return 3
    if token[0] not in SURNAMES:
        return 0
    return {3: 3, 2: 2, 4: 1}[len(token)]


def _strip_stopwords(token: str) -> list[str]:
    """낱말 앞뒤에 붙은 직함·서류명을 떼어 낸 후보들(뒤쪽을 먼저 뗀다)."""
    out = []
    cur = token
    changed = True
    while changed:  # 뒤에서 떼기: 홍길동교수 → 홍길동
        changed = False
        for w in _STOP_BY_LEN:
            if cur.endswith(w) and len(cur) > len(w):
                cur = cur[: -len(w)]
                out.append(cur)
                changed = True
                break
    changed = True
    while changed:  # 앞에서 떼기: 강사홍길동 → 홍길동
        changed = False
        for w in _STOP_BY_LEN:
            if cur.startswith(w) and len(cur) > len(w):
                cur = cur[len(w):]
                out.append(cur)
                changed = True
                break
    return out


def candidates_from_string(text: str, source: str) -> list[NameCandidate]:
    """파일명이나 폴더명 한 덩어리에서 이름 후보를 뽑는다(점수 높은 순)."""
    found: dict[str, int] = {}
    for token in re.findall(r"[가-힣]+", text or ""):
        stripped = _strip_stopwords(token)
        keep_whole = len(token) <= 4 and not (stripped and name_score(token) == 1)  # '소개자료' 같은 낱말 제외
        tries = ([token] if keep_whole else []) + stripped
        best = max(tries, key=name_score, default=None)  # 동점이면 앞의 것(덜 떼어 낸 것)
        if best and name_score(best):
            found[best] = max(found.get(best, 0), name_score(best))
    ranked = sorted(found.items(), key=lambda kv: -kv[1])
    return [NameCandidate(n, s, source) for n, s in ranked]


def name_from_content(text: str, kind: str) -> str | None:
    """본문에서 '성명: 홍길동', '예금주 홍길동' 같은 표지 뒤의 이름을 찾는다."""
    if not text:
        return None
    for label in _CONTENT_LABELS.get(kind, _CONTENT_LABELS["doc"]):
        for m in re.finditer(label, text):
            tail = text[m.end(): m.end() + 40]
            tail = _SPACED.sub(r"\1\2\3", tail)  # '홍 길 동' → '홍길동'
            tail = _SPACED2.sub(r"\1\2", tail)
            for token in re.findall(r"[가-힣]+", tail)[:4]:
                if name_score(token):
                    return token
                if token not in STOPWORDS and len(token) > 1:
                    break  # 표지도 이름도 아닌 낱말이 나오면 그 뒤는 보지 않는다
    if kind == "bank":
        m = re.search(r"([가-힣]{2,4})\s*님", text)
        if m and name_score(m.group(1)):
            return m.group(1)
    return None
