"""핵심 규칙 시험. 실행: python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from organizer.analyze import date_from_name  # noqa: E402
from organizer.classify import Page, hints_from_path, other_hint_from_path, segment_pages  # noqa: E402
from organizer.names import candidates_from_string, name_from_content  # noqa: E402
from organizer.config import Config  # noqa: E402
from organizer.plan import Row, pages_to_text, target_names, text_to_pages  # noqa: E402
from organizer.registry import Registry  # noqa: E402
from organizer.rrn import find_rrn, mask_rrn  # noqa: E402

RESUME = "이 력 서\n성 명 홍길동\n학력\n1998 가나대학교 졸업\n경력\n2004 다라방송 2010 2011 2015 2018"


def first_name(text):
    c = candidates_from_string(text, "파일명")
    return c[0].name if c else None


class RrnTest(unittest.TestCase):
    def test_find_variants(self):
        for text in ("800101-1234568", "8001011234568", "800101 - 1234568", "주민번호 800101 1234568 입니다"):
            self.assertEqual(len(find_rrn(text)), 1, text)

    def test_not_rrn(self):
        for text in ("010-1234-5678", "2004.03 ~ 2010.12", "계좌 110-123-456789", "801301-1234567", "800101-9234567"):
            self.assertEqual(find_rrn(text), [], text)

    def test_mask(self):
        masked, n = mask_rrn("가 800101-1234568 나 9009092345678")
        self.assertEqual((masked, n), ("가 800101-******* 나 900909-*******", 2))
        self.assertEqual(find_rrn(masked), [])


class NameTest(unittest.TestCase):
    def test_from_filename(self):
        cases = {
            "홍길동_이력서(최종)": "홍길동", "이력서_홍길동 교수": "홍길동", "홍길동이력서": "홍길동",
            "KBS 아나운서 김민수 프로필": "김민수", "강사랑 강사 이력서": "강사랑", "강사홍길동": "홍길동",
            "남궁민수통장사본": "남궁민수", "홍길동님 신분증": "홍길동", "2024 통장사본 선우은숙": "선우은숙",
        }
        for text, want in cases.items():
            self.assertEqual(first_name(text), want, text)

    def test_no_name(self):
        for text in ("이력서", "통장사본(최종)", "scan0001", "개인정보 수집 이용 동의서", "소개자료", "신분증 사본"):
            self.assertIsNone(first_name(text), text)

    def test_from_content(self):
        self.assertEqual(name_from_content("성 명  홍 길 동\n생년월일 1980", "doc"), "홍길동")
        self.assertEqual(name_from_content("성명(한글) 김영희 (한자) 金", "doc"), "김영희")
        self.assertEqual(name_from_content("가나은행\n예금주 이철수\n계좌번호 000", "bank"), "이철수")
        self.assertEqual(name_from_content("주민등록증\n박지민(朴)\n800101", "id"), "박지민")
        self.assertIsNone(name_from_content("성명 생년월일 주소", "doc"))


class ClassifyTest(unittest.TestCase):
    def segments(self, pages, hints=(), ext=".pdf", other_hint=""):
        return segment_pages([Page(i, t, s) for i, (t, s) in enumerate(pages)], list(hints), ext, other_hint)

    def kinds(self, pages, hints=(), ext=".pdf"):
        return [(s.kind, s.pages) for s in self.segments(pages, hints, ext)]

    def names(self, pages, hints=(), ext=".pdf", other_hint=""):
        return [(s.label or s.kind, s.pages) for s in self.segments(pages, hints, ext, other_hint)]

    def test_combined_file_is_split(self):
        pages = [(RESUME, False), ("주요 강의 내역이 이어집니다", False),
                 ("주민등록증 홍길동 800101-1234568 가나구청장", True), ("가나은행 예금주 홍길동 계좌번호 000", True)]
        self.assertEqual(self.kinds(pages), [("resume", [0, 1]), ("id", [2]), ("bank", [3])])

    def test_id_found_by_number_when_title_unreadable(self):
        self.assertEqual(self.kinds([("홍길동 800101-1234568 서울 가나구", True)]), [("id", [0])])

    def test_id_and_bank_on_one_page(self):
        text = "주민등록증 홍길동 800101-1234568 예금주 홍길동 계좌번호 000 보통예금"
        self.assertEqual(self.kinds([(text, True)]), [("id_bank", [0])])

    def test_resume_form_with_account_field_stays_resume(self):
        text = RESUME + "\n계좌번호 000-000 가나은행 예금주 홍길동\n주민등록번호 800101-1234568"
        self.assertEqual(self.kinds([(text, False)]), [("resume", [0])])

    def test_profile_and_resume(self):
        profile = "PROFILE\n아나운서 박지민\n2012 공채 2015 뉴스 2019 행사 2022 축제 2023 방송"
        self.assertEqual(self.kinds([(profile, False)]), [("profile", [0])])
        self.assertEqual(self.kinds([(profile, False)], hints=["resume"]), [("resume", [0])])
        self.assertEqual(self.kinds([("홍길동 소개 2020 2021 2022 2023 2024", False)], ext=".pptx"), [("profile", [0])])

    def test_photo_slide_inside_deck_joins_profile(self):
        pages = [("PROFILE 박지민 방송 경력", False), ("", True), ("2019 행사 2020 2021 2022 2023", False)]
        self.assertEqual(self.kinds(pages, ext=".pptx"), [("profile", [0, 1, 2])])

    def test_unreadable_scan_uses_filename_hint(self):
        self.assertEqual(self.kinds([("", True)], hints=["bank"]), [("bank", [0])])
        self.assertEqual(self.kinds([("", True)]), [("unknown", [0])])
        self.assertEqual(self.kinds([("주민등록증 가나구청장", True), ("", True)], hints=["id", "bank"]),
                         [("id", [0]), ("bank", [1])])

    def test_other_documents(self):
        self.assertEqual(self.names([("개인정보 수집·이용 동의서 본인은 동의합니다", False)]), [("개인정보동의서", [0])])

    def test_other_documents_are_split_by_name(self):
        consent = "개인정보 수집·이용 동의서\n수집 항목: 성명, 생년월일, 학력, 경력, 연락처, 계좌번호"  # 이력서 낱말이 들어 있는 서식
        pages = [(RESUME, False), (consent, False), ("위와 같이 동의합니다. 2024년 3월 15일 성명 홍길동", False),
                 ("강의 수락서\n성명 홍길동\n위 강의를 수락합니다", False), ("경 력 증 명 서\n위 사람은 근무하였음을 증명함", False)]
        self.assertEqual(self.names(pages), [("resume", [0]), ("개인정보동의서", [1, 2]), ("수락서", [3]), ("경력증명서", [4])])

    def test_scanned_form_with_number_and_account_is_not_id(self):
        accept = "성명 홍길동 주민등록번호 800101-1234568 은행 가나은행 계좌번호 000-000 예금주 홍길동 강의 수락서"
        self.assertEqual(self.names([(accept, True)]), [("수락서", [0])])
        # 신분증·통장 사본 자체는 그대로 신분증·통장이다
        self.assertEqual(self.names([("주민등록증 홍길동 800101-1234568 확인서 발급", True)]), [("id", [0])])

    def test_resume_listing_certificates_stays_resume(self):
        self.assertEqual(self.kinds([(RESUME + "\n자격증 스피치지도사 수료증", False)]), [("resume", [0])])

    def test_unknown_document_is_saved_as_etc(self):
        (seg,) = self.segments([("안내문 본문만 있는 글", False)])
        self.assertEqual((seg.kind, seg.label), ("other", "기타"))
        self.assertTrue(seg.soft_flags)

    def test_filename_names_unreadable_or_plain_document(self):
        self.assertEqual(self.names([("", True)], other_hint="수락서"), [("수락서", [0])])
        self.assertEqual(self.names([("본인은 위 내용을 수락합니다", False)], other_hint="수락서"), [("수락서", [0])])
        self.assertEqual(other_hint_from_path("홍길동 강의 수락서(서명본)", []), "수락서")
        self.assertEqual(other_hint_from_path("scan01", ["개인정보 동의서"]), "개인정보동의서")

    def test_hints(self):
        self.assertEqual(hints_from_path("홍길동 통장사본", []), ["bank"])
        self.assertEqual(hints_from_path("홍길동", ["신분증", "2024"]), ["id"])
        self.assertEqual(hints_from_path("홍길동 CV", []), ["resume"])
        self.assertEqual(hints_from_path("사업자등록증", []), [])


class PageRangeTest(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(pages_to_text([0, 1, 2, 4]), "1-3,5")
        self.assertEqual(text_to_pages("1-3, 5", 5), [0, 1, 2, 4])

    def test_out_of_range(self):
        for bad in ("0", "4-6", "3-2", ""):
            with self.assertRaises(ValueError):
                text_to_pages(bad, 5)


class VersionTest(unittest.TestCase):
    def test_date_from_filename(self):
        cases = {"홍길동 이력서(2024.03.15)": "2024-03-15", "이력서_홍길동_240315": "2024-03-15", "이력서 2023년 5월": "2023-05-01",
                 "이력서_2022": "2022-01-01", "이력서 최종": "", "이력서 800101 홍길동": "", "통장 110-123-456789": ""}
        for name, want in cases.items():
            self.assertEqual(date_from_name(name), want, name)

    def test_versions_follow_document_date(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            cfg = Config(input=Path(td) / "in", output=Path(td) / "out")
            registry = Registry(cfg)

            def row(kind, day, name="홍길동", label=""):
                return Row("Y", name, "", kind, "x.pdf", "1", 1, label=label, date=day)

            rows = [row("resume", "2024-03-15"), row("resume", "2022-01-01"), row("resume", "2023-06-01"),
                    row("bank", ""), row("bank", ""), row("other", "", label="수락서"), row("resume", "2020-01-01", "김영희"),
                    Row("N", "홍길동", "", "resume", "y.pdf", "1", 1, date="2025-01-01")]
            ids = registry.assign([(r.name, r.tag) for r in rows])
            names = target_names(cfg, registry, ids, rows)
            self.assertEqual(names, [
                "L002-홍길동-이력서-v3.pdf", "L002-홍길동-이력서-v1.pdf", "L002-홍길동-이력서-v2.pdf",
                "L002-홍길동-통장사본.pdf", "L002-홍길동-통장사본-2.pdf", "L002-홍길동-수락서.pdf",
                "L001-김영희-이력서.pdf", ""])
            # 이미 한 건 저장돼 있으면 다음 번호부터
            folder = cfg.output / "L001-김영희"
            folder.mkdir(parents=True)
            (folder / "L001-김영희-이력서.pdf").write_bytes(b"x")
            self.assertEqual(target_names(cfg, registry, ids, [row("resume", "2024-01-01", "김영희")]), ["L001-김영희-이력서-v2.pdf"])


class ShrinkTest(unittest.TestCase):
    def test_large_scan_is_reduced_and_small_file_untouched(self):
        import tempfile

        import pymupdf
        from PIL import Image

        from organizer.shrink import shrink_pdf

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "큰 스캔.pdf"
            Image.effect_noise((2480, 3508), 20).convert("RGB").save(path, resolution=300, quality=95)
            with pymupdf.open(path) as doc:  # 글자층이 있는 쪽을 하나 붙여 글자가 유지되는지 본다
                doc.new_page().insert_text((72, 100), "resume text layer")
                doc.save(Path(td) / "with-text.pdf")
            path = Path(td) / "with-text.pdf"
            before = path.stat().st_size
            result = shrink_pdf(path, 1024 * 1024)
            self.assertIsNotNone(result)
            self.assertEqual(result[0], before)
            self.assertLess(path.stat().st_size, before * 0.7)
            with pymupdf.open(path) as doc:
                self.assertEqual(doc.page_count, 2)
                self.assertIn("resume text layer", doc[1].get_text())
            self.assertEqual([p.name for p in Path(td).iterdir() if "줄" in p.name], [])
            self.assertIsNone(shrink_pdf(path, 100 * 1024 * 1024))  # 제한보다 작으면 그대로
            self.assertIsNone(shrink_pdf(path, 0))  # 0이면 기능 끔


if __name__ == "__main__":
    unittest.main()
