"""Tests for scripts/export_txt.py and parity with index.html TXT export."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import export_txt as exporter  # noqa: E402
import site_catalog  # noqa: E402


class ExportTxtTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.articles = [
            {
                "id": "2",
                "title": "第二篇：多作者文章",
                "publisher": "Thoughts Memo",
                "date": "2026-02-01",
                "archive_url": "https://l-m-sherlock.github.io/ZhiHuArchive/2.html",
                "decision": "translation",
                "scope_reason": "完整翻译",
                "keywords": ["AI对齐", "人工智能安全"],
                "original_keywords": ["AI 对齐"],
                "original_authors": ["Alice", "Bob"],
                "original_author_aliases": ["A. Smith"],
                "original_author_status": "partial",
                "summary": "第一段。\n\n第二段。",
                "references": [{"id": "1", "title": "第一篇：引文测试"}],
                "referenced_by": [],
                "cited_by_answer_ids": ["100"],
            },
            {
                "id": "1",
                "title": "第一篇：中文整理",
                "publisher": "Jarrett Ye",
                "date": "2026-01-01",
                "archive_url": "https://l-m-sherlock.github.io/ZhiHuArchive/1.html",
                "decision": "translated_excerpt",
                "scope_reason": "节选编译",
                "keywords": ["间隔重复"],
                "original_authors": [],
                "original_author_status": "not_applicable",
                "summary": "单段总结。",
                "references": [],
                "referenced_by": [{"id": "2", "title": "第二篇：多作者文章"}],
                "cited_by_answer_ids": [],
            },
            {
                "id": "3",
                "title": "第三篇：待确认作者",
                "publisher": "Thoughts Memo",
                "date": "2026-03-01",
                "archive_url": "https://l-m-sherlock.github.io/ZhiHuArchive/3.html",
                "decision": "translated_adaptation",
                "scope_reason": "编译改写",
                "keywords": ["认知偏差"],
                "original_authors": [],
                "original_author_status": "unresolved",
                "summary": "待确认作者总结。",
                "references": [],
                "referenced_by": [],
                "cited_by_answer_ids": [],
            },
            {
                "id": "4",
                "title": "第四篇：已排除",
                "publisher": "Jarrett Ye",
                "date": "2026-04-01",
                "archive_url": "https://l-m-sherlock.github.io/ZhiHuArchive/4.html",
                "decision": "excluded",
                "scope_reason": "原创非译文",
                "keywords": ["杂项"],
                "original_authors": ["Jarrett Ye"],
                "original_author_status": "resolved",
                "summary": "不应导出。",
                "references": [],
                "referenced_by": [],
                "cited_by_answer_ids": [],
            },
        ]
        metadata = {"included_articles": 4}
        catalog = {"metadata": metadata, "articles": self.articles}
        embedded = {
            "records": self.articles,
            "report": metadata,
            "answerIndex": {"100": {"id": "100", "title": "回答问题标题"}},
            "exportOrder": ["1", "2", "3", "4"],
        }
        (self.root / "data/catalog.json").write_text(site_catalog.json_text(catalog), encoding="utf-8")
        (self.root / "data/validation.json").write_text(site_catalog.json_text(metadata), encoding="utf-8")
        payload = json.dumps(embedded, ensure_ascii=False)
        (self.root / "index.html").write_text(
            f'<html><body><script id="catalog-data" type="application/json">{payload}</script></body></html>',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_author_text_matches_browser_rules(self):
        self.assertEqual(exporter.author_text({"original_author_status": "not_applicable"}), "无外文原作者（中文整理）")
        self.assertEqual(
            exporter.author_text({"original_authors": ["Alice", "Bob"], "original_author_status": "partial"}),
            "Alice、Bob（归属待确认）",
        )
        self.assertEqual(
            exporter.author_text({"original_authors": ["Alice"], "original_author_status": "resolved"}),
            "Alice",
        )
        self.assertEqual(exporter.author_text({"original_authors": []}), "原作者待确认")

    def test_export_preserves_order_excludes_non_included_and_keeps_paragraphs(self):
        output = exporter.export_txt(self.root)
        expected = "\n".join([
            "Thoughts Memo 汉化组译文摘要汇编",
            "共 3 篇；按知乎发表时间从早到晚排列。",
            "",
            "1. 第一篇：中文整理",
            "日期：2026-01-01",
            "备份链接：https://l-m-sherlock.github.io/ZhiHuArchive/1.html",
            "作者：无外文原作者（中文整理）",
            "标签：间隔重复",
            "总结：单段总结。",
            "",
            "2. 第二篇：多作者文章",
            "日期：2026-02-01",
            "备份链接：https://l-m-sherlock.github.io/ZhiHuArchive/2.html",
            "作者：Alice、Bob（归属待确认）",
            "标签：AI对齐、人工智能安全",
            "总结：第一段。\n\n第二段。",
            "",
            "3. 第三篇：待确认作者",
            "日期：2026-03-01",
            "备份链接：https://l-m-sherlock.github.io/ZhiHuArchive/3.html",
            "作者：原作者待确认",
            "标签：认知偏差",
            "总结：待确认作者总结。",
            "",
        ]).rstrip("\n") + "\n"
        self.assertEqual(output, expected)

    def test_filters_match_keyword_publisher_author_and_query(self):
        self.assertIn("共 1 篇", exporter.export_txt(self.root, keyword="AI对齐"))
        self.assertIn("共 1 篇", exporter.export_txt(self.root, publisher="Jarrett Ye"))
        self.assertIn("共 2 篇", exporter.export_txt(self.root, author="__pending__"))
        self.assertIn("共 1 篇", exporter.export_txt(self.root, author="__not_applicable__"))
        self.assertIn("共 1 篇", exporter.export_txt(self.root, author="Bob"))
        self.assertIn("共 1 篇", exporter.export_txt(self.root, query="a. smith 回答问题标题"))
        self.assertEqual(
            exporter.export_txt(self.root, query="不存在的词"),
            "Thoughts Memo 汉化组译文摘要汇编\n共 0 篇；按知乎发表时间从早到晚排列。\n",
        )

    def test_cli_writes_file_and_stdout(self):
        out_file = self.root / "out/summaries.txt"
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            rc_stdout = exporter.main(["--root", str(self.root), "-o", "-"])
        rc_file = exporter.main(["--root", str(self.root), "-o", str(out_file)])
        self.assertEqual(rc_stdout, 0)
        self.assertEqual(rc_file, 0)
        self.assertEqual(out_file.read_text(encoding="utf-8"), stdout.getvalue())

    def test_live_catalog_matches_index_html_export_byte_for_byte(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")
        node_script = """
const fs = require('node:fs');
const html = fs.readFileSync('index.html', 'utf8');
const m = html.match(/<script id="catalog-data" type="application\\/json">([\\s\\S]*?)<\\/script>/);
const { records, exportOrder } = JSON.parse(m[1]);
const included = new Set(['translation', 'translated_excerpt', 'translated_adaptation']);
const authorText = r => {
  const names = (r.original_authors || []).join('、');
  if (r.original_author_status === 'not_applicable') return '无外文原作者（中文整理）';
  return names ? names + (r.original_author_status === 'partial' ? '（归属待确认）' : '') : '原作者待确认';
};
const exportRank = new Map(exportOrder.map((id, index) => [id, index]));
const rows = records.filter(r => included.has(r.decision)).sort((a, b) => exportRank.get(a.id) - exportRank.get(b.id));
const lines = ['Thoughts Memo 汉化组译文摘要汇编', `共 ${rows.length} 篇；按知乎发表时间从早到晚排列。`, ''];
rows.forEach((r, index) => lines.push(
  `${index + 1}. ${r.title}`,
  `日期：${r.date}`,
  `备份链接：${r.archive_url}`,
  `作者：${authorText(r)}`,
  `标签：${r.keywords.join('、')}`,
  `总结：${r.summary}`,
  ''
));
process.stdout.write(lines.join('\\n').replace(/\\n+$/, '') + '\\n');
"""
        js_txt = subprocess.check_output(["node", "-e", node_script], cwd=ROOT, text=True)
        py_txt = exporter.export_txt(ROOT)
        self.assertEqual(py_txt, js_txt)


if __name__ == "__main__":
    unittest.main()
