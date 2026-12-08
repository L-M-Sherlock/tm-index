#!/usr/bin/env python3
"""Extract ZhiHuArchive links from text and export combined Markdown."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import cmp_to_key
import html
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from site_catalog import catalog_rows, read_json  # noqa: E402

DEFAULT_ROOT = SCRIPTS_DIR.parent
ORIGIN = "https://l-m-sherlock.github.io"
ARCHIVE_URL_RE = re.compile(
    r"https?://l-m-sherlock\.github\.io/ZhiHuArchive/(\d+)\.html",
    re.IGNORECASE,
)
ANSWER_LEVELS = {"1", "2", "3", "all"}
VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
RAW_TEXT_TAGS = frozenset({"script", "style"})
BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }
)
HEADING_RE = re.compile(r"^h([1-6])$")
REF_ITEM_RE = re.compile(r"^\s*(\d+)\.\s")
URL_ATTRS = ("href", "src", "data-actualsrc", "data-url")
REWRITE_ATTRS = ("href", "src", "data-actualsrc", "data-url", "data-text")


def archive_url(page_id: str) -> str:
    return f"{ORIGIN}/ZhiHuArchive/{page_id}.html"


def identify(text: str) -> list[dict[str, str]]:
    """Extract unique archive pages in order of first appearance."""
    seen: set[str] = set()
    pages: list[dict[str, str]] = []
    for match in ARCHIVE_URL_RE.finditer(text or ""):
        page_id = match.group(1)
        if page_id in seen:
            continue
        seen.add(page_id)
        pages.append({"id": page_id, "url": archive_url(page_id)})
    return pages


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def markdown_text(text: str) -> str:
    return re.sub(r"([\\\[\]<>])", r"\\\1", normalize_whitespace(text))


def absolute_url(raw_url: str, base_url: str) -> str:
    value = str(raw_url or "").strip()
    if not value:
        return ""
    return urllib.parse.urljoin(base_url, value)


def archive_id(raw_url: str, base_url: str = ORIGIN) -> str | None:
    resolved = absolute_url(raw_url, base_url)
    if not resolved:
        return None
    parsed = urllib.parse.urlsplit(resolved)
    base_origin = urllib.parse.urlsplit(ORIGIN)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if parsed.netloc.lower() != base_origin.netloc.lower():
        return None
    match = re.match(r"^/ZhiHuArchive/(\d+)\.html$", parsed.path)
    return match.group(1) if match else None


def article_original(page_id: str, raw_url: str, base_url: str) -> str:
    resolved = absolute_url(raw_url, base_url)
    article_re = re.compile(rf"^https://zhuanlan\.zhihu\.com/p/{re.escape(page_id)}/?$")
    answer_re = re.compile(
        rf"^https://www\.zhihu\.com/question/\d+/answer/{re.escape(page_id)}/?$"
    )
    if not article_re.match(resolved) and not answer_re.match(resolved):
        raise ValueError(f"第 {page_id} 篇缺少有效知乎原文链接")
    return resolved


def replace_archive_url(
    raw_url: str,
    original_links: dict[str, str],
    base_url: str = ORIGIN,
) -> str:
    value = str(raw_url or "").strip()
    if not value:
        return ""
    resolved = absolute_url(value, base_url)
    aid = archive_id(resolved, base_url)
    if not aid or aid not in original_links:
        return resolved
    fragment = urllib.parse.urlsplit(resolved).fragment
    return original_links[aid] + (f"#{fragment}" if fragment else "")


def replace_archive_text(
    text: str,
    original_links: dict[str, str],
    base_url: str = ORIGIN,
) -> str:
    def _sub(match: re.Match[str]) -> str:
        raw = match.group(0)
        resolved = replace_archive_url(raw, original_links, base_url)
        return resolved or raw

    return ARCHIVE_URL_RE.sub(_sub, text or "")


def escape_markdown_text(text: str) -> str:
    return re.sub(r"([\\`*_\[\]])", r"\\\1", text)


def escape_markdown_href(url: str) -> str:
    return re.sub(r"[<>\s]", lambda m: urllib.parse.quote(m.group(0)), url)


def build_initial_original_links(
    catalog: dict[str, Any],
    answer_index: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    catalog_by_id: dict[str, dict[str, Any]] = {}
    original_links: dict[str, str] = {}
    for article in catalog_rows(catalog).values():
        aid = str(article.get("id") or "")
        if not aid:
            continue
        catalog_by_id[aid] = article
        url = str(article.get("url") or "").strip()
        if url:
            original_links[aid] = url
    for aid, answer in answer_index.items():
        if not isinstance(answer, dict):
            continue
        url = str(answer.get("url") or "").strip()
        if url:
            original_links[str(aid)] = url
    return catalog_by_id, original_links


def build_export_plan(
    pages: list[dict[str, str]],
    catalog_by_id: dict[str, dict[str, Any]],
    answer_index: dict[str, dict[str, Any]],
    *,
    include_answers: bool = False,
    answer_level: str = "3",
    answer_limit: int | None = 3,
) -> dict[str, Any]:
    if answer_level not in ANSWER_LEVELS:
        raise ValueError("引用程度无效")
    if answer_limit is not None and (
        isinstance(answer_limit, bool)
        or not isinstance(answer_limit, int)
        or answer_limit < 1
    ):
        raise ValueError("每篇最多回答数需为正整数")

    planned = [dict(page) for page in pages]
    if not include_answers:
        return {"pages": planned, "outside_catalog": 0}

    def _cmp_answer_ids(a: str, b: str) -> int:
        x = answer_index.get(a) or {}
        y = answer_index.get(b) or {}
        xv = x.get("voteup_count")
        yv = y.get("voteup_count")
        vx = -1 if xv is None else xv
        vy = -1 if yv is None else yv
        if vy != vx:
            return vy - vx
        xc = x.get("created_time")
        yc = y.get("created_time")
        cx = 0 if xc is None else xc
        cy = 0 if yc is None else yc
        if cy != cx:
            return cy - cx
        if len(b) != len(a):
            return len(b) - len(a)
        if a == b:
            return 0
        return 1 if a < b else -1

    seen = {page["id"] for page in planned}
    outside_catalog = 0
    for page in pages:
        article = catalog_by_id.get(page["id"])
        if article is None:
            if page["id"] not in answer_index:
                outside_catalog += 1
            continue
        levels = article.get("answer_reference_levels") or {}
        eligible: list[str] = []
        for raw_aid in article.get("cited_by_answer_ids") or []:
            aid = str(raw_aid)
            if aid not in answer_index:
                raise ValueError(f"缺少回答 {aid} 的索引数据")
            raw_level = (levels.get(aid) or {}).get("level")
            level = str(raw_level) if raw_level in (1, 2, 3) else None
            if answer_level == "all" or level == answer_level:
                eligible.append(aid)
        eligible.sort(key=cmp_to_key(_cmp_answer_ids))
        selected = eligible if answer_limit is None else eligible[:answer_limit]
        for aid in selected:
            if aid in seen:
                continue
            seen.add(aid)
            planned.append({"id": aid, "url": archive_url(aid)})
    return {"pages": planned, "outside_catalog": outside_catalog}


class DomNode:
    """Minimal HTML DOM node for fragment manipulation and Markdown rendering."""

    def __init__(
        self,
        tag: str,
        attrs: dict[str, str | None] | None = None,
        text: str = "",
    ) -> None:
        self.tag = tag
        self.attrs: dict[str, str | None] = attrs or {}
        self.text = text
        self.children: list[DomNode] = []
        self.parent: DomNode | None = None

    def append(self, node: DomNode) -> DomNode:
        node.parent = self
        self.children.append(node)
        return node

    def replace_child(self, old: DomNode, new: DomNode) -> None:
        idx = self.children.index(old)
        new.parent = self
        self.children[idx] = new
        old.parent = None

    def remove(self) -> None:
        if self.parent is None:
            return
        self.parent.children.remove(self)
        self.parent = None

    def previous_sibling(self) -> DomNode | None:
        if self.parent is None:
            return None
        idx = self.parent.children.index(self)
        return self.parent.children[idx - 1] if idx > 0 else None

    def has_class(self, name: str) -> bool:
        cls = self.attrs.get("class") or ""
        return name in cls.split()

    def iter_nodes(self) -> list[DomNode]:
        out: list[DomNode] = [self]
        for child in self.children:
            out.extend(child.iter_nodes())
        return out

    def find_all(self, predicate: Callable[[DomNode], bool]) -> list[DomNode]:
        return [
            node
            for node in self.iter_nodes()
            if node is not self and node.tag != "#text" and predicate(node)
        ]

    def find_first(self, predicate: Callable[[DomNode], bool]) -> DomNode | None:
        for node in self.iter_nodes():
            if node is not self and node.tag != "#text" and predicate(node):
                return node
        return None

    def text_content(self) -> str:
        if self.tag == "#text":
            return self.text
        return "".join(child.text_content() for child in self.children)

    def outer_html(self) -> str:
        if self.tag == "#text":
            return html.escape(self.text, quote=False)
        if self.tag == "#root":
            return "".join(child.outer_html() for child in self.children)
        attr_parts: list[str] = []
        for key, value in self.attrs.items():
            if value is None:
                attr_parts.append(key)
            else:
                attr_parts.append(f'{key}="{html.escape(value, quote=True)}"')
        attr_text = f" {' '.join(attr_parts)}" if attr_parts else ""
        if self.tag in VOID_TAGS:
            return f"<{self.tag}{attr_text}>"
        inner = "".join(child.outer_html() for child in self.children)
        return f"<{self.tag}{attr_text}>{inner}</{self.tag}>"


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = DomNode("#root")
        self.stack: list[DomNode] = [self.root]
        self._raw_tag: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_dict = {k.lower(): v for k, v in attrs}
        node = DomNode(lower, attr_dict)
        self.stack[-1].append(node)
        if lower in VOID_TAGS:
            return
        self.stack.append(node)
        if lower in RAW_TEXT_TAGS:
            self._raw_tag = lower

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        lower = tag.lower()
        attr_dict = {k.lower(): v for k, v in attrs}
        self.stack[-1].append(DomNode(lower, attr_dict))

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if self._raw_tag is not None:
            if lower != self._raw_tag:
                return
            self._raw_tag = None
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == lower:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if not data:
            return
        parent = self.stack[-1]
        if parent.children and parent.children[-1].tag == "#text":
            parent.children[-1].text += data
        else:
            parent.append(DomNode("#text", text=data))


def parse_html_dom(raw_html: str) -> DomNode:
    builder = _DomBuilder()
    builder.feed(raw_html or "")
    builder.close()
    return builder.root


def parse_archive_html(raw_html: str, page_url: str, page_id: str) -> dict[str, Any]:
    doc = parse_html_dom(raw_html)
    article = doc.find_first(
        lambda n: n.tag == "article" and "data-pagefind-body" in n.attrs
    )
    heading = doc.find_first(lambda n: n.tag == "h1")
    source_anchor = (
        heading.find_first(lambda n: n.tag == "a" and bool(n.attrs.get("href")))
        if heading is not None
        else None
    )
    title = normalize_whitespace(heading.text_content()) if heading is not None else ""
    if article is None or not title:
        raise ValueError(f"第 {page_id} 篇正文结构异常")
    source_href = (source_anchor.attrs.get("href") or "") if source_anchor else ""
    source_url = article_original(page_id, source_href, page_url)
    return {
        "id": page_id,
        "url": page_url,
        "title": title,
        "source_url": source_url,
        "article": article,
    }


def _should_remove(node: DomNode) -> bool:
    if node.tag in {"script", "style", "noscript", "object", "embed"}:
        return True
    if node.tag == "div" and node.has_class("column") and "data-pagefind-ignore" in node.attrs:
        return True
    if node.tag == "p" and "data-pagefind-ignore" in node.attrs:
        return True
    return False


def _collect_reference_links(
    article: DomNode,
    note_numbers: set[str],
    original_links: dict[str, str],
    base_url: str,
) -> dict[str, str]:
    links: dict[str, str] = {}
    for section in list(
        article.find_all(
            lambda n: n.tag == "section" and "data-pagefind-ignore" in n.attrs
        )
    ):
        heading = section.find_first(lambda n: n.tag == "h2")
        if heading is None or normalize_whitespace(heading.text_content()) != "参考":
            continue
        anchors = section.find_all(lambda n: n.tag == "a" and bool(n.attrs.get("href")))
        if not anchors:
            continue
        matched: list[tuple[str, str]] = []
        valid = True
        for anchor in anchors:
            prev = anchor.previous_sibling()
            if prev is None or prev.tag != "#text":
                valid = False
                break
            match = REF_ITEM_RE.match(prev.text)
            if not match or match.group(1) not in note_numbers:
                valid = False
                break
            matched.append(
                (
                    match.group(1),
                    replace_archive_url(
                        anchor.attrs.get("href") or "", original_links, base_url
                    ),
                )
            )
        if not valid:
            continue
        for number, url in matched:
            links[number] = url
        section.remove()
    return links


def collect_referenced_archive_ids(node: DomNode, base_url: str) -> list[str]:
    ids: list[str] = []
    for item in node.iter_nodes():
        if item.tag == "#text":
            for match in ARCHIVE_URL_RE.finditer(item.text):
                ids.append(match.group(1))
            continue
        for attr in URL_ATTRS:
            val = item.attrs.get(attr)
            if not val:
                continue
            aid = archive_id(val, base_url)
            if aid:
                ids.append(aid)
        data_text = item.attrs.get("data-text")
        if data_text:
            for match in ARCHIVE_URL_RE.finditer(data_text):
                ids.append(match.group(1))
    return ids


def preprocess_article(
    article: DomNode,
    page_id: str,
    original_links: dict[str, str],
    base_url: str = ORIGIN,
) -> list[str]:
    """Rewrite archive URLs, strip boilerplate, and convert Zhihu footnote <sup/>s."""
    for node in list(article.iter_nodes()):
        if node is article or node.parent is None:
            continue
        if node.tag != "#text" and _should_remove(node):
            node.remove()

    for node in article.iter_nodes():
        if node.tag == "#text":
            node.text = replace_archive_text(node.text, original_links, base_url)
            continue
        for attr_name in list(node.attrs.keys()):
            if attr_name.startswith("on") or attr_name == "style":
                del node.attrs[attr_name]
        raw_href = node.attrs.get("href") if node.tag == "a" else None
        raw_href_id = archive_id(raw_href, base_url) if raw_href else None
        for attr_name in REWRITE_ATTRS:
            val = node.attrs.get(attr_name)
            if not val:
                continue
            if attr_name == "data-text":
                node.attrs[attr_name] = replace_archive_text(
                    val, original_links, base_url
                )
            else:
                node.attrs[attr_name] = replace_archive_url(
                    val, original_links, base_url
                )
        if node.tag == "a" and raw_href and raw_href_id in original_links:
            resolved_href = node.attrs.get("href") or ""
            if resolved_href and node.text_content().strip() == raw_href.strip():
                node.children = [DomNode("#text", text=resolved_href)]
                node.children[0].parent = node

    sups = article.find_all(
        lambda n: n.tag == "sup" and n.attrs.get("data-draft-type") == "reference"
    )
    note_numbers: set[str] = set()
    for sup in sups:
        num = (sup.attrs.get("data-numero") or "").strip()
        if num:
            note_numbers.add(num)

    reference_links = _collect_reference_links(
        article, note_numbers, original_links, base_url
    )

    notes: list[dict[str, str]] = []
    note_map: dict[tuple[str, str, str], str] = {}
    for sup in sups:
        if sup.parent is None:
            continue
        number = (sup.attrs.get("data-numero") or "").strip()
        text = replace_archive_text(
            sup.attrs.get("data-text") or sup.text_content(),
            original_links,
            base_url,
        ).strip()
        raw_data_url = sup.attrs.get("data-url") or ""
        url = (
            reference_links.get(number)
            or (
                replace_archive_url(raw_data_url, original_links, base_url)
                if raw_data_url
                else ""
            )
            or ""
        )
        key = (number, text, url)
        label = note_map.get(key)
        if label is None:
            label = f"article-{page_id}-{len(notes) + 1}"
            note_map[key] = label
            notes.append({"label": label, "text": text, "url": url})
        sup.parent.replace_child(sup, DomNode("#text", text=f"[^{label}]"))

    definitions: list[str] = []
    for note in notes:
        escaped_text = re.sub(
            r"([\\\[\]])",
            r"\\\1",
            normalize_whitespace(note["text"]),
        )
        url = note["url"]
        link = f" [链接](<{escape_markdown_href(url)}>)" if url else ""
        definitions.append(f"[^{note['label']}]: {escaped_text}{link}".rstrip())
    return definitions


def _is_complex_table(table: DomNode) -> bool:
    for node in table.iter_nodes():
        if node is table or node.tag == "#text":
            continue
        if node.tag == "table":
            return True
        if "rowspan" in node.attrs or "colspan" in node.attrs:
            return True
    return False


def _img_src(node: DomNode) -> str:
    src = (node.attrs.get("src") or "").strip()
    actual = (node.attrs.get("data-actualsrc") or "").strip()
    original = (node.attrs.get("data-original") or "").strip()
    if src and not src.startswith("data:image/svg+xml"):
        return src
    return actual or original or src


def _media_markdown(node: DomNode) -> str:
    src = (node.attrs.get("src") or "").strip()
    if not src:
        source_child = node.find_first(
            lambda n: n.tag == "source" and bool(n.attrs.get("src"))
        )
        if source_child is not None:
            src = (source_child.attrs.get("src") or "").strip()
    label = (
        (node.attrs.get("title") or "").strip()
        or normalize_whitespace(node.text_content())
        or "嵌入内容"
    )
    if not src:
        return label
    return f"[{escape_markdown_text(label)}]({escape_markdown_href(src)})"


def _code_language(pre: DomNode) -> str:
    candidates = [pre]
    code_child = pre.find_first(lambda n: n.tag == "code")
    if code_child is not None:
        candidates.append(code_child)
    for item in candidates:
        lang = (item.attrs.get("lang") or "").strip()
        if lang:
            return lang
        for cls in (item.attrs.get("class") or "").split():
            if cls.startswith("language-"):
                return cls[len("language-") :]
            if cls.startswith("lang-"):
                return cls[len("lang-") :]
    return ""


def _inline_code(text: str) -> str:
    if not text:
        return ""
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _clean_inline_joins(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return text


def _wrap_emphasis(inner: str, marker: str) -> str:
    stripped = inner.strip()
    if not stripped:
        return ""
    leading = inner[: len(inner) - len(inner.lstrip())]
    trailing = inner[len(inner.rstrip()) :]
    return f"{leading}{marker}{stripped}{marker}{trailing}"


def _render_inline(nodes: list[DomNode], *, in_pre: bool = False) -> str:
    parts: list[str] = []
    for node in nodes:
        if node.tag == "#text":
            if in_pre:
                parts.append(node.text)
            else:
                collapsed = re.sub(r"[ \t\r\n]+", " ", node.text)
                parts.append(collapsed)
            continue
        tag = node.tag
        if tag == "br":
            parts.append("\n" if in_pre else "  \n")
        elif tag == "code":
            if in_pre:
                parts.append(node.text_content())
            else:
                parts.append(_inline_code(node.text_content()))
        elif tag in {"strong", "b"}:
            parts.append(_wrap_emphasis(_render_inline(node.children), "**"))
        elif tag in {"em", "i"}:
            parts.append(_wrap_emphasis(_render_inline(node.children), "*"))
        elif tag in {"del", "s"}:
            parts.append(_wrap_emphasis(_render_inline(node.children), "~~"))
        elif tag == "a":
            href = (node.attrs.get("href") or "").strip()
            text = _clean_inline_joins(_render_inline(node.children)).strip()
            if href:
                label = text or href
                parts.append(f"[{label}]({escape_markdown_href(href)})")
            else:
                parts.append(text)
        elif tag == "img":
            src = _img_src(node)
            alt = escape_markdown_text((node.attrs.get("alt") or "").strip())
            if src:
                parts.append(f"![{alt}]({escape_markdown_href(src)})")
            elif alt:
                parts.append(alt)
        elif tag in {"iframe", "video", "audio"}:
            parts.append(_media_markdown(node))
        elif tag in {"script", "style", "noscript"}:
            continue
        else:
            parts.append(_render_inline(node.children, in_pre=in_pre))
    return "".join(parts)


def _table_rows(table: DomNode) -> list[list[DomNode]]:
    rows: list[list[DomNode]] = []
    for child in table.children:
        if child.tag == "#text":
            continue
        if child.tag == "tr":
            cells = [c for c in child.children if c.tag in {"th", "td"}]
            if cells:
                rows.append(cells)
        elif child.tag in {"thead", "tbody", "tfoot"}:
            for sub in child.children:
                if sub.tag == "tr":
                    cells = [c for c in sub.children if c.tag in {"th", "td"}]
                    if cells:
                        rows.append(cells)
    return rows


def _render_simple_table(table: DomNode) -> str:
    rows = _table_rows(table)
    if not rows:
        return ""
    col_count = max(len(row) for row in rows)
    if col_count == 0:
        return ""

    def _cell_text(cell: DomNode) -> str:
        raw = _render_inline(cell.children)
        normalized = normalize_whitespace(raw.replace("\n", " "))
        return normalized.replace("|", "\\|")

    rendered_rows = [
        [_cell_text(row[idx]) if idx < len(row) else "" for idx in range(col_count)]
        for row in rows
    ]
    header = rendered_rows[0]
    separator = ["---"] * col_count
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
    ]
    for row in rendered_rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _render_list(node: DomNode, ordered: bool, indent: int = 0) -> str:
    items = [c for c in node.children if c.tag == "li"]
    if not items:
        return ""
    start_num = 1
    if ordered:
        raw_start = (node.attrs.get("start") or "").strip()
        if raw_start.isdigit() and int(raw_start) >= 0:
            start_num = int(raw_start)
    lines: list[str] = []
    prefix_pad = " " * indent
    for offset, item in enumerate(items):
        marker = f"{start_num + offset}. " if ordered else "- "
        sub_indent = indent + (len(marker) if ordered else 2)
        inline_parts: list[DomNode] = []
        nested_blocks: list[str] = []

        def _flush_inline() -> str:
            text = _clean_inline_joins(_render_inline(inline_parts)).strip()
            inline_parts.clear()
            return text

        first_text = ""
        has_block = False
        for child in item.children:
            if child.tag in {"ul", "ol"}:
                if not has_block:
                    first_text = _flush_inline()
                    has_block = True
                elif inline_parts:
                    chunk = _flush_inline()
                    if chunk:
                        nested_blocks.append(chunk)
                sub = _render_list(child, ordered=child.tag == "ol", indent=sub_indent)
                if sub:
                    nested_blocks.append(sub)
            elif child.tag in BLOCK_TAGS:
                if not has_block:
                    first_text = _flush_inline()
                    has_block = True
                elif inline_parts:
                    chunk = _flush_inline()
                    if chunk:
                        nested_blocks.append(chunk)
                rendered = _render_block(child).strip()
                if rendered:
                    if not first_text and not nested_blocks:
                        first_text = rendered
                    else:
                        nested_blocks.append(rendered)
            else:
                inline_parts.append(child)
        if not has_block:
            first_text = _flush_inline()
        elif inline_parts:
            tail = _flush_inline()
            if tail:
                nested_blocks.append(tail)

        if first_text:
            first_lines = first_text.splitlines()
            lines.append(f"{prefix_pad}{marker}{first_lines[0]}")
            for extra_line in first_lines[1:]:
                lines.append(f"{' ' * sub_indent}{extra_line}" if extra_line else "")
        else:
            lines.append(f"{prefix_pad}{marker}".rstrip())
        for block in nested_blocks:
            for block_line in block.splitlines():
                if block_line.startswith(" " * sub_indent) or not block_line.strip():
                    lines.append(block_line)
                else:
                    lines.append(f"{' ' * sub_indent}{block_line}")
    return "\n".join(lines)


def _render_block(node: DomNode) -> str:
    if node.tag == "#text":
        return _clean_inline_joins(_render_inline([node])).strip()
    tag = node.tag
    heading_match = HEADING_RE.match(tag)
    if heading_match:
        level = int(heading_match.group(1))
        text = normalize_whitespace(_render_inline(node.children))
        return f"{'#' * level} {text}".rstrip() if text else ""
    if tag == "hr":
        return "---"
    if tag == "pre":
        lang = _code_language(node)
        raw = node.text_content().replace("\r\n", "\n").rstrip("\n")
        longest = max((len(m.group(0)) for m in re.finditer(r"`+", raw)), default=2)
        fence = "`" * max(3, longest + 1)
        return f"{fence}{lang}\n{raw}\n{fence}"
    if tag == "blockquote":
        inner = _render_blocks(node.children)
        if not inner:
            return ""
        quoted = [f"> {line}" if line else ">" for line in inner.splitlines()]
        return "\n".join(quoted)
    if tag in {"ul", "ol"}:
        return _render_list(node, ordered=tag == "ol")
    if tag == "table":
        if _is_complex_table(node):
            return node.outer_html()
        return _render_simple_table(node)
    if tag in {"iframe", "video", "audio"}:
        return _media_markdown(node)
    if tag == "figure":
        blocks: list[str] = []
        pending_inline: list[DomNode] = []

        def _flush_fig_inline() -> None:
            if not pending_inline:
                return
            rendered = _clean_inline_joins(_render_inline(pending_inline)).strip()
            pending_inline.clear()
            if rendered:
                blocks.append(rendered)

        for child in node.children:
            if child.tag == "figcaption":
                _flush_fig_inline()
                cap = normalize_whitespace(_render_inline(child.children))
                if cap:
                    blocks.append(f"*{cap}*")
            elif child.tag in BLOCK_TAGS:
                _flush_fig_inline()
                rendered = _render_block(child)
                if rendered:
                    blocks.append(rendered)
            else:
                pending_inline.append(child)
        _flush_fig_inline()
        return "\n\n".join(blocks)
    if tag not in BLOCK_TAGS:
        return _clean_inline_joins(_render_inline([node])).strip()
    if tag == "p":
        return _clean_inline_joins(_render_inline(node.children)).strip()
    if any(child.tag in BLOCK_TAGS for child in node.children):
        return _render_blocks(node.children)
    return _clean_inline_joins(_render_inline(node.children)).strip()


def _render_blocks(nodes: list[DomNode]) -> str:
    blocks: list[str] = []
    inline_buf: list[DomNode] = []

    def _flush() -> None:
        if not inline_buf:
            return
        text = _clean_inline_joins(_render_inline(inline_buf)).strip()
        inline_buf.clear()
        if text:
            blocks.append(text)

    for node in nodes:
        if node.tag in BLOCK_TAGS:
            _flush()
            rendered = _render_block(node).strip()
            if rendered:
                blocks.append(rendered)
        else:
            inline_buf.append(node)
    _flush()
    return "\n\n".join(blocks)


def html_to_markdown(
    article: DomNode,
    page_id: str,
    original_links: dict[str, str],
    base_url: str = ORIGIN,
) -> tuple[str, list[str]]:
    definitions = preprocess_article(article, page_id, original_links, base_url)
    body = _render_blocks(article.children).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body, definitions


def format_page_markdown(
    *,
    title: str,
    source_url: str,
    body: str,
    definitions: list[str],
) -> str:
    safe_title = markdown_text(title)
    parts = [
        f"# {safe_title}" if safe_title else "",
        f"知乎链接：{source_url}",
        body.strip(),
        "\n".join(definitions) if definitions else "",
    ]
    return "\n\n".join(part for part in parts if part)


def load_offline_page(archive_dir: Path, page_id: str, page_url: str) -> dict[str, Any]:
    article_json = archive_dir / "article" / f"{page_id}.json"
    if article_json.is_file():
        record = read_json(article_json)
        if str(record.get("id") or "") != page_id:
            raise ValueError(f"第 {page_id} 篇归档 ID 不匹配")
        title = normalize_whitespace(str(record.get("title") or ""))
        if not title:
            raise ValueError(f"第 {page_id} 篇缺少标题")
        return {
            "id": page_id,
            "url": page_url,
            "title": title,
            "source_url": f"https://zhuanlan.zhihu.com/p/{page_id}",
            "article": parse_html_dom(str(record.get("content") or "")),
        }

    answer_json = archive_dir / "answer" / f"{page_id}.json"
    if answer_json.is_file():
        record = read_json(answer_json)
        if str(record.get("id") or "") != page_id:
            raise ValueError(f"第 {page_id} 篇归档 ID 不匹配")
        question = record.get("question") or {}
        question_id = question.get("id")
        title = normalize_whitespace(str(question.get("title") or ""))
        if question_id is None or not title:
            raise ValueError(f"第 {page_id} 篇回答缺少问题信息")
        return {
            "id": page_id,
            "url": page_url,
            "title": title,
            "source_url": f"https://www.zhihu.com/question/{question_id}/answer/{page_id}",
            "article": parse_html_dom(str(record.get("content") or "")),
        }

    html_path = archive_dir / f"{page_id}.html"
    if html_path.is_file():
        return parse_archive_html(
            html_path.read_text(encoding="utf-8"), page_url, page_id
        )

    raise FileNotFoundError(f"本地归档中未找到 {page_id}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"Unexpected redirect to {newurl}",
            headers,
            fp,
        )


_HTTP_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def fetch_remote_page(
    page_id: str,
    page_url: str,
    *,
    timeout: float = 15.0,
) -> dict[str, Any]:
    req = urllib.request.Request(
        page_url,
        headers={"User-Agent": "tm-index-export-markdown/1.0"},
    )
    try:
        with _HTTP_OPENER.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            raw_bytes = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            raw_html = raw_bytes.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"第 {page_id} 篇抓取失败（HTTP {exc.code}）") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"第 {page_id} 篇抓取失败（{exc.reason}）") from exc
    return parse_archive_html(raw_html, page_url, page_id)


def export_markdown(
    text: str,
    *,
    root: Path = DEFAULT_ROOT,
    include_answers: bool = False,
    answer_level: str = "3",
    answer_limit: int | None = 3,
    archive_dir: Path | None = None,
    workers: int = 4,
    timeout: float = 15.0,
    page_fetcher: Callable[[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    identified = identify(text)
    if not identified:
        raise ValueError("未检测到备份链接")

    catalog = read_json(root / "data" / "catalog.json")
    answer_ref_path = root / "data" / "answer-references.json"
    answer_ref_data = read_json(answer_ref_path) if answer_ref_path.is_file() else {}
    answer_index = answer_ref_data.get("answers") or {}
    catalog_by_id, original_links = build_initial_original_links(
        catalog, answer_index
    )

    plan = build_export_plan(
        identified,
        catalog_by_id,
        answer_index,
        include_answers=include_answers,
        answer_level=answer_level,
        answer_limit=answer_limit,
    )
    planned_pages: list[dict[str, str]] = plan["pages"]

    if page_fetcher is not None:
        loader = page_fetcher
    elif archive_dir is not None:
        resolved_archive = archive_dir.resolve()
        loader = lambda pid, purl: load_offline_page(resolved_archive, pid, purl)
    else:
        loader = lambda pid, purl: fetch_remote_page(pid, purl, timeout=timeout)

    def _load_one(page: dict[str, str]) -> dict[str, Any]:
        return loader(page["id"], page["url"])

    loaded_pages: list[dict[str, Any]]
    max_workers = max(1, min(workers, len(planned_pages)))
    if max_workers == 1:
        loaded_pages = [_load_one(p) for p in planned_pages]
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            loaded_pages = list(pool.map(_load_one, planned_pages))

    for page in loaded_pages:
        original_links[page["id"]] = page["source_url"]

    extra_ids: list[str] = []
    seen_extra: set[str] = set()
    for page in loaded_pages:
        for aid in collect_referenced_archive_ids(page["article"], page["url"]):
            if aid not in original_links and aid not in seen_extra:
                seen_extra.add(aid)
                extra_ids.append(aid)

    if extra_ids:
        def _resolve_extra(aid: str) -> tuple[str, str]:
            resolved = loader(aid, archive_url(aid))
            return aid, resolved["source_url"]

        if max_workers == 1 or len(extra_ids) == 1:
            resolved_extras = [_resolve_extra(aid) for aid in extra_ids]
        else:
            with ThreadPoolExecutor(max_workers=min(max_workers, len(extra_ids))) as pool:
                resolved_extras = list(pool.map(_resolve_extra, extra_ids))
        for aid, source_url in resolved_extras:
            original_links[aid] = source_url

    markdown_pages: list[str] = []
    for page in loaded_pages:
        body, definitions = html_to_markdown(
            page["article"], page["id"], original_links, page["url"]
        )
        markdown_pages.append(
            format_page_markdown(
                title=page["title"],
                source_url=page["source_url"],
                body=body,
                definitions=definitions,
            )
        )

    return {
        "markdown": "\n\n---\n\n".join(markdown_pages) + "\n",
        "exported_count": len(loaded_pages),
        "identified_count": len(identified),
        "outside_catalog": plan["outside_catalog"],
    }


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract ZhiHuArchive links from text and export combined Markdown."
    )
    parser.add_argument(
        "-i",
        "--input",
        default="-",
        help="Input text path containing ZhiHuArchive URLs, or '-' for stdin (default).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="-",
        help="Output Markdown path, or '-' for stdout (default).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help=f"tm-index repository root (default: {DEFAULT_ROOT}).",
    )
    parser.add_argument(
        "--include-answers",
        action="store_true",
        help="Append citing Zhihu answers for cataloged articles.",
    )
    parser.add_argument(
        "--answer-level",
        choices=("3", "2", "1", "all"),
        default="3",
        help="Citation level filter when --include-answers is enabled (default: 3 = high).",
    )
    parser.add_argument(
        "--answer-limit",
        type=_positive_int,
        default=3,
        help="Maximum citing answers per article when --include-answers is enabled (default: 3).",
    )
    parser.add_argument(
        "--no-answer-limit",
        action="store_true",
        help="Do not cap the number of citing answers per article.",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="Read local ZhiHuArchive repository instead of fetching over HTTP.",
    )
    parser.add_argument(
        "--workers",
        type=_positive_int,
        default=4,
        help="Concurrent workers for fetching/reading pages (default: 4).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="HTTP request timeout in seconds (default: 15).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.input == "-":
        input_text = sys.stdin.read()
    else:
        input_text = Path(args.input).read_text(encoding="utf-8")

    answer_limit = None if args.no_answer_limit else args.answer_limit

    try:
        result = export_markdown(
            input_text,
            root=args.root.resolve(),
            include_answers=args.include_answers,
            answer_level=args.answer_level,
            answer_limit=answer_limit,
            archive_dir=args.archive,
            workers=args.workers,
            timeout=args.timeout,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output_text = result["markdown"]
    if args.output == "-":
        try:
            sys.stdout.write(output_text)
            sys.stdout.flush()
        except BrokenPipeError:
            pass
    else:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(output_text, encoding="utf-8")
        print(
            f"Exported {result['exported_count']} pages to {output_path}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
