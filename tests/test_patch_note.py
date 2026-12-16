import unittest
from unittest.mock import patch

from main import PATCH_CONTENT_LIMIT, build_payloads, parse_post, patch_message_size, send_post_to_discord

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


    def messages(self, html=HTML):
        return [p["content"] for p in build_payloads(self.parse(html))]

    def test_client_and_system_output(self):
        body = "\n".join(self.messages())
        self.assertTrue(body.startswith("# 12월 17일 정기점검 업데이트"))
        self.assertIn(f"[공식 패치노트 원문]({URL})", body)
        self.assertIn("## UPDATE. 64비트 클라이언트 적용\n### 환경 개선", body)
        self.assertIn("> - 64비트와 DirectX 11 지원", body)
        self.assertIn("> - 로딩 속도 개선", body)
        self.assertIn("> - 전체 화면 모드 제거", body)
        self.assertIn("## SYSTEM. 시스템\n> - 이벤트 종료 [안내 보기](https://cyphers.nexon.com/event)", body)

    def test_only_general_notes_are_separate(self):
        body = "\n".join(self.messages())
        notes = body.split("## 개발자 코멘트", 1)[1].split("## BALANCE.", 1)[0]
        self.assertIn("역할군 전반에 걸쳐", notes)
        self.assertNotIn("특정 캐릭터에 대해서만", notes)
        detail = body.split("### 테스트 캐릭터", 1)[1]
        self.assertIn("특정 캐릭터에 대해서만", detail)
        self.assertEqual(body.count("특정 캐릭터에 대해서만"), 1)

    def test_unknown_sections_and_extra_table_columns(self):
        extra = """<h1>FEATURE. 새로운 종류</h1><h2>새 분류</h2>
        <p>알림에 처음 등장하는 본문과 이용약관 변경 안내</p>
        <table><tr><th rowspan="2">신규 아이템</th><td>변경 전 100</td><td>변경 후 200</td></tr>
        <tr><td>추가 조건</td><td>세 번째 열도 포함</td></tr></table>
        <div><img src="/sample.png" alt="설명 그림"></div>"""
        body = "\n".join(self.messages(HTML.replace("<h1>SYSTEM.", extra + "<h1>SYSTEM.")))
        for expected in ("## FEATURE. 새로운 종류", "처음 등장", "이용약관 변경 안내",
                         "변경 전 100", "변경 후 200", "추가 조건", "세 번째 열도 포함",
                         "[설명 그림](https://cyphers.nexon.com/sample.png)"):
            self.assertIn(expected, body)
        self.assertEqual(body.count("### 신규 아이템"), 1)

    def test_long_sections_and_emoji_are_not_truncated(self):
        paragraph = "한😀" * 2000 + "마지막 문장"
        extra = f"<h1>NEW. 공지</h1><p>{paragraph}</p>"
        messages = self.messages(HTML.replace("<h1>SYSTEM.", extra + "<h1>SYSTEM."))
        self.assertTrue(all(patch_message_size(m) <= PATCH_CONTENT_LIMIT for m in messages))
        body = "\n".join(messages).split("## NEW. 공지", 1)[1].split("## SYSTEM.", 1)[0]
        self.assertEqual("".join(line[2:] for line in body.splitlines() if line.startswith("> ")), paragraph)
        self.assertTrue(all(m.startswith("## NEW. 공지") for m in messages[1:-1]))

    def test_update_without_client_section(self):
        old = HTML[:HTML.index("<h1>UPDATE.")] + HTML[HTML.index("<h1>SYSTEM."):]
        self.assertIn("이벤트 종료", self.messages(old)[0])

    def test_webhook_sends_plain_text_without_mentions_or_previews(self):
        post = self.parse()
        with patch("main.send_payload") as send:
            send_post_to_discord(post)
        self.assertEqual(send.call_count, len(build_payloads(post)))
        for call in send.call_args_list:
            payload = call.args[0]
            self.assertNotIn("embeds", payload)
            self.assertEqual(payload["allowed_mentions"], {"parse": []})
            self.assertEqual(payload["flags"], 4)


if __name__ == "__main__":
    unittest.main()
