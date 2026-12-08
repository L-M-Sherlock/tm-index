#!/usr/bin/env python3
"""Tests for scripts/export_markdown.py."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import export_markdown  # noqa: E402
import export_txt  # noqa: E402


class _FakeHeaders:
    def __init__(self, charset: str = "utf-8") -> None:
        self._charset = charset

    def get_content_charset(self) -> str:
        return self._charset


class _FakeHttpResponse:
    def __init__(self, body: str, status: int = 200) -> None:
        self._bytes = body.encode("utf-8")
        self.status = status
        self.headers = _FakeHeaders()

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _make_archive_html(
    page_id: str,
    title: str,
    source_url: str,
    body_html: str,
) -> str:
    return (
        "<!doctype html><html><body>"
        f'<h1><a href="{source_url}">{title}</a></h1>'
        f"<article data-pagefind-body>{body_html}</article>"
        "</body></html>"
    )


class ExportMarkdownUnitTests(unittest.TestCase):
    def test_identify_deduplicates_in_first_seen_order(self) -> None:
        text = (
            "先看 http://l-m-sherlock.github.io/ZhiHuArchive/111.html "
            "再看 https://l-m-sherlock.github.io/ZhiHuArchive/222.html?a=1#frag "
            "重复 https://l-m-sherlock.github.io/ZhiHuArchive/111.html"
        )
        self.assertEqual(
            export_markdown.identify(text),
            [
                {
                    "id": "111",
                    "url": "https://l-m-sherlock.github.io/ZhiHuArchive/111.html",
                },
                {
                    "id": "222",
                    "url": "https://l-m-sherlock.github.io/ZhiHuArchive/222.html",
                },
            ],
        )

    def test_build_export_plan_filters_sorts_limits_and_deduplicates(self) -> None:
        pages = [
            {
                "id": "100",
                "url": "https://l-m-sherlock.github.io/ZhiHuArchive/100.html",
            },
            {
                "id": "900",
                "url": "https://l-m-sherlock.github.io/ZhiHuArchive/900.html",
            },
            {
                "id": "20",
                "url": "https://l-m-sherlock.github.io/ZhiHuArchive/20.html",
            },
        ]
        catalog_by_id = {
            "100": {
                "id": "100",
                "cited_by_answer_ids": ["10", "20", "30", "40", "50"],
                "answer_reference_levels": {
                    "10": {"level": 3},
                    "20": {"level": 3},
                    "30": {"level": 3},
                    "40": {"level": 2},
                    "50": {"level": 3},
                },
            }
        }
        answer_index = {
            "10": {"id": "10", "voteup_count": 5, "created_time": 100},
            "20": {"id": "20", "voteup_count": 50, "created_time": 200},
            "30": {"id": "30", "voteup_count": 20, "created_time": 300},
            "40": {"id": "40", "voteup_count": 999, "created_time": 999},
            "50": {"id": "50", "voteup_count": 20, "created_time": 300},
        }

        plan = export_markdown.build_export_plan(
            pages,
            catalog_by_id,
            answer_index,
            include_answers=True,
            answer_level="3",
            answer_limit=3,
        )
        # "20" already in pages, then top remaining eligible among ["20", "50", "30", "10"] is "50", "30" (limit=3 caps before "10").
        self.assertEqual([p["id"] for p in plan["pages"]], ["100", "900", "20", "50", "30"])
        self.assertEqual(plan["outside_catalog"], 1)

        plan_all = export_markdown.build_export_plan(
            [{"id": "100", "url": "https://l-m-sherlock.github.io/ZhiHuArchive/100.html"}],
            catalog_by_id,
            answer_index,
            include_answers=True,
            answer_level="all",
            answer_limit=None,
        )
        self.assertEqual([p["id"] for p in plan_all["pages"]], ["100", "40", "20", "50", "30", "10"])

    def test_html_to_markdown_features_and_footnotes(self) -> None:
        raw_html = _make_archive_html(
            "101",
            "示例 [标题]",
            "https://zhuanlan.zhihu.com/p/101",
            """
            <div class="column" data-pagefind-ignore>导航栏应删除</div>
            <p data-pagefind-ignore>元信息应删除</p>
            <script>alert(1)</script>
            <p onclick="bad()" style="color:red">正文包含 <strong>粗体</strong>、<em>斜体</em>、<del>删除线</del> 和 <code>x &lt; y</code>。</p>
            <p>引用译文：<a href="https://l-m-sherlock.github.io/ZhiHuArchive/202.html#sec">https://l-m-sherlock.github.io/ZhiHuArchive/202.html#sec</a>，另见 <a href="/ZhiHuArchive/303.html">第三篇</a>。</p>
            <h2>小节</h2>
            <blockquote><p>引文第一行</p></blockquote>
            <ul><li>项目一<ul><li>子项目</li></ul></li></ul>
            <ol start="3"><li>第三步</li></ol>
            <pre><code class="language-python">print("hi")</code></pre>
            <figure>
              <img src="data:image/svg+xml;utf8,x" data-actualsrc="https://pic.example.com/a.png" alt="配图">
              <figcaption>图注说明</figcaption>
            </figure>
            <iframe src="https://video.example.com/embed/1" title="嵌入视频"></iframe>
            <table>
              <thead><tr><th>列A</th><th>列B</th></tr></thead>
              <tbody><tr><td>a|1</td><td>b1</td></tr></tbody>
            </table>
            <table>
              <tr><th rowspan="2">合并</th><th>值</th></tr>
              <tr><td>1</td></tr>
            </table>
            <p>注解一<sup data-draft-type="reference" data-numero="1" data-text="注释 [1]">[1]</sup>，重复<sup data-draft-type="reference" data-numero="1" data-text="注释 [1]">[1]</sup>，注解二<sup data-draft-type="reference" data-numero="2" data-text="原文页" data-url="https://l-m-sherlock.github.io/ZhiHuArchive/202.html">[2]</sup>。</p>
            <section data-pagefind-ignore>
              <h2>参考</h2>
              <p>1. <a href="https://l-m-sherlock.github.io/ZhiHuArchive/202.html#ref">链接</a></p>
            </section>
            """,
        )
        parsed = export_markdown.parse_archive_html(
            raw_html,
            "https://l-m-sherlock.github.io/ZhiHuArchive/101.html",
            "101",
        )
        original_links = {
            "101": "https://zhuanlan.zhihu.com/p/101",
            "202": "https://zhuanlan.zhihu.com/p/202",
            "303": "https://www.zhihu.com/question/9/answer/303",
        }
        body, definitions = export_markdown.html_to_markdown(
            parsed["article"], "101", original_links, parsed["url"]
        )
        rendered = export_markdown.format_page_markdown(
            title=parsed["title"],
            source_url=parsed["source_url"],
            body=body,
            definitions=definitions,
        )

        self.assertIn("# 示例 \\[标题\\]", rendered)
        self.assertIn("知乎链接：https://zhuanlan.zhihu.com/p/101", rendered)
        self.assertNotIn("导航栏应删除", rendered)
        self.assertNotIn("元信息应删除", rendered)
        self.assertNotIn("alert(1)", rendered)
        self.assertIn("**粗体**", rendered)
        self.assertIn("*斜体*", rendered)
        self.assertIn("~~删除线~~", rendered)
        self.assertIn("`x < y`", rendered)
        self.assertIn(
            "[https://zhuanlan.zhihu.com/p/202#sec](https://zhuanlan.zhihu.com/p/202#sec)",
            rendered,
        )
        self.assertIn("[第三篇](https://www.zhihu.com/question/9/answer/303)", rendered)
        self.assertIn("## 小节", rendered)
        self.assertIn("> 引文第一行", rendered)
        self.assertIn("- 项目一\n  - 子项目", rendered)
        self.assertIn("3. 第三步", rendered)
        self.assertIn("```python\nprint(\"hi\")\n```", rendered)
        self.assertIn("![配图](https://pic.example.com/a.png)", rendered)
        self.assertIn("*图注说明*", rendered)
        self.assertIn("[嵌入视频](https://video.example.com/embed/1)", rendered)
        self.assertIn("| 列A | 列B |\n| --- | --- |\n| a\\|1 | b1 |", rendered)
        self.assertIn('<table>', rendered)
        self.assertIn('rowspan="2"', rendered)
        self.assertEqual(rendered.count("[^article-101-1]"), 3)  # two refs + one def
        self.assertIn(
            "[^article-101-1]: 注释 \\[1\\] [链接](<https://zhuanlan.zhihu.com/p/202#ref>)",
            rendered,
        )
        self.assertIn(
            "[^article-101-2]: 原文页 [链接](<https://zhuanlan.zhihu.com/p/202>)",
            rendered,
        )
        self.assertNotIn("## 参考", rendered)

    def test_parse_archive_html_rejects_mismatched_source_url(self) -> None:
        bad_html = _make_archive_html(
            "101",
            "标题",
            "https://zhuanlan.zhihu.com/p/999",
            "<p>内容</p>",
        )
        with self.assertRaises(ValueError):
            export_markdown.parse_archive_html(
                bad_html,
                "https://l-m-sherlock.github.io/ZhiHuArchive/101.html",
                "101",
            )


class ExportMarkdownIntegrationTests(unittest.TestCase):
    def _write_sample_workspace(self, tmp: Path) -> tuple[Path, Path]:
        repo = tmp / "tm-index"
        (repo / "data").mkdir(parents=True)
        catalog = {
            "metadata": {},
            "articles": [
                {
                    "id": "101",
                    "title": "第一篇译文",
                    "date": "2024-01-01",
                    "url": "https://zhuanlan.zhihu.com/p/101",
                    "archive_url": "https://l-m-sherlock.github.io/ZhiHuArchive/101.html",
                    "created_time": 1700000000,
                    "original_authors": ["作者甲"],
                    "publisher": "译者乙",
                    "keywords": ["记忆"],
                    "summary": "摘要内容",
                    "cited_by_answer_ids": ["501", "502"],
                    "answer_reference_levels": {
                        "501": {"level": 3},
                        "502": {"level": 2},
                    },
                }
            ],
        }
        answer_refs = {
            "metadata": {},
            "answers": {
                "501": {
                    "id": "501",
                    "url": "https://www.zhihu.com/question/88/answer/501",
                    "title": "高引用回答问题",
                    "voteup_count": 30,
                    "created_time": 1700000100,
                    "question_id": "88",
                },
                "502": {
                    "id": "502",
                    "url": "https://www.zhihu.com/question/88/answer/502",
                    "title": "中引用回答问题",
                    "voteup_count": 90,
                    "created_time": 1700000200,
                    "question_id": "88",
                },
            },
            "edges": [],
        }
        (repo / "data" / "catalog.json").write_text(
            json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
        )
        (repo / "data" / "answer-references.json").write_text(
            json.dumps(answer_refs, ensure_ascii=False), encoding="utf-8"
        )

        archive = tmp / "ZhiHuArchive"
        (archive / "article").mkdir(parents=True)
        (archive / "answer").mkdir(parents=True)
        (archive / "article" / "101.json").write_text(
            json.dumps(
                {
                    "id": 101,
                    "title": "第一篇译文",
                    "content": '<p>参见 <a href="https://l-m-sherlock.github.io/ZhiHuArchive/502.html">中引用</a>。</p>',
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (archive / "answer" / "501.json").write_text(
            json.dumps(
                {
                    "id": 501,
                    "question": {"id": 88, "title": "高引用回答问题"},
                    "content": "<p>高引用回答正文。</p>",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return repo, archive

    def test_offline_archive_and_pipe_from_export_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            repo, archive = self._write_sample_workspace(Path(tmpdir))
            catalog = export_markdown.read_json(repo / "data" / "catalog.json")
            txt_output = export_txt.format_txt(catalog["articles"])
            out_md = Path(tmpdir) / "out.md"
            stdin_buf = io.StringIO(txt_output)
            stderr_buf = io.StringIO()
            with patch.object(sys, "stdin", stdin_buf), patch.object(
                sys, "stderr", stderr_buf
            ):
                rc = export_markdown.main(
                    [
                        "--root",
                        str(repo),
                        "--archive",
                        str(archive),
                        "--include-answers",
                        "--answer-level",
                        "3",
                        "-o",
                        str(out_md),
                    ]
                )
            self.assertEqual(rc, 0)
            content = out_md.read_text(encoding="utf-8")
            self.assertIn("# 第一篇译文", content)
            self.assertIn("[中引用](https://www.zhihu.com/question/88/answer/502)", content)
            self.assertIn("---", content)
            self.assertIn("# 高引用回答问题", content)
            self.assertIn("高引用回答正文。", content)

    def test_http_mode_and_abort_without_partial_output_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            repo, _ = self._write_sample_workspace(Path(tmpdir))
            html_101 = _make_archive_html(
                "101",
                "第一篇译文",
                "https://zhuanlan.zhihu.com/p/101",
                "<p>远端抓取正文。</p>",
            )

            def _fake_open(req: urllib.request.Request, timeout: float = 15.0):
                if req.full_url.endswith("/101.html"):
                    return _FakeHttpResponse(html_101)
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

            with patch.object(export_markdown._HTTP_OPENER, "open", side_effect=_fake_open):
                ok_out = Path(tmpdir) / "ok.md"
                in_txt = Path(tmpdir) / "in.txt"
                in_txt.write_text(
                    "https://l-m-sherlock.github.io/ZhiHuArchive/101.html",
                    encoding="utf-8",
                )
                rc = export_markdown.main(
                    ["--root", str(repo), "-i", str(in_txt), "-o", str(ok_out)]
                )
                self.assertEqual(rc, 0)
                self.assertIn("远端抓取正文。", ok_out.read_text(encoding="utf-8"))

                fail_out = Path(tmpdir) / "fail.md"
                in_txt.write_text(
                    "https://l-m-sherlock.github.io/ZhiHuArchive/101.html\n"
                    "https://l-m-sherlock.github.io/ZhiHuArchive/501.html",
                    encoding="utf-8",
                )
                stderr_buf = io.StringIO()
                with patch.object(sys, "stderr", stderr_buf):
                    rc_fail = export_markdown.main(
                        ["--root", str(repo), "-i", str(in_txt), "-o", str(fail_out)]
                    )
                self.assertEqual(rc_fail, 1)
                self.assertFalse(fail_out.exists())
                self.assertIn("HTTP 404", stderr_buf.getvalue())

    def test_no_redirect_handler_raises_http_error(self) -> None:
        handler = export_markdown._NoRedirectHandler()
        req = urllib.request.Request("https://example.com/a.html")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(req, None, 302, "Found", {}, "https://example.com/b.html")
        self.assertEqual(ctx.exception.code, 302)


if __name__ == "__main__":
    unittest.main()
