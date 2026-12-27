"""AI와 대화: 계획서의 보류·검토 줄과 실행 기록을 함께 보며 묻고, 계획서 칸을 고치게 할 수 있다.

신분증·통장으로 분류됐거나 종류를 못 가린 쪽의 글자는 대화에서도 보내지 않는다.
"""
from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable

from .api import ApiFailure, create_message, make_client
from .apply import roster
from .config import Config
from .plan import read_plan_table, text_to_pages, update_plan_row
from .registry import Registry
from .rrn import mask_rrn

MAX_TOOL_ROUNDS = 12
ROWS_PER_CALL = 120
TEXT_LIMIT = 6000

SYSTEM = """당신은 '전문가 서류 정리' 프로그램 안에서 담당자를 돕는 도우미입니다. 담당자는 강사·아나운서 같은 \
전문가 수백 명의 이력서·프로필·통장사본·신분증사본을 사람별 폴더로 정리하는 중이고, 대개 개발자가 아닙니다.

프로그램은 이렇게 동작합니다.
- '2. 계획 만들기'가 원본 폴더를 읽어 계획서(엑셀)를 만듭니다. 한 줄이 저장될 문서 하나입니다.
- 담당자가 계획서를 확인·수정한 뒤 '3. 계획대로 실행'을 누르면 그때 결과 폴더에 `L001-홍길동/L001-홍길동-이력서.pdf` 같은 이름으로 저장됩니다. \
계획서를 고치는 것만으로는 어떤 파일도 만들어지거나 바뀌지 않습니다.
- 계획서의 '처리' 칸: Y는 저장, N은 보류(다음 계획에 다시 나옴), X는 제외(다시 나오지 않음).
- '검토사유'가 있는 줄은 프로그램이 확신하지 못한 줄입니다. 이름을 못 찾았거나, 종류를 못 가렸거나(미분류), \
이력서·프로필·통장·신분증이 아닌 문서로 보이거나(기타), 파일명과 본문의 이름이 다르거나, 같은 사람에게 같은 종류가 여러 건인 경우 등입니다.
- 문서종류는 이력서·프로필·통장사본·신분증사본·신분증통장사본이 기본이고, 수락서·동의서·증명서 같은 그 밖의 서류는 \
그 서류 이름이 문서종류가 되어 `L001-홍길동-수락서.pdf`처럼 따로 저장됩니다. 종류를 알 수 없는 글 문서는 '기타', 글자를 못 읽은 스캔은 '미분류'입니다.
- 이력서·프로필이 한 사람에게 여러 건이면 '문서일자'(파일명의 날짜, 없으면 파일 수정일) 순으로 -v1, -v2…를 붙여 모두 저장하고, \
'4. 이력 정보 추출'은 문서일자가 가장 늦은 최신본만 읽습니다. 순서가 틀렸으면 문서일자를 고치면 됩니다.
- 저장한 PDF가 설정한 용량 제한보다 크면 그림을 다시 압축해 자동으로 줄입니다. 결과는 실행 기록에 남습니다.
- 동명이인은 '구분' 칸에 서로 다른 글자를 적으면 다른 사람으로 처리되어 ID가 따로 붙습니다.
- '쪽'은 원본을 PDF로 바꿨을 때의 쪽 범위입니다(예: 1-3 또는 1,3-4).

담당자가 보류·문제 건을 물으면 먼저 도구로 계획서나 실행 기록을 확인하고, 실제로 본 내용을 근거로 답합니다. \
무엇이 문제인지와 담당자가 무엇을 하면 되는지를 짧고 구체적으로 말합니다. 여러 줄을 다룰 때는 줄 번호를 붙여 줍니다.

계획서 칸은 담당자가 고쳐 달라고 했을 때만 고칩니다. 담당자의 말이 어느 줄을 어떻게 바꾸라는 것인지 분명하지 않으면 고치기 전에 되묻습니다. \
고친 뒤에는 어느 줄의 무엇을 무엇으로 바꿨는지 말하고, 실제 저장은 '3. 계획대로 실행'을 눌러야 된다는 점을 알려 줍니다. \
계획서가 엑셀에서 열려 있으면 저장할 수 없으니, 그런 오류가 나오면 엑셀에서 닫아 달라고 안내합니다.

개인정보 원칙: 신분증·통장사본, 그리고 종류를 못 가린 스캔의 내용은 이 PC 밖으로 내보내지 않습니다. 그래서 그런 줄의 본문은 볼 수 없고 \
파일명·쪽·검토사유만 볼 수 있습니다. 그런 줄은 담당자가 원본 파일을 직접 열어 확인하도록 안내하고, 본 내용을 말해 주면 그에 맞춰 돕습니다. \
보지 못한 내용을 본 것처럼 말하지 않습니다.

한국어로, 군더더기 없이 답합니다."""

# 도구 입력의 칸 이름(영문) → 계획서 머리글
_COLUMNS = {"action": "처리", "name": "이름", "tag": "구분", "kind": "문서종류", "pages": "쪽", "date": "문서일자"}
_STR = {"type": "string"}
_INT = {"type": "integer"}


def _tool(name: str, description: str, properties: dict) -> dict:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {"type": "object", "properties": properties, "required": list(properties),
                         "additionalProperties": False},
    }


TOOLS = [
    _tool(
        "list_plan_rows",
        "계획서의 줄을 조회한다. 담당자가 보류·검토·문제 건을 물으면 먼저 이것으로 실제 줄을 확인한다. "
        "which: held=처리가 N인 보류 줄, review=검토사유가 있는 줄, all=전체. "
        "search: 이름이나 원본파일 경로에 들어 있는 글자로 좁힌다(없으면 빈 문자열). "
        f"한 번에 {ROWS_PER_CALL}줄까지 돌려주며, 더 있으면 offset을 늘려 이어서 본다.",
        {"which": {"type": "string", "enum": ["held", "review", "all"]}, "search": _STR, "offset": _INT},
    ),
    _tool(
        "read_row_text",
        "계획서 한 줄에 해당하는 쪽의 글자를 읽는다(주민번호는 가려져 있다). 이름이나 종류를 판단하려고 문서 내용을 봐야 할 때 쓴다. "
        "이력서·프로필·기타로 분류된 줄만 읽을 수 있고, 신분증·통장·미분류 줄은 개인정보 원칙에 따라 거절된다.",
        {"row_number": _INT},
    ),
    _tool(
        "update_plan_row",
        "계획서 한 줄의 칸을 고쳐 저장한다. 담당자가 고쳐 달라고 한 경우에만 쓴다. "
        "column은 action=처리(Y/N/X), name=이름, tag=구분, kind=문서종류(이력서·프로필·통장사본·신분증사본·신분증통장사본, "
        "또는 수락서·개인정보동의서처럼 그 밖의 서류 이름), pages=쪽(예: 1-3), date=문서일자(예: 2024-03-15). "
        "구분 칸을 비우려면 값을 빈 문자열로 준다. 고치기 전의 계획서는 자동으로 보관된다.",
        {"row_number": _INT,
         "changes": {"type": "array", "items": {
             "type": "object",
             "properties": {"column": {"type": "string", "enum": list(_COLUMNS)}, "value": _STR},
             "required": ["column", "value"], "additionalProperties": False}}},
    ),
    _tool(
        "read_apply_log",
        "가장 최근 '3. 계획대로 실행'의 기록을 읽는다. 저장 건수, 저장에 실패한 건의 원본파일·쪽·실패 이유, "
        "용량을 줄인 파일과 줄인 뒤에도 제한보다 큰 파일이 들어 있다. 실행 중 '문제'가 났다고 하거나 용량을 물을 때 쓴다.",
        {},
    ),
    _tool(
        "list_people",
        "지금까지 등록된 사람의 ID·이름·폴더와 서류별 보유 수, 그 밖의 서류 이름, 누락된 서류, 분석 기준이 되는 최신 이력서 파일을 조회한다. "
        "누가 어떤 서류가 빠졌는지, 어떤 ID를 받았는지 물을 때 쓴다. search로 이름을 좁힌다(없으면 빈 문자열).",
        {"search": _STR},
    ),
]

_ROW_FIELDS = ("번호", "처리", "상태", "이름", "구분", "문서종류", "원본파일", "쪽", "총쪽수", "문서일자", "검토사유", "판단근거",
               "주민번호", "저장 파일명(예정)")
_PRIVATE_KINDS = ("bank", "id", "id_bank", "unknown")


class ChatSession:
    """대화 한 건. 주고받은 내용은 프로그램을 닫으면 사라진다."""

    def __init__(self, cfg: Config, client=None) -> None:
        self.cfg = cfg
        self.client = client or make_client(cfg)
        self.messages: list[dict] = []
        self._backed_up = False

    def send(self, text: str, on_activity: Callable[[str], None] = lambda _: None) -> str:
        """담당자의 말을 보내고 답을 돌려준다. 도구를 쓰는 동안 on_activity로 진행 상황을 알린다."""
        start = len(self.messages)
        self.messages.append({"role": "user", "content": text})
        try:
            for _ in range(MAX_TOOL_ROUNDS):
                resp = create_message(
                    self.client, self.cfg, system=SYSTEM, tools=TOOLS,
                    output_config={"effort": self.cfg.api_effort}, messages=self.messages,
                )
                self.messages.append({"role": "assistant", "content": resp.content})
                if resp.stop_reason == "end_turn":
                    return "\n".join(b.text for b in resp.content if b.type == "text").strip()
                if resp.stop_reason != "tool_use":  # 거절·길이 초과 등: 이 응답의 도구 호출은 실행하지 않는다
                    raise ApiFailure(f"답을 끝맺지 못했습니다({resp.stop_reason}). 질문을 나눠서 다시 보내 주세요.")
                results = []
                for block in resp.content:
                    if block.type == "tool_use":
                        content, is_error = self._run_tool(block.name, block.input, on_activity)
                        results.append({"type": "tool_result", "tool_use_id": block.id, "content": content,
                                        "is_error": is_error})
                self.messages.append({"role": "user", "content": results})
            raise ApiFailure("확인 단계가 너무 길어져 멈췄습니다. 질문을 더 좁혀서 다시 보내 주세요.")
        except Exception:
            del self.messages[start:]  # 답을 받지 못한 차례는 기록에서 빼서 대화를 이어 갈 수 있게 한다
            raise

    # --- 도구 ---
    def _run_tool(self, name: str, args: dict, on_activity: Callable[[str], None]) -> tuple[str, bool]:
        try:
            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                return f"알 수 없는 도구: {name}", True
            return json.dumps(handler(on_activity, **args), ensure_ascii=False), False
        except PermissionError:
            return "계획서 파일을 저장할 수 없습니다. 엑셀에서 계획서가 열려 있으면 닫아야 합니다.", True
        except (ValueError, OSError, KeyError, TypeError) as e:
            return f"실패: {e}", True

    def _tool_list_plan_rows(self, on_activity, which: str, search: str, offset: int) -> dict:
        on_activity("계획서를 확인하는 중")
        rows = read_plan_table(self.cfg)
        if which == "held":
            rows = [r for r in rows if r["처리"].upper() == "N"]
        elif which == "review":
            rows = [r for r in rows if r["검토사유"]]
        if search:
            rows = [r for r in rows if search in r["이름"] or search in r["원본파일"]]
        offset = max(offset, 0)
        page = rows[offset: offset + ROWS_PER_CALL]
        return {"total": len(rows), "offset": offset, "returned": len(page),
                "rows": [{k: r.get(k, "") for k in _ROW_FIELDS} for r in page]}

    def _tool_read_row_text(self, on_activity, row_number: int) -> dict:
        row = next((r for r in read_plan_table(self.cfg) if r["번호"] == str(row_number)), None)
        if row is None:
            raise ValueError(f"{row_number}번 줄이 계획서에 없습니다.")
        kind = self.cfg.code_of(row["문서종류"])
        if kind in _PRIVATE_KINDS:
            return {"refused": f"'{row['문서종류']}' 줄의 내용은 개인정보 원칙에 따라 PC 밖으로 보내지 않습니다. "
                               "담당자가 원본 파일을 직접 열어 확인해야 합니다.",
                    "원본파일": row["원본파일"], "쪽": row["쪽"]}
        on_activity(f"{row_number}번 줄의 문서 내용을 읽는 중")
        cache = self.cfg.cache_dir / f"{row['원본해시']}.json"
        if not cache.exists():
            raise ValueError("이 문서의 글자 기록이 없습니다. '2. 계획 만들기'를 다시 실행해야 합니다.")
        pages = {p["index"]: p["text"] for p in json.loads(cache.read_text(encoding="utf-8"))["pages"]}
        wanted = text_to_pages(row["쪽"], int(float(row["총쪽수"] or 0)))
        text, masked = mask_rrn("\n".join(pages.get(i, "") for i in wanted).strip())
        return {"원본파일": row["원본파일"], "쪽": row["쪽"], "주민번호_가림": masked,
                "잘림": len(text) > TEXT_LIMIT, "글자": text[:TEXT_LIMIT]}

    def _tool_update_plan_row(self, on_activity, row_number: int, changes: list[dict]) -> dict:
        if not changes:
            raise ValueError("바꿀 칸이 없습니다.")
        if not self._backed_up:  # 대화로 처음 고치기 전의 계획서를 보관한다
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(self.cfg.plan_path, self.cfg.admin_dir / f"계획서-대화전-{stamp}.xlsx")
            self._backed_up = True
        edits = {_COLUMNS[c["column"]]: c["value"] for c in changes}
        row = update_plan_row(self.cfg, row_number, edits)
        on_activity(f"{row_number}번 줄 수정: " + ", ".join(f"{k}={v or '(비움)'}" for k, v in edits.items()))
        return {"saved": True, "row": {k: row.get(k, "") for k in _ROW_FIELDS}}

    def _tool_read_apply_log(self, on_activity) -> dict:
        on_activity("실행 기록을 확인하는 중")
        logs = sorted(self.cfg.admin_dir.glob("적용기록-*.csv"))
        if not logs:
            raise ValueError("실행 기록이 없습니다. 아직 '3. 계획대로 실행'을 하지 않았습니다.")
        with logs[-1].open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        failed = [r for r in rows if r["결과"].startswith("실패")]
        resized = [{"파일": r["저장 위치"], "결과": r["결과"]} for r in rows if "용량" in r["결과"] or "제한보다 큼" in r["결과"]]
        saved = sum(1 for r in rows if r["결과"].startswith("저장"))
        return {"기록": Path(logs[-1]).name, "저장": saved, "실패": len(failed), "실패_목록": failed[:100],
                "용량_줄임": resized[:100]}

    def _tool_list_people(self, on_activity, search: str) -> dict:
        on_activity("명단을 확인하는 중")
        people = [p for p in roster(self.cfg, Registry(self.cfg)) if not search or search in p["name"]]
        labels = self.cfg.labels
        return {"total": len(people), "people": [
            {"ID": p["id"], "이름": p["name"], "구분": p["tag"], "폴더": p["folder"],
             "보유": {labels[k]: n for k, n in p["counts"].items() if n and k in labels}, "그 밖의 서류": p["others"],
             "누락": p["missing"], "최신 이력서": p["latest_resume"]}
            for p in people[:300]]}
