import unittest
from unittest.mock import patch

from main import MAX_FIELD_VALUE, build_payloads, chunk_text_blocks, parse_post

URL = "https://cyphers.nexon.com/article/update/topic/123"
HTML = """<title>게임 홈페이지</title><h1>사이트 이름</h1>
<div class="board_view">
<div class="board_view_tit"><ul><li>12월 17일 정기점검 업데이트</li></ul></div>
<div class="board_view_con">
<h1>UPDATE. 64비트 클라이언트 적용</h1>
<h2>환경 개선</h2><h3>* <b>64비트</b>와 DirectX 11 지원<br>* 로딩 속도 개선</h3>
<h2>기타</h2><h3>* 전체 화면 모드 제거</h3>
<h1>SYSTEM. 시스템</h1><h3>* 이벤트 종료 <a href="/event">안내 보기</a></h3>
<h1>BALANCE. 전장 밸런스</h1><h2>역할군 고정 버프</h2>
<div class="txc-textbox"><h3>◎ 개발자 코멘트<br>역할군 전반에 걸쳐 적용되는 이번 업데이트의 의도를 설명하는 전체 코멘트입니다.</h3></div>
<table><tr><th>테스트 캐릭터</th><td>테스트 스킬(R)<br>- 대미지 증가<br>
<div>◎ 개발자 코멘트<br>특정 캐릭터에 대해서만 적용되는 데미지 조정의 이유를 설명하는 문장입니다.</div>
</td></tr></table>
<h1>ETC. 버그 수정 및 개선 사항</h1><h3>* 마우스 감도 수정</h3>
</div></div>"""


class PatchNoteTests(unittest.TestCase):
    def parse(self, html=HTML):
        with patch("main.fetch_html", return_value=html):
            return parse_post(URL)

    def cards(self, html=HTML):
        return [p["embeds"][0] for p in build_payloads(self.parse(html))]

    def test_client_and_system_output(self):
        first, *rest = self.cards()
        self.assertEqual(first["title"], "12월 17일 정기점검 업데이트")
        client = "\n".join(f["value"] for f in first["fields"])
        self.assertIn("64비트와 DirectX 11 지원", client)
        self.assertIn("로딩 속도 개선", client)
        self.assertIn("전체 화면 모드 제거", client)
        system = next(c for c in rest if c["title"] == "SYSTEM. 시스템")
        self.assertIn("- 이벤트 종료 [안내 보기](https://cyphers.nexon.com/event)", system["fields"][0]["value"])
        self.assertNotIn("전체 화면 모드", rest[-1]["fields"][0]["value"])

    def test_only_outside_table_comments_get_separate_card(self):
        cards = self.cards()
        notes = next(c for c in cards if c["title"] == "개발자 코멘트")
        self.assertIn("역할군 전반에 걸쳐", notes["fields"][0]["value"])
        self.assertNotIn("특정 캐릭터에 대해서만", notes["fields"][0]["value"])
        detail = next(c for c in cards if c["title"] == "BALANCE. 전장 밸런스")
        self.assertEqual(detail["fields"][0]["name"], "테스트 캐릭터")
        self.assertIn("특정 캐릭터에 대해서만", detail["fields"][0]["value"])

    def test_unknown_sections_and_extra_table_columns(self):
        extra = """<h1>FEATURE. 새로운 종류</h1><h2>새 분류</h2>
        <p>알림에 처음 등장하는 본문과 이용약관 변경 안내</p>
        <table><tr><th rowspan="2">신규 아이템</th><td>변경 전 100</td><td>변경 후 200</td></tr>
        <tr><td>추가 조건</td><td>세 번째 열도 포함</td></tr></table>
        <div><img src="/sample.png" alt="설명 그림"></div>"""
        cards = self.cards(HTML.replace("<h1>SYSTEM.", extra + "<h1>SYSTEM."))
        feature = next(c for c in cards if c["title"] == "FEATURE. 새로운 종류")
        body = "\n".join(f["value"] for f in feature["fields"])
        for expected in ("처음 등장", "이용약관 변경 안내", "변경 전 100", "변경 후 200", "추가 조건",
                         "세 번째 열도 포함", "[설명 그림](https://cyphers.nexon.com/sample.png)"):
            self.assertIn(expected, body)
        self.assertEqual([f["name"] for f in feature["fields"]].count("신규 아이템"), 2)

    def test_unknown_long_section_is_not_truncated(self):
        extra = "<h1>NEW. 공지</h1><p>" + "가" * 4500 + "마지막 문장</p>"
        cards = self.cards(HTML.replace("<h1>SYSTEM.", extra + "<h1>SYSTEM."))
        fields = [f["value"] for c in cards if c["title"] == "NEW. 공지" for f in c["fields"]]
        self.assertEqual("".join(fields), "가" * 4500 + "마지막 문장")
        self.assertTrue(all(len(f) <= MAX_FIELD_VALUE for f in fields))

    def test_update_without_client_section(self):
        old = HTML[:HTML.index("<h1>UPDATE.")] + HTML[HTML.index("<h1>SYSTEM."):]
        self.assertIn("이벤트 종료", self.cards(old)[0]["fields"][0]["value"])

    def test_long_paragraph_is_not_truncated(self):
        paragraph = "가" * (MAX_FIELD_VALUE * 2 + 10)
        chunks = chunk_text_blocks([paragraph], MAX_FIELD_VALUE)
        self.assertEqual("".join(chunks), paragraph)
        self.assertTrue(all(0 < len(c) <= MAX_FIELD_VALUE for c in chunks))


if __name__ == "__main__":
    unittest.main()
