"""핵심 규칙 시험. 실행: python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from organizer.classify import Page, hints_from_path, segment_pages  # noqa: E402
from organizer.names import candidates_from_string, name_from_content  # noqa: E402
from organizer.plan import pages_to_text, text_to_pages  # noqa: E402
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
    def kinds(self, pages, hints=(), ext=".pdf"):
        segs = segment_pages([Page(i, t, s) for i, (t, s) in enumerate(pages)], list(hints), ext)
        return [(s.kind, s.pages) for s in segs]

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
        self.assertEqual(self.kinds([("개인정보 수집·이용 동의서 본인은 동의합니다", False)]), [("other", [0])])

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


if __name__ == "__main__":
    unittest.main()
