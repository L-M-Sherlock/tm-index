#!/usr/bin/env python3
"""Export catalog summaries as plain TXT matching index.html's exportFiltered()."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from site_catalog import read_site_catalog, verify_export_inventory


ROOT = Path(__file__).resolve().parents[1]
INCLUDED_DECISIONS = {"translation", "translated_excerpt", "translated_adaptation"}


def author_text(row: dict) -> str:
    """Format original author attribution identically to index.html."""
    if row.get("original_author_status") == "not_applicable":
        return "无外文原作者（中文整理）"
    names = "、".join(row.get("original_authors") or ())
    if not names:
        return "原作者待确认"
    suffix = "（归属待确认）" if row.get("original_author_status") == "partial" else ""
    return names + suffix


def _haystack(row: dict, answer_index: dict) -> str:
    parts = [
        row.get("title", ""),
        row.get("summary", ""),
        *(row.get("keywords") or ()),
        *(row.get("original_keywords") or ()),
        *(row.get("original_authors") or ()),
        *(row.get("original_author_aliases") or ()),
        *(item.get("title", "") for item in (row.get("references") or ())),
        *(item.get("title", "") for item in (row.get("referenced_by") or ())),
        *((answer_index.get(aid) or {}).get("title", "") for aid in (row.get("cited_by_answer_ids") or ())),
        row.get("scope_reason", ""),
        row.get("id", ""),
    ]
    return " ".join(parts).lower()


def filter_rows(
    rows: dict[str, dict],
    export_order: list[str],
    answer_index: dict[str, dict],
    *,
    query: str = "",
    keyword: str | None = None,
    publisher: str | None = None,
    author: str | None = None,
) -> list[dict]:
    """Filter catalog rows in chronological exportOrder."""
    tokens = query.strip().lower().split()
    selected = []
    for article_id in export_order:
        row = rows[article_id]
        if row.get("decision") not in INCLUDED_DECISIONS:
            continue
        if keyword and keyword not in (row.get("keywords") or ()):
            continue
        if publisher and row.get("publisher") != publisher:
            continue
        if author == "__pending__":
            if row.get("original_author_status") not in {"partial", "unresolved"}:
                continue
        elif author == "__not_applicable__":
            if row.get("original_author_status") != "not_applicable":
                continue
        elif author:
            if author not in (row.get("original_authors") or ()):
                continue
        if tokens:
            haystack = _haystack(row, answer_index)
            if not all(token in haystack for token in tokens):
                continue
        selected.append(row)
    return selected


def format_txt(rows: list[dict]) -> str:
    """Format selected rows into plain TXT identically to index.html."""
    lines = [
        "Thoughts Memo 汉化组译文摘要汇编",
        f"共 {len(rows)} 篇；按知乎发表时间从早到晚排列。",
        "",
    ]
    for index, row in enumerate(rows, 1):
        lines.extend([
            f"{index}. {row['title']}",
            f"日期：{row['date']}",
            f"备份链接：{row['archive_url']}",
            f"作者：{author_text(row)}",
            f"标签：{'、'.join(row['keywords'])}",
            f"总结：{row['summary']}",
            "",
        ])
    return "\n".join(lines).rstrip("\n") + "\n"


def export_txt(
    root: Path | str = ROOT,
    *,
    query: str = "",
    keyword: str | None = None,
    publisher: str | None = None,
    author: str | None = None,
) -> str:
    """Read the static site catalog and render filtered TXT output."""
    _, rows, embedded, _, _ = read_site_catalog(root)
    export_order = verify_export_inventory(rows, embedded)
    answer_index = embedded.get("answerIndex") or {}
    selected = filter_rows(
        rows,
        export_order,
        answer_index,
        query=query,
        keyword=keyword,
        publisher=publisher,
        author=author,
    )
    return format_txt(selected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="tm-index repository root")
    parser.add_argument("-o", "--output", default="-", help="output file path, or '-' for stdout")
    parser.add_argument("--query", default="", help="whitespace-separated search tokens")
    parser.add_argument("--keyword", help="exact canonical keyword filter")
    parser.add_argument("--publisher", help="exact publisher filter")
    parser.add_argument("--author", help="exact original author filter (or __pending__ / __not_applicable__)")
    args = parser.parse_args(argv)
    try:
        text = export_txt(
            args.root,
            query=args.query,
            keyword=args.keyword,
            publisher=args.publisher,
            author=args.author,
        )
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"{error}\n")
    if args.output == "-":
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except BrokenPipeError:
            pass
    else:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
