# -*- coding: utf-8 -*-
"""0.9.7 변환기 시험. 합성 문서만 쓴다(실무 자료 없음)."""
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from arodam import converter as c

HP = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head"'
HEAD = (f'<hh:head {HP}><hh:charPr id="0"/><hh:charPr id="1"><hh:supscript/></hh:charPr><hh:charPr id="2"><hh:subscript/></hh:charPr>'
        '<hh:style id="9" name="개요 1" engName="Outline 1"/></hh:head>')


def t(s, ch="0"):
    return f'<hp:run charPrIDRef="{ch}"><hp:t>{s}</hp:t></hp:run>'


def p(inner, style="0"):
    return f'<hp:p styleIDRef="{style}">{inner}</hp:p>'


def cell(r, col, s, rs=1, cs=1):
    return (f'<hp:tc><hp:subList>{p(t(s))}</hp:subList><hp:cellAddr colAddr="{col}" rowAddr="{r}"/>'
            f'<hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')


def hwpx(tmp, *paras, raw=None, name="a.hwpx", head=HEAD):
    f = tmp / name
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Contents/header.xml", head)
        z.writestr("Contents/section0.xml", raw or f'<hs:sec {HP}>{"".join(paras)}</hs:sec>')
    return f


def run(f):
    r = c.convert_file(f)
    return r


def r_repr(loc):
    return repr(loc.get("r") or loc.get("b"))[:300]


class ConvertTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)

    def patch(self, obj, name, value):
        m = mock.patch.object(obj, name, value)
        m.start()
        self.addCleanup(m.stop)

    def test_superscript_keeps_number_meaning(self):
        r = run(hwpx(self.tmp, p(t("8.47235 × 10") + t("14", "1") + t(" CO") + t("2", "2"))))
        self.assertTrue(r["body"] == "8.47235 × 10<sup>14</sup> CO<sub>2</sub>", r_repr(locals()))

    def test_blank_superscript_is_not_tagged(self):
        self.assertTrue(run(hwpx(self.tmp, p(t("가") + t(" ", "1") + t("나"))))["body"] == "가 나", r_repr(locals()))

    def test_footnote_moves_out_of_sentence(self):
        note = f'<hp:run><hp:ctrl><hp:footNote><hp:subList>{p(t("안전법 11조"))}</hp:subList></hp:footNote></hp:ctrl></hp:run>'
        b = run(hwpx(self.tmp, p(t("전면 개정") + note + t("에 따라"))))["body"]
        self.assertTrue("전면 개정[^1]에 따라" in b, r_repr(locals()))
        self.assertTrue("[^1]: 안전법 11조" in b, r_repr(locals()))

    def test_header_footer_not_in_body(self):
        hd = f'<hp:run><hp:ctrl><hp:header><hp:subList>{p(t("제Ⅱ편"))}</hp:subList></hp:header></hp:ctrl></hp:run>'
        b = run(hwpx(self.tmp, p(hd + t("본문"))))["body"]
        self.assertTrue(b.startswith("본문"), r_repr(locals()))
        self.assertTrue("## Header / Footer\n\n제Ⅱ편" in b, r_repr(locals()))

    def test_equation_source_is_kept(self):
        eq = '<hp:run><hp:equation><hp:script>Q = A `V</hp:script></hp:equation></hp:run>'
        self.assertTrue("`수식: Q = A V`" in run(hwpx(self.tmp, p(t("유량") + eq)))["body"], r_repr(locals()))

    def test_merged_cells_differ_from_blank(self):
        tbl = ('<hp:run><hp:tbl><hp:tr>' + cell(0, 0, "가", rs=2) + cell(0, 1, "나", cs=2) + "</hp:tr><hp:tr>"
               + cell(1, 1, "") + cell(1, 2, "다") + "</hp:tr></hp:tbl></hp:run>")
        r = run(hwpx(self.tmp, p(tbl)))
        L = r["body"].split("\n")
        self.assertTrue(L[0] == "| 가 | 나 | ← |", r_repr(locals()))
        self.assertTrue(L[2] == "| ↑ |  | 다 |", r_repr(locals()))
        self.assertTrue(any("합쳐진 칸" in n for n in r["notes"]), r_repr(locals()))

    def test_space_aligned_table_keeps_spacing(self):
        rows = ["  연도     1월    2월", "  1966    6.40   30.50", "  1967   26.80   13.00"]
        b = run(hwpx(self.tmp, p(t("101 측정구간")), *[p(t(x)) for x in rows], p(t("끝"))))["body"]
        self.assertTrue(b == "101 측정구간\n\n```text\n" + "\n".join(x[2:] for x in rows) + "\n```\n\n끝", r_repr(locals()))

    def test_spread_title_is_not_a_table(self):
        b = run(hwpx(self.tmp, *[p(t("건   설   교   통   부"))] * 4))["body"]
        self.assertTrue("```" not in b, r_repr(locals()))

    def test_heading_and_title(self):
        r = run(hwpx(self.tmp, p(t("총 설"), "9"), p(t("본문"))))
        self.assertTrue(r["title"] == "총 설", r_repr(locals()))
        self.assertTrue(r["body"].startswith("## 총 설"), r_repr(locals()))

    def test_large_section_is_read(self):
        import random
        rnd = random.Random(1)
        para = [p(t(f"{rnd.random():.12f} {i}")) for i in range(230000)]
        f = hwpx(self.tmp, *para)
        with zipfile.ZipFile(f) as z:
            self.assertTrue(z.getinfo("Contents/section0.xml").file_size > c.MAX_ENTRY_BYTES, r_repr(locals()))
        r = run(f)
        self.assertTrue(r["status"] == "ok", r_repr(locals()))
        self.assertTrue(r["body"].count("\n\n") == 229999, r_repr(locals()))

    def test_zip_bomb_still_rejected(self):
        f = hwpx(self.tmp, raw=f'<hs:sec {HP}>' + " " * (30 * 1024 * 1024) + "</hs:sec>")
        self.assertTrue(run(f)["status"] == "rejected_zip_limits", r_repr(locals()))

    def test_section_limit(self):
        self.patch(c, "MAX_HWPX_SECTION_BYTES", 100)
        self.assertTrue(run(hwpx(self.tmp, p(t("가" * 200))))["status"] == "rejected_zip_limits", r_repr(locals()))

    def test_dtd_rejected(self):
        for dtd in ['<!DOCTYPE a [<!ENTITY x "y">]>', '<!ENTITY x "y">']:
            self.assertTrue(run(hwpx(self.tmp, raw=f'<?xml version="1.0"?>{dtd}<hs:sec {HP}/>'))["status"] == "rejected_xml_dtd", r_repr(locals()))

    def test_dtd_rejected_in_utf16_without_bom(self):
        # 표준 파서는 BOM이 없는 UTF-16도 읽는다. 바이트만 보면 "<!DOCTYPE" 사이에 NUL이 끼어 지나칠 수 있다.
        xml = f'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><hs:sec {HP}>{p(t("&x;"))}</hs:sec>'
        self.assertEqual(run(hwpx(self.tmp, raw=xml.encode("utf-16-le")))["status"], "rejected_xml_dtd")
        for enc in ("utf-16-le", "utf-16-be"):
            for f in (c.safe_xml, lambda d: list(c.iter_xml_children(d, "p"))):
                with self.assertRaises(c.ConvertStatus) as e:
                    f(xml.encode(enc))
                self.assertEqual(e.exception.status, "rejected_xml_dtd")

    def test_section_inside_wrapper_is_read(self):
        r = run(hwpx(self.tmp, raw=f'<hs:wrap {HP}><hs:sec>{p(t("첫 문단"))}{p(t("둘째 문단"))}</hs:sec></hs:wrap>'))
        self.assertEqual(r["body"], "첫 문단\n\n둘째 문단")

    def test_broken_xml(self):
        self.assertTrue(run(hwpx(self.tmp, raw=f"<hs:sec {HP}><hp:p>"))["status"] == "rejected_xml", r_repr(locals()))

    # --- 자동 번호 ---------------------------------------------------------
    NUM_HEAD = (f'<hh:head {HP}>'
                '<hh:paraPr id="10"><hh:heading type="NUMBER" idRef="7" level="0"/></hh:paraPr>'
                '<hh:paraPr id="11"><hh:heading type="OUTLINE" idRef="0" level="0"/></hh:paraPr>'
                '<hh:paraPr id="12"><hh:heading type="OUTLINE" idRef="0" level="1"/></hh:paraPr>'
                '<hh:paraPr id="13"><hh:heading type="BULLET" idRef="1" level="0"/></hh:paraPr>'
                '<hh:numbering id="7"><hh:paraHead start="1" level="1" numFormat="DIGIT">(^1)</hh:paraHead></hh:numbering>'
                '<hh:numbering id="2"><hh:paraHead start="1" level="1" numFormat="DIGIT">제^1장</hh:paraHead>'
                '<hh:paraHead start="1" level="2" numFormat="HANGUL_SYLLABLE">^1.^2</hh:paraHead></hh:numbering>'
                '<hh:bullet id="1" char="&#xF09F;"/></hh:head>')

    def test_auto_numbers_are_restored(self):
        def q(s, pr, first=""):
            return f'<hp:p paraPrIDRef="{pr}">{first}{t(s)}</hp:p>'
        sec = '<hp:run><hp:secPr outlineShapeIDRef="2"/></hp:run>'
        body = run(hwpx(self.tmp, q("총칙", 11, sec), q("목적", 12), q("범위", 12), q("조사", 11), q("항목", 12), q("하나", 10), q("둘", 10),
                        q("점", 13), head=self.NUM_HEAD))["body"]
        self.assertEqual([x for x in body.split("\n") if x],
                         ["제1장 총칙", "1.가 목적", "1.나 범위", "제2장 조사", "2.가 항목", "(1) 하나", "(2) 둘", "• 점"])

    def test_default_outline_numbers(self):
        body = run(hwpx(self.tmp, f'<hp:p paraPrIDRef="11">{t("총칙")}</hp:p>', f'<hp:p paraPrIDRef="12">{t("목적")}</hp:p>', head=self.NUM_HEAD))["body"]
        self.assertIn("1. 총칙", body)
        self.assertIn("1.1. 목적", body)

    def test_numbers_continue_inside_cells(self):
        c1 = (f'<hp:tc><hp:subList><hp:p paraPrIDRef="10">{t("칸 안")}</hp:p></hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>')
        body = run(hwpx(self.tmp, f'<hp:p paraPrIDRef="10">{t("앞")}</hp:p>', p(f'<hp:tbl><hp:tr>{c1}{cell(0, 1, "값")}</hp:tr></hp:tbl>'),
                        f'<hp:p paraPrIDRef="10">{t("뒤")}</hp:p>', head=self.NUM_HEAD))["body"]
        self.assertIn("| (2) 칸 안 | 값 |", body)
        self.assertIn("(3) 뒤", body)

    def test_number_shapes(self):
        self.assertEqual([c.number_text(n, f) for n, f in ((3, "DIGIT"), (15, "HANGUL_SYLLABLE"), (2, "HANGUL_JAMO"), (3, "LATIN_SMALL"), (14, "ROMAN_CAPITAL"),
                                                          (4, "CIRCLED_DIGIT"), (2, "CIRCLED_HANGUL_SYLLABLE"), (25, "CIRCLED_DIGIT"))],
                         ["3", "거", "ㄴ", "c", "XIV", "④", "㉯", "25"])

    # --- 표 제목·상자·안쪽 표 ------------------------------------------------
    def test_caption_stays_with_table(self):
        def tb(side):
            return (f'<hp:tbl><hp:caption side="{side}"><hp:subList>{p(t("표 2.1 조사 항목"))}</hp:subList></hp:caption>'
                    f'<hp:tr>{cell(0, 0, "항목")}{cell(0, 1, "값")}</hp:tr></hp:tbl>')
        top = run(hwpx(self.tmp, p(tb("TOP"))))["body"]
        self.assertLess(top.index("**표 2.1 조사 항목**"), top.index("| 항목 | 값 |"))
        low = run(hwpx(self.tmp, p(tb("BOTTOM"))))["body"]
        self.assertGreater(low.index("**표 2.1 조사 항목**"), low.index("| 항목 | 값 |"))

    def test_caption_auto_number(self):
        cap = '<hp:run><hp:t>표 </hp:t><hp:ctrl><hp:autoNum num="4" numType="TABLE"/></hp:ctrl><hp:t> 유량</hp:t></hp:run>'
        body = run(hwpx(self.tmp, p(f'<hp:tbl><hp:caption side="TOP"><hp:subList>{p(cap)}</hp:subList></hp:caption><hp:tr>{cell(0, 0, "가")}{cell(0, 1, "나")}</hp:tr></hp:tbl>')))["body"]
        self.assertIn("**표 4 유량**", body)

    def test_single_cell_table_is_a_box(self):
        one = f'<hp:tc><hp:subList>{p(t("첫 줄"))}{p(t("둘째 줄"))}</hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/></hp:tc>'
        body = run(hwpx(self.tmp, p(f"<hp:tbl><hp:tr>{one}</hp:tr></hp:tbl>")))["body"]
        self.assertIn("> 첫 줄\n>\n> 둘째 줄", body)
        self.assertNotIn("|", body)

    def test_inner_table_keeps_columns(self):
        inner = f'<hp:tbl><hp:tr>{cell(0, 0, "유형")}{cell(0, 1, "내용")}</hp:tr><hp:tr>{cell(1, 0, "장비")}{cell(1, 1, "배관")}</hp:tr></hp:tbl>'
        big = f'<hp:tc><hp:subList>{p(t("결과"))}{p(inner)}</hp:subList><hp:cellAddr colAddr="1" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>'
        body = run(hwpx(self.tmp, p(f'<hp:tbl><hp:tr>{cell(0, 0, "구분")}{big}</hp:tr></hp:tbl>')))["body"]
        self.assertIn("| 구분 | 결과<br>[안쪽 표 1] |", body)
        self.assertIn("**[안쪽 표 1]**\n\n| 유형 | 내용 |\n|---|---|\n| 장비 | 배관 |", body)

    def test_long_cell_is_not_cut(self):
        long = "가" * 1500 + "끝"
        r = run(hwpx(self.tmp, p('<hp:tbl><hp:tr>' + cell(0, 0, "현행") + cell(0, 1, long) + '</hp:tr></hp:tbl>')))
        self.assertIn(long, r["body"])
        self.assertFalse(r["truncated"])

    def test_docx_long_cell_is_not_cut(self):
        f = self.tmp / "a.docx"
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        long = "나" * 1500 + "끝"
        cells = "".join(f"<w:tc><w:p><w:r><w:t>{x}</w:t></w:r></w:p></w:tc>" for x in ("현행", long))
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", f"<w:document {w}><w:body><w:tbl><w:tr>{cells}</w:tr></w:tbl></w:body></w:document>")
        self.assertIn(long, run(f)["body"])

    def test_cut_cell_is_reported(self):
        self.patch(c, "DOC_CELL_MAX_CHARS", 50)
        r = run(hwpx(self.tmp, p('<hp:tbl><hp:tr>' + cell(0, 0, "가" * 80) + cell(0, 1, "짧은 글") + '</hp:tr></hp:tbl>')))
        self.assertTrue(r["truncated"])
        self.assertTrue(any("칸 1개" in n for n in r["notes"]), r["notes"])

    def test_wide_table_keeps_right_cells(self):
        row = "".join(cell(0, i, f"칸{i}") for i in range(60))
        r = run(hwpx(self.tmp, p(f"<hp:tbl><hp:tr>{row}</hp:tr></hp:tbl>")))
        self.assertIn("칸59", r["body"])
        self.assertFalse(r["truncated"])

    def test_docx_wide_table_keeps_right_cells(self):
        f = self.tmp / "a.docx"
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        cells = "".join(f"<w:tc><w:p><w:r><w:t>칸{i}</w:t></w:r></w:p></w:tc>" for i in range(60))
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", f"<w:document {w}><w:body><w:tbl><w:tr>{cells}</w:tr></w:tbl></w:body></w:document>")
        self.assertIn("칸59", run(f)["body"])

    def test_oversized_table_is_reported(self):
        rows = "".join("<hp:tr>" + "".join(cell(i, j, f"{i}행{j}열") for j in range(4)) + "</hp:tr>" for i in range(4))
        for name, value, lost in (("DOC_TABLE_MAX_COLS", 3, "0행3열"), ("DOC_TABLE_MAX_ROWS", 3, "3행0열")):
            with mock.patch.object(c, name, value):
                r = run(hwpx(self.tmp, p(f"<hp:tbl>{rows}</hp:tbl>")))
            self.assertNotIn(lost, r["body"])
            self.assertTrue(r["truncated"])
            self.assertTrue(any("칸 4개" in n for n in r["notes"]), r["notes"])

    def test_table_area_limit(self):
        self.patch(c, "MAX_TABLE_AREA", 1000)
        big = "".join("<hp:tr>" + cell(i, 0, "가", rs=20, cs=30) + "</hp:tr>" for i in range(3))
        self.assertEqual(run(hwpx(self.tmp, p(f"<hp:tbl>{big}</hp:tbl>")))["status"], "rejected_zip_limits")

    def test_pdf_over_300_pages_is_not_cut(self):
        try:
            import pypdf
        except ImportError:
            self.skipTest("pypdf 없음")
        f = self.tmp / "a.pdf"
        w = pypdf.PdfWriter()
        for _ in range(320):
            w.add_blank_page(width=72, height=72)
        with open(f, "wb") as fp:
            w.write(fp)
        r = run(f)
        self.assertFalse(r["truncated"], r["notes"])

    def test_docx_superscript(self):
        W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        f = self.tmp / "a.docx"
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", f'<w:document {W}><w:body><w:p><w:r><w:t>10</w:t></w:r><w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
                       '<w:t>14</w:t></w:r></w:p></w:body></w:document>')
        self.assertTrue(run(f)["body"] == "10<sup>14</sup>", r_repr(locals()))

    # --- 글상자·그림 ----------------------------------------------------------
    def test_text_box_paragraphs_do_not_stick(self):
        box = f'<hp:run><hp:rect><hp:drawText><hp:subList>{p(t("제1장 총칙"))}{p(t("제1절 목적"))}</hp:subList></hp:drawText></hp:rect></hp:run>'
        b = run(hwpx(self.tmp, p(t("앞 글") + box + t("뒤 글"))))["body"]
        self.assertEqual([x.strip() for x in b.split("\n")], ["앞 글", "제1장 총칙", "제1절 목적", "뒤 글"])

    def test_picture_caption_does_not_stick_and_picture_is_reported(self):
        pic = "".join(f'<hp:run><hp:pic><hp:caption><hp:subList>{p(t(x))}</hp:subList></hp:caption></hp:pic></hp:run>' for x in ("(가) 상류", "(나) 하류"))
        r = run(hwpx(self.tmp, p(pic + t("앞서 기술한 바와 같이"))))
        self.assertEqual([x.strip() for x in r["body"].split("\n")], ["(가) 상류", "(나) 하류", "앞서 기술한 바와 같이"])
        self.assertTrue(any("그림 2개" in n for n in r["notes"]), r["notes"])

    def test_picture_only_document_is_not_silent(self):
        r = run(hwpx(self.tmp, p("<hp:run><hp:pic/></hp:run>")))
        self.assertEqual(r["body"], "")
        self.assertTrue(any("그림 1개" in n for n in r["notes"]), r["notes"])

    def test_docx_picture_is_reported(self):
        f = self.tmp / "a.docx"
        ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
              'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')
        new, old = "<w:drawing><a:graphic><a:blip/></a:graphic></w:drawing>", "<w:pict><v:shape><v:imagedata/></v:shape></w:pict>"
        both = f"<mc:AlternateContent><mc:Choice>{new}</mc:Choice><mc:Fallback>{old}</mc:Fallback></mc:AlternateContent>"
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("word/document.xml", f"<w:document {ns}><w:body><w:p><w:r><w:t>본문</w:t></w:r><w:r>{both}</w:r><w:r>{old}</w:r></w:p></w:body></w:document>")
        r = run(f)
        self.assertEqual(r["body"], "본문")
        self.assertTrue(any("그림 2개" in n for n in r["notes"]), r["notes"])

    # --- 구 .hwp 선택 변환 ----------------------------------------------------
    def test_hwp_default_is_stub(self):
        os.environ.pop(c.HWP_TOOL_ENV, None)
        f = self.tmp / "a.hwp"
        f.write_bytes(b"x")
        self.assertTrue(run(f)["status"] == "unsupported_legacy_hwp", r_repr(locals()))

    def test_hwp_tool_needs_absolute_existing_path(self):
        for v in ["rhwp", "C:/없는/rhwp.exe"]:
            os.environ[c.HWP_TOOL_ENV] = v
            f = self.tmp / "a.hwp"
            f.write_bytes(b"x")
            r = run(f)
            self.assertTrue(r["status"] == "hwp_tool_missing", r_repr(locals()))
            self.assertTrue(r["status"] in c.STUB_STATUSES, r_repr(locals()))

    def fake_tool(self, fn):
        os.environ[c.HWP_TOOL_ENV] = sys.executable
        self.patch(subprocess, "run", fn)

    def test_hwp_tool_ok(self):
        src = hwpx(self.tmp, p(t("구 문서")), name="made.hwpx").read_bytes()

        def fake(cmd, **k):
            Path(cmd[3]).write_bytes(src)
            return type("R", (), {"returncode": 0})()
        self.fake_tool(fake)
        f = self.tmp / "a.hwp"
        f.write_bytes(b"x")
        r = run(f)
        self.assertTrue(r["status"] == "ok", r_repr(locals()))
        self.assertTrue(r["body"] == "구 문서" and any("외부 도구" in n for n in r["notes"]), r_repr(locals()))

    def test_hwp_tool_failure_and_timeout(self):
        f = self.tmp / "a.hwp"
        f.write_bytes(b"x")
        self.fake_tool(lambda cmd, **k: type("R", (), {"returncode": 3})())
        self.assertTrue(run(f)["status"] == "hwp_tool_failed", r_repr(locals()))

        def slow(cmd, **k):
            raise subprocess.TimeoutExpired(cmd, 1)
        self.fake_tool(slow)
        self.assertTrue(run(f)["status"] == "hwp_tool_failed", r_repr(locals()))

    # --- 1차 교차검토 차단급 5건 + 권장 보완 회귀 시험 ----------------------
    def test_superscript_does_not_break_unit_search(self):
        from arodam.manuals import ManualIndex
        from arodam.plugins.general import GeneralPlugin

        doc = hwpx(
            self.tmp,
            p(t("정격 유량 15 m") + t("3", "1") + t("/s, 표면적 42 km") + t("2", "1")
              + t(", CO") + t("2", "2") + t(" 농도 10") + t("14", "1")),
            name="units.hwpx",
        )
        res = run(doc)
        self.assertEqual(res["status"], "ok")
        self.assertIn("m<sup>3</sup>/s", res["body"])
        self.assertIn("10<sup>14</sup>", res["body"])

        ws = self.tmp / "ws"
        conv = self.tmp / "conv"
        conv.mkdir()
        (ws / "docs").mkdir(parents=True)
        md = c.render_markdown(res, rel="docs/units.hwpx", src_sha="a" * 64, st=doc.stat())
        (conv / c.converted_name("docs/units.hwpx")).write_text(md, encoding="utf-8")

        mi = ManualIndex(ws, ["docs"], self.tmp / "m.db", plugin=GeneralPlugin(), converted_dir=conv)
        try:
            mi.reindex(full=True)
            for q in ("m3/s", "km2", "CO2", "m3"):
                hits = mi.search(q)
                self.assertEqual(len(hits), 1, f"검색어 {q!r} 미검출: {hits}")
            # 스니펫에는 10<sup>14</sup> 표시가 유지되어 1014로 오독되지 않는다
            hits = mi.search("m3/s")
            self.assertIn("10<sup>14</sup>", hits[0]["snippet"])
            self.assertIn("m<sup>3</sup>/s", hits[0]["snippet"])
        finally:
            mi.close()

    def test_footnote_and_header_keep_nested_table_content(self):
        inner = (f'<hp:tbl><hp:tr>{cell(0, 0, "유형")}{cell(0, 1, "내용")}</hp:tr>'
                 f'<hp:tr>{cell(1, 0, "항목A")}{cell(1, 1, "값B")}</hp:tr></hp:tbl>')
        outer = (f'<hp:tbl><hp:tr>{cell(0, 0, "바깥")}'
                 f'<hp:tc><hp:subList>{p(inner)}</hp:subList><hp:cellAddr colAddr="1" rowAddr="0"/>'
                 f'<hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc></hp:tr></hp:tbl>')
        fn = f'<hp:run><hp:ctrl><hp:footNote><hp:subList>{p(outer)}</hp:subList></hp:footNote></hp:ctrl></hp:run>'
        hd = f'<hp:run><hp:ctrl><hp:header><hp:subList>{p(outer)}</hp:subList></hp:header></hp:ctrl></hp:run>'
        body = run(hwpx(self.tmp, p(hd + t("본문") + fn)))["body"]
        self.assertIn("바깥", body)
        self.assertIn("항목A", body)
        self.assertIn("값B", body)
        self.assertNotIn("[안쪽 표 1]", body)

    def test_single_cell_box_with_table_flattens_cleanly_in_footnote(self):
        inner = (f'<hp:tbl><hp:tr>{cell(0, 0, "열1")}{cell(0, 1, "열2")}</hp:tr>'
                 f'<hp:tr>{cell(1, 0, "값1")}{cell(1, 1, "값2")}</hp:tr></hp:tbl>')
        box = f'<hp:tbl><hp:tr><hp:tc><hp:subList>{p(t("머리"))}{p(inner)}</hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/></hp:tc></hp:tr></hp:tbl>'
        fn = f'<hp:run><hp:ctrl><hp:footNote><hp:subList>{p(box)}</hp:subList></hp:footNote></hp:ctrl></hp:run>'
        body = run(hwpx(self.tmp, p(t("본문") + fn)))["body"]
        self.assertIn("값1", body)
        self.assertNotIn("|---|", body)

    def test_xml_depth_and_para_elem_limits_and_isolation(self):
        self.patch(c, "MAX_XML_DEPTH", 10)
        deep = f'<hs:sec {HP}>' + "<hp:p>" + "<hp:run>" * 15 + "<hp:t>x</hp:t>" + "</hp:run>" * 15 + "</hp:p></hs:sec>"
        self.assertEqual(run(hwpx(self.tmp, raw=deep))["status"], "rejected_xml")

        self.patch(c, "MAX_XML_DEPTH", 256)
        self.patch(c, "MAX_HWPX_PARA_ELEMS", 20)
        fat = f'<hs:sec {HP}><hp:p>' + "".join(t(f"v{i}") for i in range(15)) + "</hp:p></hs:sec>"
        self.assertEqual(run(hwpx(self.tmp, raw=fat))["status"], "rejected_zip_limits")

        # RecursionError / MemoryError 1건이 convert_file 밖으로 새지 않아야 한다
        good = hwpx(self.tmp, p(t("정상")), name="ok.hwpx")
        with mock.patch.object(c, "convert_hwpx", side_effect=RecursionError("boom")):
            self.assertEqual(run(good)["status"], "rejected_xml")
        with mock.patch.object(c, "convert_hwpx", side_effect=MemoryError("oom")):
            self.assertEqual(run(good)["status"], "rejected_zip_limits")

    def test_hwp_tool_rejects_bat_cmd_on_windows(self):
        if os.name != "nt":
            self.skipTest("Windows 전용 확장자 검사")
        bat = self.tmp / "tool.bat"
        bat.write_text("@echo off\r\n", encoding="ascii")
        os.environ[c.HWP_TOOL_ENV] = str(bat)
        marker = self.tmp / "INJECTED_DIR"
        evil = self.tmp / f"a&md;{marker.name}&.hwp"
        evil.write_bytes(b"x")
        r = run(evil)
        self.assertEqual(r["status"], "hwp_tool_missing")
        self.assertFalse(marker.exists())

    def test_hwp_tool_toggle_and_pending_count_and_publish_alt(self):
        # 단위 검증: HWP 도구 켜기/끄기 캐시 안전성 + pending_count 버전 감지 + publish 버전명 사본 갱신
        ws = self.tmp / "cloud"
        docs = ws / "docs"
        docs.mkdir(parents=True)
        cache = self.tmp / "cache" / "converted"
        cache.mkdir(parents=True)
        hwp_src = docs / "old.hwp"
        hwp_src.write_bytes(b"legacy-data")
        hwpx_src = docs / "ok.hwpx"
        hwpx_bytes = hwpx(self.tmp, p(t("변환 본문")), name="src.hwpx").read_bytes()
        hwpx_src.write_bytes(hwpx_bytes)

        class _Cfg:
            cloud_root = ws
            doc_roots = ["docs"]
            skip_dirs = set()
            converted_dir = cache
            writable_canonical = True
            write_allowed = True
            read_only_reason = ""

        # 1) 도구 꺼진 상태 → 스텁 생성
        os.environ.pop(c.HWP_TOOL_ENV, None)
        rep1 = c.convert_roots(_Cfg())
        self.assertEqual(rep1["stubs"], 1)
        self.assertEqual(rep1["converted"], 1)
        self.assertEqual(c.pending_count(_Cfg()), 0)

        # 2) 도구를 켜면 --force 없이도 pending_count=1 및 자동 재시도
        os.environ[c.HWP_TOOL_ENV] = sys.executable

        def fake_ok(cmd, **k):
            Path(cmd[3]).write_bytes(hwpx_bytes)
            return type("R", (), {"returncode": 0})()

        self.assertEqual(c.pending_count(_Cfg()), 1)
        with mock.patch.object(subprocess, "run", fake_ok):
            rep2 = c.convert_roots(_Cfg())
        self.assertEqual(rep2["converted"], 1)
        self.assertEqual(rep2["unchanged"], 1)

        # 3) 도구를 끄고 다시 돌려도(심지어 --force여도) 기존 정상 변환본을 안내문으로 덮지 않는다
        os.environ.pop(c.HWP_TOOL_ENV, None)
        self.assertEqual(c.pending_count(_Cfg()), 0)
        rep3 = c.convert_roots(_Cfg(), force=True)
        self.assertEqual(rep3["stubs"], 0)
        hwp_md = cache / c.converted_name("docs/old.hwp")
        self.assertIn('status: "ok"', hwp_md.read_text(encoding="utf-8"))

        # 4) converter_version이 다르면 pending_count가 감지한다
        ok_md = cache / c.converted_name("docs/ok.hwpx")
        ok_md.write_text(ok_md.read_text(encoding="utf-8").replace(f'converter_version: "{c.CONVERTER_VERSION}"', 'converter_version: "1"'), encoding="utf-8")
        self.assertEqual(c.pending_count(_Cfg()), 1)

        # 5) publish_write 버전명 사본(alt)도 converter_version 변경 시 갱신된다
        pub_dir = docs / c.PUBLISH_DIR
        pub_dir.mkdir(parents=True)
        target = pub_dir / "note.md"
        target.write_text("# 다른 파일\n", encoding="utf-8")
        sha = "b" * 64
        v1_text = f'---\ngenerator: "{c.GENERATOR}"\nsource_sha256: "{sha}"\nconverter_version: "1"\n---\n\nv1\n'
        act1, alt = c.publish_write(target, v1_text, sha)
        self.assertEqual(act1, "versioned")
        v2_text = f'---\ngenerator: "{c.GENERATOR}"\nsource_sha256: "{sha}"\nconverter_version: "{c.CONVERTER_VERSION}"\n---\n\nv2\n'
        act2, alt2 = c.publish_write(target, v2_text, sha)
        self.assertEqual(act2, "rewritten")
        self.assertEqual(alt, alt2)
        self.assertIn("v2", alt.read_text(encoding="utf-8"))

    def test_wide_colspan_aligned_english_parahead_order_and_fallback_note(self):
        # 1) colSpan > 64 (예: 70)도 ←가 끊기지 않고 유지된다
        row0 = cell(0, 0, "제목", cs=70)
        row1 = "".join(cell(1, i, f"c{i}") for i in range(70))
        r = run(hwpx(self.tmp, p(f"<hp:tbl><hp:tr>{row0}</hp:tr><hp:tr>{row1}</hp:tr></hp:tbl>")))
        first_line = r["body"].split("\n")[0]
        self.assertEqual(first_line.count("←"), 69)

        # 2) 영문 마침표 뒤 두 칸 띄어쓰기 3줄은 코드 상자로 오탐하지 않는다
        eng = [
            "First sentence.  Second sentence.  Third sentence.",
            "Alpha clause.  Beta clause.  Gamma clause.",
            "One more line.  Another line.  Final line.",
        ]
        b = run(hwpx(self.tmp, *[p(t(x)) for x in eng]))["body"]
        self.assertNotIn("```", b)

        # 3) paraHead가 역순으로 들어 있어도 level 순으로 정렬되어 정상 번호를 만든다
        rev_head = (
            f'<hh:head {HP}>'
            '<hh:paraPr id="11"><hh:heading type="OUTLINE" idRef="0" level="0"/></hh:paraPr>'
            '<hh:paraPr id="12"><hh:heading type="OUTLINE" idRef="0" level="1"/></hh:paraPr>'
            '<hh:numbering id="2">'
            '<hh:paraHead start="1" level="2" numFormat="HANGUL_SYLLABLE">^1.^2</hh:paraHead>'
            '<hh:paraHead start="1" level="1" numFormat="DIGIT">제^1장</hh:paraHead>'
            '</hh:numbering></hh:head>'
        )
        sec = '<hp:run><hp:secPr outlineShapeIDRef="2"/></hp:run>'
        b2 = run(hwpx(self.tmp, f'<hp:p paraPrIDRef="11">{sec}{t("총칙")}</hp:p>',
                      f'<hp:p paraPrIDRef="12">{t("목적")}</hp:p>', head=rev_head))["body"]
        self.assertIn("제1장 총칙", b2)
        self.assertIn("1.가 목적", b2)

        # 4) 미지원 번호 모양은 숫자로 대체하고 안내를 남긴다
        unk_head = (
            f'<hh:head {HP}>'
            '<hh:paraPr id="10"><hh:heading type="NUMBER" idRef="7" level="0"/></hh:paraPr>'
            '<hh:numbering id="7"><hh:paraHead start="1" level="1" numFormat="HANJA_DIGIT">^1.</hh:paraHead></hh:numbering></hh:head>'
        )
        r3 = run(hwpx(self.tmp, f'<hp:p paraPrIDRef="10">{t("항목")}</hp:p>', head=unk_head))
        self.assertIn("1. 항목", r3["body"])
        self.assertTrue(any("자동 번호 모양" in n for n in r3["notes"]), r3["notes"])

    def test_oversized_md_removes_stale_index_row_and_stops_loop(self):
        from arodam import manuals as m
        from arodam.manuals import ManualIndex
        from arodam.plugins.general import GeneralPlugin

        ws = self.tmp / "ws_big"
        (ws / "docs").mkdir(parents=True)
        doc = ws / "docs" / "grow.md"
        doc.write_text("# 초안\n\n옛검색키워드\n", encoding="utf-8")
        mi = ManualIndex(ws, ["docs"], self.tmp / "m_big.db", plugin=GeneralPlugin())
        try:
            mi.reindex(full=True)
            self.assertEqual(len(mi.search("옛검색키워드")), 1)
            # 파일이 MAX_FILE_BYTES를 초과하면 옛 행이 삭제되고 ensure_fresh가 매번 재색인하지 않는다
            with mock.patch.object(m, "MAX_FILE_BYTES", 50):
                doc.write_text("# 커진 문서\n\n" + "가" * 100 + "\n", encoding="utf-8")
                res = mi.reindex()
                self.assertEqual(res["removed"], 1)
                self.assertEqual(len(mi.search("옛검색키워드")), 0)
                self.assertIsNone(mi.ensure_fresh(ttl_sec=0.0))
        finally:
            mi.close()

    def test_newer_index_blocks_stale_server_downgrade_and_truncated_badge(self):
        from arodam import server
        from arodam.manuals import ManualIndex, rev_is_newer
        from arodam.plugins.general import GeneralPlugin

        ws = self.tmp / "ws_rev"
        (ws / "docs").mkdir(parents=True)
        (ws / "docs" / "a.md").write_text("# 기준\n\n본문 내용입니다.\n", encoding="utf-8")
        conv = self.tmp / "conv_rev"
        conv.mkdir()
        trunc_md = conv / c.converted_name("docs/big.pdf")
        trunc_md.write_text(
            '---\ntitle: "큰문서"\nsource_rel: "docs/big.pdf"\nstatus: "ok"\ngenerator: "arodam-converter"\n'
            'converter_version: "2"\ntruncated: true\n---\n\n# 큰문서\n\n특수용어검색테스트\n',
            encoding="utf-8",
        )

        class _NewPlugin(GeneralPlugin):
            classify_version = "3"

        class _OldPlugin(GeneralPlugin):
            classify_version = "1"

        db = self.tmp / "m_rev.db"
        mi_new = ManualIndex(ws, ["docs"], db, plugin=_NewPlugin(), converted_dir=conv)
        try:
            mi_new.reindex(full=True)
            self.assertTrue(mi_new.is_converted_truncated(f"@converted/{trunc_md.name}"))
        finally:
            mi_new.close()

        # 구 서버(classify_version=1)는 4|3 색인을 full=True로도 되돌리지 못한다
        mi_old = ManualIndex(ws, ["docs"], db, plugin=_OldPlugin(), converted_dir=conv)
        try:
            self.assertTrue(mi_old.newer_index())
            self.assertFalse(mi_old.outdated())
            self.assertTrue(rev_is_newer({"index_rev": "4|3", "last_indexed_at": "2026-12-25T00:00:00Z"}, "4|1"))
            r_auto = mi_old.reindex(auto=True)
            self.assertTrue(r_auto.get("skipped_newer_index"))
            r_full = mi_old.reindex(full=True)
            self.assertTrue(r_full.get("skipped_newer_index"))
            self.assertEqual(mi_old._meta("index_rev"), f"{mi_old._index_rev().split('|')[0]}|3")
            # CLI 명시적 롤백(allow_downgrade=True)만 허용
            r_cli = mi_old.reindex(full=True, allow_downgrade=True)
            self.assertFalse(r_cli.get("skipped_newer_index"))
        finally:
            mi_old.close()

        # MCP h_manual 결과에 [일부 누락] 표시와 newer_index 재시작 안내 확인
        mi_new2 = ManualIndex(ws, ["docs"], db, plugin=_NewPlugin(), converted_dir=conv)
        try:
            mi_new2.reindex(full=True)
        finally:
            mi_new2.close()

        class _FakeCfg:
            tool_prefix = "arodam_"
            server_name = "arodam"
            lang = "ko"
            has_doc_roots = True
            scope_enum = ["common"]
            valid_scopes = frozenset({"common"})
            kb_root = ws

            def tool_name(self, logical: str) -> str:
                return f"{self.tool_prefix}{logical}"

        class _FakeCtx:
            cfg = _FakeCfg()
            manuals = ManualIndex(ws, ["docs"], db, plugin=_OldPlugin(), converted_dir=conv)
            store = None
            writer = None
            def _maybe_atlas(self, _r):
                pass
            def schedule_atlas(self):
                pass

        try:
            tools = server.build_registry(_FakeCtx(), server.SessionState())
            out = tools["arodam_manual"]["handler"]({"query": "특수용어검색테스트"})
            self.assertIn("[일부 누락]", out)
            self.assertIn("AI 앱을 재시작", out)
            self.assertNotIn("reindex target=manuals", out)
            # MCP reindex(full=True)도 더 새 버전 색인을 되돌리지 못한다
            re_out = tools["arodam_reindex"]["handler"]({"target": "manuals", "full": True})
            self.assertIn('"skipped_newer_index": true', re_out)
        finally:
            _FakeCtx.manuals.close()

    # --- 최종 Opus 5.6 max 검토 차단급 2건 + 권장 보완 회귀 시험 ------------
    def test_publish_hwp_toggle_off_on_off_and_alt_preservation(self):
        ws = self.tmp / "cloud_pub"
        docs = ws / "docs"
        docs.mkdir(parents=True)
        cache = self.tmp / "cache_pub" / "converted"
        cache.mkdir(parents=True)
        hwp_src = docs / "plan.hwp"
        hwp_src.write_bytes(b"legacy-pub")
        hwpx_bytes = hwpx(self.tmp, p(t("공유본문")), name="pub_src.hwpx").read_bytes()

        class _Cfg:
            cloud_root = ws
            doc_roots = ["docs"]
            skip_dirs = set()
            converted_dir = cache
            writable_canonical = True
            write_allowed = True
            read_only_reason = ""

        # 1) 도구 꺼짐: 스텁 생성
        os.environ.pop(c.HWP_TOOL_ENV, None)
        r1 = c.convert_roots(_Cfg(), publish=True)
        self.assertEqual(r1["stubs"], 1)
        self.assertEqual(r1["cloud_writes"], 1)
        pub_file = docs / c.PUBLISH_DIR / c.converted_name("docs/plan.hwp")
        self.assertIn('status: "unsupported_legacy_hwp"', pub_file.read_text(encoding="utf-8"))

        # 2) 도구 켬: 1회 호출로 ok로 갱신, 2회차에는 도구 미호출·cloud_writes=0
        os.environ[c.HWP_TOOL_ENV] = sys.executable
        calls = []

        def fake_ok(cmd, **k):
            calls.append(cmd)
            Path(cmd[3]).write_bytes(hwpx_bytes)
            return type("R", (), {"returncode": 0})()

        with mock.patch.object(subprocess, "run", fake_ok):
            r2 = c.convert_roots(_Cfg(), publish=True)
            r2_again = c.convert_roots(_Cfg(), publish=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(r2["cloud_writes"], 1)
        self.assertEqual(r2["converted"], 1)
        self.assertEqual(r2_again["unchanged"], 1)
        self.assertEqual(r2_again["cloud_writes"], 0)
        self.assertIn('status: "ok"', pub_file.read_text(encoding="utf-8"))
        self.assertIn("공유본문", pub_file.read_text(encoding="utf-8"))

        # 3) 도구 끔 또는 잘못된 경로 + force=True여도 ok 변환본 유지
        os.environ[c.HWP_TOOL_ENV] = "C:/없는/도구.exe"
        r3 = c.convert_roots(_Cfg(), publish=True, force=True)
        self.assertEqual(r3["stubs"], 0)
        self.assertEqual(r3["cloud_writes"], 0)
        self.assertIn('status: "ok"', pub_file.read_text(encoding="utf-8"))

    def test_index_rev_5_refreshes_legacy_tag_index_and_tagged_queries(self):
        from arodam import manuals as m
        from arodam.manuals import ManualIndex
        from arodam.plugins.general import GeneralPlugin

        self.assertEqual(m.INDEX_REV, "5")
        ws = self.tmp / "ws_rev5"
        (ws / "docs").mkdir(parents=True)
        md = ws / "docs" / "chem.md"
        md.write_text("# 수질\n\n유량 15 m<sup>3</sup>/s, 이온 SO<sub>4</sub><sup>2-</sup>, 대문자 9 m<SUP>3</SUP>\n", encoding="utf-8")

        db = self.tmp / "m_rev5.db"
        mi = ManualIndex(ws, ["docs"], db, plugin=GeneralPlugin())
        try:
            # 0.9.6이 만든 구 색인(INDEX_REV="4", FTS에 태그가 그대로 남음) 시뮬레이션
            mi.reindex(full=True)
            conn = mi.open()
            conn.execute("UPDATE meta SET value='4|' WHERE key='index_rev'")
            conn.execute("DELETE FROM chunks_fts")
            for cid, title, crumb, body in conn.execute(
                "SELECT c.chunk_id, d.title, c.breadcrumb, c.body FROM chunks c JOIN docs d ON d.doc_id=c.doc_id"
            ).fetchall():
                conn.execute("INSERT INTO chunks_fts(rowid, chunk_id, title, breadcrumb, body, aliases) VALUES(?,?,?,?,?,?)",
                             (cid, cid, title, crumb, body, ""))
            conn.commit()
            self.assertTrue(mi.outdated())
            self.assertEqual(len(mi.search("m3/s")), 0)

            # 일반 reindex 한 번으로 자동 갱신되어 모든 단위·붙은 태그·대문자 태그·태그 포함 검색어가 잡힌다
            mi.reindex()
            self.assertFalse(mi.outdated())
            for q in ("m3/s", "m<sup>3</sup>/s", "SO42-", "m3"):
                hits = mi.search(q)
                self.assertEqual(len(hits), 1, f"검색어 {q!r} 미검출")
            self.assertIn("SO<sub>4</sub><sup>2-</sup>", mi.search("SO42-")[0]["snippet"])
        finally:
            mi.close()

    def test_box_table_pipe_unescape_and_textart_preserves_inner_text(self):
        bs = "a\\b"
        inner = (f'<hp:tbl><hp:tr>{cell(0, 0, "식")}{cell(0, 1, "값")}</hp:tr>'
                 f'<hp:tr>{cell(1, 0, "P(A|B)")}{cell(1, 1, bs)}</hp:tr></hp:tbl>')
        box = f'<hp:tbl><hp:tr><hp:tc><hp:subList>{p(inner)}</hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/></hp:tc></hp:tr></hp:tbl>'
        fn = f'<hp:run><hp:ctrl><hp:footNote><hp:subList>{p(box)}</hp:subList></hp:footNote></hp:ctrl></hp:run>'
        art = f'<hp:run><hp:textart><hp:caption><hp:subList>{p(t("글맵시제목"))}</hp:subList></hp:caption></hp:textart></hp:run>'
        r = run(hwpx(self.tmp, p(t("본문") + fn + art)))
        self.assertIn("P(A|B)", r["body"])
        self.assertIn("a\\b", r["body"])
        self.assertIn("글맵시제목", r["body"])
        self.assertTrue(any("글맵시·덧말" in n for n in r["notes"]), r["notes"])


if __name__ == "__main__":
    unittest.main()
