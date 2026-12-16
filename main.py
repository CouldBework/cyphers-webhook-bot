# -*- coding: utf-8 -*-
"""
사이퍼즈 업데이트 → Discord Webhook 봇

- 업데이트 본문을 표시 순서대로 수집하고 새 제목과 다열 표도 유지
- 캐릭터 표 안의 개발자 코멘트는 해당 행에만, 독립 코멘트는 별도 카드에 표시
- Discord 크기 제한에 맞춰 본문을 버리지 않고 후속 카드로 분할
- state.json 으로 마지막 전송 글 저장 → 중복 전송 방지
"""

import os
import re
import json
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Comment, NavigableString

BASE_URL = "https://cyphers.nexon.com"
LIST_URL = f"{BASE_URL}/article/update"
MAGAZINE_LIST_URL = f"{BASE_URL}/article/magazine"
STATE_FILE = "state.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/123.0.0.0 Safari/537.36"
    )
}

TIMEOUT = 20
MAX_FIELD_VALUE = 1024
MAX_FIELDS_PER_EMBED = 4

# ---------- 텍스트 정규화 ----------

def normalize_line(text: str) -> str:
    """nbsp / 전각 공백 / zero-width 문자를 일반 공백으로 통일"""
    text = re.sub(r"[\u00a0\u2000-\u200b\u3000\ufeff]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_cell_line(text: str) -> str:
    """
    표 셀 내부 한 줄 정규화.
    줄머리 불릿 기호('- ', '•' 등)는 제거하되, '-10%' 같은 음수 값은 보존:
      - 불릿 제거 조건 = 대시 뒤에 공백이 오는 경우만 ('- 쿨타임이...' → '쿨타임이...')
      - '-10%→-15%' 는 대시 뒤에 숫자가 바로 오므로 그대로 유지
    """
    text = re.sub(r"[\u00a0\u2000-\u200b\u3000\ufeff]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(?:[-•·▪▫▶▷►]\s+|[•·▪▫▶▷►※]\s*)+", "", text)
    return text


def unique_keep_order(items):
    seen, result = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def clip(text: str, max_len: int) -> str:
    """강제 줄바꿈 없이 길이만 제한 (줄바꿈은 Discord가 화면폭에 맞게 처리)"""
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


# ---------- 상태 ----------

def load_state():
    """state.json 전체를 보존 (업데이트 봇용 last_url + 매거진용 magazine_last_url)"""
    if not os.path.exists(STATE_FILE):
        return {"last_url": None, "magazine_last_url": None}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return {"last_url": None, "magazine_last_url": None}
            state = {
                "last_url": data.get("last_url"),
                "magazine_last_url": data.get("magazine_last_url"),
            }
            return state
    except Exception:
        return {"last_url": None, "magazine_last_url": None}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------- 페이지 가져오기 ----------

def fetch_html(url):
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.text


def should_skip_line(line: str) -> bool:
    if not line:
        return True

    skip_exact = {"목록", "댓글", "공유", "닫기", "TOP", "액션본능! 사이퍼즈", "*"}

    skip_contains = [
        "상세 변경 내용은 원문 확인",
        "이 글을 SNS로 공유하기",
        "본문 바로가기",
        "푸터 바로가기",
        "copyright",
        "All Rights Reserved",
        "사업자등록번호",
        "통신판매업 신고번호",
        "개인정보처리방침",
        "이용약관",
        "청소년보호정책",
        "운영정책",
    ]

    if line in skip_exact:
        return True

    lowered = line.lower()
    return any(token.lower() in lowered for token in skip_contains)


def extract_topic_urls(html_text):
    urls = re.findall(r"/article/update/topic/\d+", html_text)
    result, seen = [], set()
    for u in urls:
        full = urljoin(BASE_URL, u)
        if full not in seen:
            seen.add(full)
            result.append(full)
    return result


def extract_title_from_soup(soup):
    for sel in [
        ".board_view_tit > ul > li:first-child",
        "h1", ".title", ".subject", ".tit",
        ".view_tit", ".board_tit", ".article_tit",
    ]:
        el = soup.select_one(sel)
        if el:
            title = normalize_line(el.get_text(" ", strip=True))
            if title:
                return title

    if soup.title:
        title = normalize_line(soup.title.get_text(" ", strip=True))
        if title:
            return title

    return "사이퍼즈 업데이트"


def find_latest_target_post():
    """The official update list is newest first; do not filter by title wording."""
    urls = extract_topic_urls(fetch_html(LIST_URL))
    if not urls:
        raise RuntimeError("업데이트 목록에서 글 URL을 찾지 못했습니다.")
    return urls[0]


def pick_article_container(soup):
    for sel in [
        ".board_view_con", ".board_view", ".board-view", ".view_cont", ".view_conts",
        ".view_content", ".article_view", ".article-view", ".cont_view",
        ".contents", ".content", "#container",
    ]:
        el = soup.select_one(sel)
        if el:
            return el
    return soup.body or soup


def is_dev_comment_line(line: str) -> bool:
    normalized = normalize_line(line).strip("[]").lstrip("◎*•- ")
    return normalized.startswith("개발자 코멘트")


def chunk_text_blocks(blocks, max_len=950):
    if not blocks:
        return []

    chunks = []
    current = []
    current_len = 0

    pieces = []
    for block in blocks:
        while len(block) > max_len:
            cut = max(block.rfind("\n", 0, max_len + 1), block.rfind(" ", 0, max_len + 1))
            if cut <= 0:
                cut = max_len
            pieces.append(block[:cut].rstrip())
            block = block[cut:].lstrip()
        if block:
            pieces.append(block)

    for block in pieces:
        add_len = len(block) + (2 if current else 0)
        if current and current_len + add_len > max_len:
            chunks.append("\n\n".join(current))
            current = [block]
            current_len = len(block)
        else:
            current.append(block)
            current_len += add_len

    if current:
        chunks.append("\n\n".join(current))

    return chunks


def extract_magazine_topic_urls(html_text):
    """매거진 목록 페이지에서 /article/magazine/topic/NNNN 링크 수집 (최신순)"""
    urls = re.findall(r"/article/magazine/topic/\d+", html_text)
    result, seen = [], set()
    for u in urls:
        full = urljoin(BASE_URL, u)
        if full not in seen:
            seen.add(full)
            result.append(full)
    return result


def build_magazine_title_map(html_text):
    """목록 페이지에서 {절대URL: 제목} 지도를 만든다 (a 태그의 title 속성)"""
    soup = BeautifulSoup(html_text, "html.parser")
    title_map = {}
    for a in soup.find_all("a", href=True):
        if "/article/magazine/topic/" in a["href"]:
            t = a.get("title") or normalize_line(a.get_text(" ", strip=True))
            if t:
                title_map[urljoin(BASE_URL, a["href"])] = t
    return title_map


def youtube_embed_to_watch(src: str):
    """
    YouTube iframe src 를 시청 URL로 변환.
    https://www.youtube.com/embed/OMSZq_ZraiM?si=... → https://www.youtube.com/watch?v=OMSZq_ZraiM
    """
    m = re.search(r"(?:youtube\.com/embed/|youtu\.be/)([A-Za-z0-9_-]{6,})", src)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    # 이미 watch URL 형태면 그대로
    if "youtube.com/watch" in src or "youtu.be/" in src:
        return src
    return None


def collect_magazine_blocks(el, blocks):
    """
    매거진 본문을 문서 순서대로 수집.
    blocks: [(kind, payload)] — kind: 'text' | 'image' | 'video'
    """
    from bs4 import NavigableString, Tag

    for child in el.children:
        if isinstance(child, NavigableString):
            continue
        if not isinstance(child, Tag):
            continue

        if child.name in ("script", "style", "nav", "footer"):
            continue

        # 이미지
        if child.name == "img":
            src = child.get("src") or child.get("data-src") or ""
            if src:
                blocks.append(("image", urljoin(BASE_URL, src)))
            continue

        # 영상 (YouTube iframe 등)
        if child.name == "iframe":
            src = child.get("src") or ""
            video = youtube_embed_to_watch(src)
            if video:
                blocks.append(("video", video))
            continue

        # 표를 품은 컨테이너면 더 파고듦
        if child.find("table") or child.find("iframe") or child.find("img"):
            # 이 태그 자체에 직접 텍스트가 있는지도 확인
            own_text = "".join(
                s for s in child.find_all(string=True, recursive=False)
            ).strip()
            if own_text:
                blocks.append(("text", own_text))
            collect_magazine_blocks(child, blocks)
            continue

        # 일반 요소: 내부에 이미지/영상이 있으면 재귀, 없으면 텍스트로
        text = child.get_text("\n", strip=True)
        if text:
            blocks.append(("text", text))


def parse_magazine_post(url):
    """매거진 글 1개를 텍스트/이미지/영상 블록으로 파싱 (문서 순서 유지)"""
    soup = BeautifulSoup(fetch_html(url), "html.parser")

    container = pick_article_container(soup)

    # 제목: 목록 페이지 a 태그의 title 속성 우선 → 기존 추출기 폴백
    title = None
    try:
        title_map = build_magazine_title_map(fetch_html(MAGAZINE_LIST_URL))
        title = title_map.get(url)
    except Exception:
        pass
    if not title:
        title = extract_title_from_soup(soup)

    blocks = []
    collect_magazine_blocks(container, blocks)

    # 문서 순서 유지하면서 종류별 정리 + 중복 제거
    text_lines = []
    images = []
    videos = []

    for kind, payload in blocks:
        if kind == "text":
            for line in payload.split("\n"):
                line = normalize_cell_line(line)
                if not line or should_skip_line(line):
                    continue
                if is_section_header(line):
                    continue
                # 조회수/댓글수 같은 숫자-only 줄과 사이트 공통 타이틀 제외
                if re.fullmatch(r"[\d,]+", line):
                    continue
                if line in ("액션본능! 사이퍼즈", "CYPHERS"):
                    continue
                if line not in text_lines:
                    text_lines.append(line)
        elif kind == "image":
            # 페이지 UI 아이콘/썸네일 공통 리소스 제외 (실제 본문 이미지만)
            if "/thum/" in payload or "resource.cyphers.co.kr/ui/img" in payload:
                continue
            if payload not in images:
                images.append(payload)
        elif kind == "video":
            if payload not in videos:
                videos.append(payload)

    return {
        "title": title or "사이퍼즈 매거진",
        "url": url,
        "text_lines": text_lines,
        "images": images,
        "videos": videos,
    }


def build_magazine_payloads(post):
    """
    매거진 전송용 payload 생성 (깔끔 버전).
    - 본문 텍스트는 보내지 않음
    - 제목+링크가 담긴 안내 embed 1개
    - 이미지: 1 embed 당 이미지 1개, 한 메시지 최대 10개
    - 영상: embed 는 재생 미리보기가 안 되므로 일반 메시지 content 로 전송
    """
    payloads = []

    # 1) 안내 embed: 제목 + 링크만 (본문 텍스트 없음)
    payloads.append({
        "embeds": [{
            "title": clip(post["title"], 256),
            "url": post["url"],
            "description": "원문은 제목을 눌러 확인할 수 있습니다.",
            "color": 0xE67E22,
        }]
    })

    # 2) 이미지 embeds: 1 embed = 이미지 1개, 메시지당 10개
    img_embeds = [
        {"image": {"url": img}, "color": 0xE67E22}
        for img in post["images"]
    ]
    for i in range(0, len(img_embeds), 10):
        payloads.append({"embeds": img_embeds[i:i + 10]})

    # 3) 영상: 일반 메시지 content (Discord 가 자동으로 미리보기 재생)
    if post["videos"]:
        content = "\n".join(post["videos"])
        payloads.append({"content": clip(content, 2000)})

    # 아무 것도 없을 때: 최소한 링크라도
    if not payloads:
        payloads.append({
            "embeds": [{
                "title": clip(post["title"], 256),
                "url": post["url"],
                "description": "이미지·영상·텍스트를 가져오지 못했습니다. 제목을 눌러 원문을 확인해 주세요.",
                "color": 0xE67E22,
            }]
        })

    return payloads


def run_magazine_check(state):
    """매거진 새 글 확인 → 전송 → state 갱신. state dict 를 갱신해 반환."""
    print("--- 매거진 체크 ---")
    html_text = fetch_html(MAGAZINE_LIST_URL)
    urls = extract_magazine_topic_urls(html_text)
    if not urls:
        print("매거진 글 URL을 찾지 못했습니다.")
        return state

    latest_url = urls[0]
    print("매거진 최신 URL:", latest_url)

    if state.get("magazine_last_url") == latest_url:
        print("매거진 새 글 없음")
        return state

    post = parse_magazine_post(latest_url)
    print("매거진 제목:", post["title"])
    print("텍스트 줄 수:", len(post["text_lines"]), "/ 이미지:", len(post["images"]), "/ 영상:", len(post["videos"]))

    payloads = build_magazine_payloads(post)
    print(f"매거진 전송할 payload 수: {len(payloads)}")
    for idx, payload in enumerate(payloads, start=1):
        print(f"매거진 payload 전송 중... ({idx}/{len(payloads)})")
        send_payload(payload)

    state["magazine_last_url"] = latest_url
    return state


# ---------- 게시글 파싱 ----------

def patch_link(url, target):
    absolute = urljoin(url, target or "")
    if not target or not absolute.startswith(("https://", "http://")):
        return ""
    return absolute.replace(" ", "%20").replace(")", "%29")


def patch_tokens(root, url, *, structure=True):
    """Extract content in source order, with no fixed list of section headings."""
    blocks = {"article", "section", "div", "p", "ul", "ol", "li", "table",
              "tr", "td", "th", "caption", "h1", "h2", "h3", "h4", "h5", "h6",
              "blockquote", "figure", "figcaption"}
    ignored = {"style", "script", "noscript", "button", "header", "footer", "nav"}
    tokens, parts = [], []

    def flush():
        line = normalize_line("".join(parts))
        if line and line not in {"액션본능! 사이퍼즈", "*"}:
            tokens.append(("text", line))
        parts.clear()

    def walk(node):
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            parts.append(str(node))
            return
        name = node.name
        if name in ignored or node.get("hidden") is not None:
            return
        if structure and name == "table":
            flush()
            tokens.append(("table", node))
            return
        if structure and (name in {"h1", "h2"} or
                          (name in {"h3", "h4", "h5", "h6"} and
                           "highlight" in node.get("class", []))):
            heading = normalize_line(node.get_text(" ", strip=True))
            if heading:
                flush()
                tokens.append(("heading" if name == "h1" else "subheading", heading))
            return
        if structure and (name in {"div", "blockquote", "p", "h3"}):
            if name != "div" or "txc-textbox" in node.get("class", []):
                if node.find("table") is None:
                    first = next(node.stripped_strings, "")
                    if is_dev_comment_line(first):
                        flush()
                        note_lines = [t for _, t in patch_tokens(node, url, structure=False)]
                        marker = re.sub(r"^.*?개발자\s*코멘트\s*[:：]?\s*", "", note_lines[0])
                        notes = ([marker] if marker else []) + note_lines[1:]
                        if notes:
                            tokens.append(("note", "\n".join(notes)))
                        return
        if name == "a":
            link = patch_link(url, node.get("href"))
            label = normalize_line(node.get_text(" ", strip=True))
            if link and label:
                parts.append(f"[{label.strip('[]').replace(']', '］')}]({link})")
                return
        if name in {"img", "iframe", "video", "source"}:
            link = patch_link(url, node.get("data-src") or node.get("src") or node.get("poster"))
            if link and not re.search(r"/(?:ico_64px_|thum_cp\.)", link):
                label = normalize_line(node.get("alt") or node.get("title") or
                                       ("이미지" if name == "img" else "영상")).replace("]", "］")
                parts.append(f" [{label}]({link}) ")
            return
        if name == "br" or name in blocks:
            flush()
        for child in node.children:
            walk(child)
        if name in blocks:
            flush()

    walk(root)
    flush()
    return tokens


def patch_table_fields(table, url, section):
    """Keep every physical cell, even for tables with new or irregular columns."""
    fields = []
    caption = table.find("caption", recursive=False)
    if caption:
        fields.append((section, "\n".join(t for _, t in patch_tokens(caption, url, structure=False))))
    carried = None
    remaining = 0
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue
        cells = row.find_all(["td", "th"], recursive=False)
        texts = ["\n".join(t for _, t in patch_tokens(cell, url, structure=False)).strip()
                 for cell in cells]
        if remaining:
            label = carried
            remaining -= 1
        elif len(cells) >= 2 and cells[0].name == "th" and any(texts[1:]):
            source_label = texts.pop(0)
            label = normalize_line(cells[0].get_text(" ", strip=True)) or section
            if source_label != label:
                texts.insert(0, source_label)
            span = cells[0].get("rowspan", "")
            remaining = max(0, int(span) - 1) if str(span).isdigit() else 0
            carried = label
        else:
            label = section
        if len(texts) > 1 and all("\n" not in x for x in texts):
            value = " | ".join(x or "—" for x in texts)
        else:
            value = "\n\n".join(x for x in texts if x)
        if value:
            fields.append((label, value))
    if not fields:
        fallback = "\n".join(t for _, t in patch_tokens(table, url, structure=False))
        if fallback:
            fields.append((section, fallback))
    return fields


def collect_patch_groups(soup, url):
    groups = []
    section = "업데이트 안내"
    subsection = None
    fields, lines = [], []

    def flush_text():
        if lines:
            fields.append((subsection or section, "\n".join(lines)))
            lines.clear()

    def flush_group():
        flush_text()
        if fields:
            groups.append((section, list(fields)))
            fields.clear()

    for kind, data in patch_tokens(pick_article_container(soup), url):
        prefix = kind in ("text", "subheading") and re.match(
            r"^(UPDATE|SYSTEM|BALANCE|ETC)\s*[.．:：]", data, re.I
        )
        if kind == "heading" or prefix:
            flush_group()
            section, subsection = data, None
        elif kind == "subheading":
            flush_text()
            subsection = data
        elif kind == "table":
            flush_text()
            fields.extend(patch_table_fields(data, url, subsection or section))
        elif kind == "note":
            flush_group()
            groups.append(("개발자 코멘트", [(subsection or section, data)]))
        else:
            # Keep all text, not only lines matching a known category.
            lines.append(re.sub(r"^\*\s+", "- ", data))
    flush_group()
    return groups


def parse_post(url):
    soup = BeautifulSoup(fetch_html(url), "html.parser")
    groups = collect_patch_groups(soup, url)
    if not groups:
        raise RuntimeError("업데이트 본문이 비어 있어 전송하지 않았습니다.")
    return {"title": extract_title_from_soup(soup), "url": url, "groups": groups}


PATCH_CONTENT_LIMIT = 1950  # Headroom below Discord's webhook content limit.
PATCH_SUPPRESS_EMBEDS = 1 << 2


def patch_message_size(text):
    # Count conservatively for emoji and other non-BMP characters.
    return len(text.encode("utf-16-le")) // 2


def split_patch_line(line, limit):
    """Split an unusually long source line without dropping any of its text."""
    while patch_message_size(line) > limit:
        end = min(len(line), limit)
        while patch_message_size(line[:end]) > limit:
            end -= 1
        # Prefer whitespace and keep ordinary Markdown links intact.
        for link in re.finditer(r"\[[^\]\n]+\]\([^\n]+?\)", line):
            if link.start() < end < link.end() and link.start() > 0:
                end = link.start()
                break
        space = line.rfind(" ", 0, end)
        if space > end // 2 and not any(
            m.start() < space < m.end()
            for m in re.finditer(r"\[[^\]\n]+\]\([^\n]+?\)", line)
        ):
            end = space + 1
        yield line[:end]
        line = line[end:]
    yield line


def build_payloads(post):
    """Render update posts as Discord headings and blockquotes, not cards."""
    payloads = []
    banner = f"# {clip(post['title'], 256)}\n[공식 패치노트 원문]({post['url']})"
    current = banner

    def flush():
        nonlocal current
        if current:
            payloads.append({"content": current, "flags": PATCH_SUPPRESS_EMBEDS,
                             "allowed_mentions": {"parse": []}})
            current = ""

    for section, block_fields in post["groups"]:
        section_heading = f"## {clip(section, 256)}"
        shown_section = False
        previous_label = None
        for name, value in block_fields:
            if not value:
                continue
            show_label = name != section and name != previous_label
            label = f"### {clip(name, 256)}" if name != section else ""
            field_headings = ([] if shown_section else [section_heading]) + ([label] if show_label else [])
            field_body = "\n".join(f"> {line}" if line else ">" for line in value.split("\n"))
            continuation = "\n".join([section_heading, *([label] if label else []), field_body])
            if current and patch_message_size(continuation) <= PATCH_CONTENT_LIMIT and (
                patch_message_size(current + "\n\n" + "\n".join([*field_headings, field_body]))
                > PATCH_CONTENT_LIMIT
            ):
                flush()
                shown_section = False
                show_label = bool(label)
            new_field = True
            for raw_line in value.split("\n"):
                line = raw_line.strip()
                line = re.sub(r"^(?:[•◦○]|\*)\s+", "- ", line)
                line = re.sub(r"^[■◎]\s*개발자\s*코멘트\s*[:：]?\s*$",
                              "**개발자 코멘트**", line)
                # Reserve room to repeat the heading(s) on a continuation message.
                limit = PATCH_CONTENT_LIMIT - patch_message_size(section_heading + label) - 8
                for part in split_patch_line(line, limit):
                    quote = f"> {part}" if part else ">"
                    headings = ([] if shown_section else [section_heading])
                    if new_field and show_label:
                        headings.append(label)
                    prefix = "\n\n" if current and (headings or (new_field and previous_label != name)) else "\n" if current else ""
                    addition = prefix + "\n".join([*headings, quote])
                    if patch_message_size(current + addition) > PATCH_CONTENT_LIMIT:
                        flush()
                        headings = [section_heading] + ([label] if label else [])
                        addition = "\n".join([*headings, quote])
                    current += addition
                    shown_section = True
                    new_field = False
            previous_label = name
    flush()
    return payloads


def send_payload(payload):
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        raise RuntimeError("DISCORD_WEBHOOK_URL 환경변수가 없습니다.")

    resp = requests.post(webhook_url, json=payload, timeout=TIMEOUT)
    if resp.status_code not in (200, 204):
        raise RuntimeError(f"Discord 전송 실패: {resp.status_code} {resp.text}")


def send_post_to_discord(post):
    payloads = build_payloads(post)
    print(f"전송할 payload 수: {len(payloads)}")
    for idx, payload in enumerate(payloads, start=1):
        print(f"payload 전송 중... ({idx}/{len(payloads)})")
        send_payload(payload)


def main():
    state = load_state()
    print("현재 state:", state)

    # --- 1) 정기점검 업데이트 체크 ---
    try:
        latest_url = find_latest_target_post()
        print("최신 URL:", latest_url)

        if state.get("last_url") == latest_url:
            print("새 업데이트 없음")
        else:
            post = parse_post(latest_url)
            print("최신 제목:", post["title"])

            print("업데이트 본문 섹션 수:", len(post["groups"]))

            send_post_to_discord(post)
            state["last_url"] = latest_url
            print("전송 완료:", latest_url)
    except Exception as e:
        print(f"[warn] 업데이트 체크 실패: {e}")

    # --- 2) 매거진 체크 (업데이트와 독립 실행, 실패해도 업데이트는 유지) ---
    try:
        state = run_magazine_check(state)
    except Exception as e:
        print(f"[warn] 매거진 체크 실패: {e}")

    save_state(state)
    print("state 저장 완료:", state)


if __name__ == "__main__":
    main()
