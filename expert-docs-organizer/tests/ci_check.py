"""빌드한 exe가 만든 계획서·결과 폴더를 확인한다. 사용: python tests/ci_check.py <결과폴더> plan|apply"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import load_workbook

out, stage = Path(sys.argv[1]), sys.argv[2]
ws = load_workbook(out / "계획서.xlsx")["계획"]
rows = [dict(zip([c.value for c in ws[1]], r, strict=True)) for r in ws.iter_rows(min_row=2, values_only=True)]
for r in rows:
    print(f"{r['처리']} {r['이름'] or '-'} {r['문서종류']} [{r['쪽']}] {r['문서일자']} {r['원본파일']} | {r['검토사유'] or ''}")


def has(name: str, kind: str, pages: str, day: str = "") -> bool:
    return any(r["이름"] == name and r["문서종류"] == kind and str(r["쪽"]) == pages and (not day or r["문서일자"] == day)
               for r in rows)


# OCR 없이도(글자층·파일명만으로) 맞아야 하는 것들
expected = [
    ("김영희", "이력서", "1-2"), ("김영희", "개인정보동의서", "5-6"),  # 통합 파일에서 동의서 두 쪽이 따로 나뉜다
    ("박지민", "이력서", "1-2", "2022-01-01"), ("박지민", "이력서", "1-2", "2024-03-15"),  # 이력서 두 판
    ("박지민", "프로필", "1"), ("홍길동", "이력서", "1-2"), ("홍길동", "수락서", "1"), ("한가람", "통장사본", "1"),
]
missing = [e for e in expected if not has(*e)]
if missing:
    sys.exit(f"계획서에 없는 줄: {missing}")
if not any(r["이름"] == "홍길동" and "검출" in str(r["주민번호"] or "") for r in rows):
    sys.exit("홍길동 이력서의 주민번호 검출 표시가 없음")
auto = sum(1 for r in rows if r["상태"] == "자동")
print(f"계획 {len(rows)}줄 · 자동 {auto}줄")
if stage == "apply":
    files = {p.name.split("-", 1)[1]: p for p in out.rglob("*.pdf") if "_관리" not in p.parts}
    print("\n".join(sorted(files)))
    for want in ("김영희-이력서.pdf", "김영희-개인정보동의서.pdf", "박지민-이력서-v1.pdf", "박지민-이력서-v2.pdf",
                 "박지민-프로필.pdf", "홍길동-수락서.pdf", "한가람-통장사본.pdf"):
        if want not in files:
            sys.exit(f"저장되지 않음: {want}")
    size = files["한가람-통장사본.pdf"].stat().st_size
    print(f"한가람 통장사본 {size / 1024 / 1024:.1f}MB (원본 약 5.3MB, 제한 5MB)")
    if size > 4.5 * 1024 * 1024:
        sys.exit("용량이 큰 파일이 줄지 않음")
    if not (out / "명단.xlsx").exists():
        sys.exit("명단.xlsx 없음")
print("확인 통과")
