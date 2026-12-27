"""대화 도구 시험: 개인정보 거절, 계획서 수정 검증. 실행: python -m unittest discover tests"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from organizer.api import ApiFailure  # noqa: E402
from organizer.chat import TOOLS, ChatSession  # noqa: E402
from organizer.config import Config  # noqa: E402
from organizer.plan import Row, read_plan_table, write_plan  # noqa: E402
from organizer.registry import Registry  # noqa: E402

NS = types.SimpleNamespace


class FakeClient:
    """정해 둔 답을 차례로 돌려주는 가짜 API."""

    def __init__(self, script):
        self.script, self.requests = list(script), []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        content, stop = self.script.pop(0)
        return NS(content=content, stop_reason=stop)


def use(n, name, **inputs):
    return NS(type="tool_use", id=f"t{n}", name=name, input=inputs)


class ChatToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = Config(input=root / "in", output=root / "out")
        self.cfg.cache_dir.mkdir(parents=True)
        rows = [
            Row("Y", "홍길동", "", "resume", "홍길동/이력서.pdf", "1-2", 2, sha1="aaa"),
            Row("N", "", "", "unknown", "scan0001.pdf", "1", 1, ["문서 종류를 가리지 못함"], sha1="bbb"),
            Row("Y", "홍길동", "", "id", "홍길동/신분증.jpg", "1", 1, sha1="ccc"),
            Row("N", "", "", "other", "동의서.pdf", "1", 1, ["기타"], sha1="ddd"),
        ]
        write_plan(self.cfg, rows, Registry(self.cfg))
        for sha, text in (("aaa", "이력서 성명 홍길동 주민번호 800101-1234568"), ("bbb", "비밀 800101-1234568"), ("ccc", "주민등록증"),
                          ("ddd", "동의서 본문")):
            pages = [{"index": i, "text": text, "scanned": False} for i in range(2)]
            (self.cfg.cache_dir / f"{sha}.json").write_text(json.dumps({"pages": pages, "total": 2}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def ask(self, *calls):
        client = FakeClient([(list(calls), "tool_use"), ([NS(type="text", text="답")], "end_turn")])
        chat = ChatSession(self.cfg, client=client)
        self.assertEqual(chat.send("질문"), "답")
        return [(json.loads(r["content"]) if not r["is_error"] else r["content"], r["is_error"])
                for r in chat.messages[-2]["content"]]

    def test_tool_schemas_are_strict(self):
        for tool in TOOLS:
            schema = tool["input_schema"]
            self.assertTrue(tool["strict"])
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]))

    def test_list_held_rows(self):
        (result, _), = self.ask(use(1, "list_plan_rows", which="held", search="", offset=0))
        self.assertEqual([r["원본파일"] for r in result["rows"]], ["scan0001.pdf", "동의서.pdf"])
        self.assertNotIn("원본해시", result["rows"][0])

    def test_private_rows_are_never_read(self):
        results = self.ask(use(1, "read_row_text", row_number=2), use(2, "read_row_text", row_number=3))
        for result, _ in results:
            self.assertIn("refused", result)
            self.assertNotIn("글자", result)

    def test_resume_text_is_masked(self):
        (result, _), = self.ask(use(1, "read_row_text", row_number=1))
        self.assertIn("800101-*******", result["글자"])
        self.assertNotIn("1234568", result["글자"])

    def test_update_row_and_backup(self):
        changes = [{"column": "kind", "value": "통장사본"}, {"column": "name", "value": "서 지원"},
                   {"column": "action", "value": "y"}]
        (result, is_error), = self.ask(use(1, "update_plan_row", row_number=2, changes=changes))
        self.assertFalse(is_error)
        row = read_plan_table(self.cfg)[1]
        self.assertEqual((row["처리"], row["이름"], row["문서종류"]), ("Y", "서지원", "통장사본"))
        self.assertEqual(len(list(self.cfg.admin_dir.glob("계획서-대화전-*.xlsx"))), 1)

    def test_other_document_name_and_date_can_be_set(self):
        changes = [{"column": "kind", "value": "강의 수락서"}, {"column": "name", "value": "홍길동"},
                   {"column": "action", "value": "Y"}, {"column": "date", "value": "2024-03-15"}]
        (_, is_error), = self.ask(use(1, "update_plan_row", row_number=4, changes=changes))
        self.assertFalse(is_error)
        row = read_plan_table(self.cfg)[3]
        self.assertEqual((row["처리"], row["문서종류"], row["문서일자"]), ("Y", "강의수락서", "2024-03-15"))

    def test_invalid_updates_are_rejected(self):
        results = self.ask(
            use(1, "update_plan_row", row_number=4, changes=[{"column": "action", "value": "Y"}]),  # 이름이 없음
            use(2, "update_plan_row", row_number=1, changes=[{"column": "pages", "value": "1-9"}]),
            use(3, "update_plan_row", row_number=99, changes=[{"column": "name", "value": "가"}]),
            use(4, "update_plan_row", row_number=2, changes=[{"column": "action", "value": "Y"}]),  # 이름·종류 없음
            use(5, "update_plan_row", row_number=1, changes=[{"column": "date", "value": "2024/3/15"}]),
        )
        self.assertTrue(all(is_error for _, is_error in results))
        rows = read_plan_table(self.cfg)
        self.assertEqual([r["처리"] for r in rows], ["Y", "N", "Y", "N"])
        self.assertEqual(rows[0]["쪽"], "1-2")

    def test_failed_turn_is_rolled_back(self):
        chat = ChatSession(self.cfg, client=FakeClient([([NS(type="text", text="...")], "refusal")]))
        with self.assertRaises(ApiFailure):
            chat.send("질문")
        self.assertEqual(chat.messages, [])


if __name__ == "__main__":
    unittest.main()
