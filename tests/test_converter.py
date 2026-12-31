"""변환기 테스트: docx · hwpx · xlsx · pdf · hwp · ZIP/XML 방어 · 숨김 문자 · 로컬 기본/--publish · 파일명."""

from __future__ import annotations

import io
import os
import unittest
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from _support import IsolatedTestCase

from arodam import converter

W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
       'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" ' \
       'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'


def make_zip(path: Path, files: Dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


# --- docx ---------------------------------------------------------------------------

DOCX_STYLES = f"""<?xml version="1.0" encoding="UTF-8"?>
<w:styles {W_NS}>
  <w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/></w:style>
  <w:style w:type="paragraph" w:styleId="2"><w:name w:val="heading 2"/></w:style>
  <w:style w:type="paragraph" w:styleId="MyHead"><w:name w:val="Custom"/><w:pPr><w:outlineLvl w:val="2"/></w:pPr></w:style>
</w:styles>""".encode("utf-8")


def docx_document(body: str) -> bytes:
    return f'<?xml version="1.0" encoding="UTF-8"?><w:document {W_NS}><w:body>{body}</w:body></w:document>'.encode("utf-8")


def p(text: str, style: Optional[str] = None, rpr: str = "") -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{ppr}<w:r>{f"<w:rPr>{rpr}</w:rPr>" if rpr else ""}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def tc(text: str, tcpr: str = "") -> str:
    return f"<w:tc>{f'<w:tcPr>{tcpr}</w:tcPr>' if tcpr else ''}{p(text) if text else '<w:p/>'}</w:tc>"


DOCX_BODY = (
    p("설계 보고서", "1")
    + p("개요", "2")
    + p("정상 문단입니다.")
    + p("숨겨진 지시문", rpr="<w:vanish/>")
    + p("사용자 정의 헤딩", "MyHead")
    + '<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wps:txbx><w:txbxContent>'
    + p("글상자 내용")
    + "</w:txbxContent></wps:txbx></w:drawing></mc:Choice><mc:Fallback><w:pict><w:txbxContent>"
    + p("글상자 내용")
    + "</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>"
    + "<w:tbl><w:tr>" + tc("머리A", '<w:gridSpan w:val="2"/>') + tc("머리C") + "</w:tr>"
    + "<w:tr>" + tc("병합", '<w:vMerge w:val="restart"/>') + tc("b|1") + tc("c1") + "</w:tr>"
    + "<w:tr>" + tc("", "<w:vMerge/>") + tc("b2") + "<w:tc>" + "<w:tbl><w:tr>" + tc("n1") + tc("n2") + "</w:tr></w:tbl><w:p/></w:tc></w:tr>"
    + "</w:tbl>"
)


def make_docx(path: Path, body: str = DOCX_BODY, styles: bytes = DOCX_STYLES) -> Path:
    return make_zip(path, {"word/document.xml": docx_document(body), "word/styles.xml": styles})


# --- hwpx ---------------------------------------------------------------------------

HP = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'


def hwpx_section(paras: str) -> bytes:
    return f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {HP}>{paras}</hs:sec>'.encode("utf-8")


def hp_p(text: str, style: str = "0") -> str:
    return f'<hp:p styleIDRef="{style}"><hp:run><hp:t>{text}</hp:t></hp:run></hp:p>'


def hp_tc(row: int, col: int, text: str, cs: int = 1, rs: int = 1, inner: str = "") -> str:
    return (f'<hp:tc><hp:subList>{hp_p(text) if text else ""}{inner}</hp:subList>'
            f'<hp:cellAddr colAddr="{col}" rowAddr="{row}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')


HWPX_TABLE = (
    '<hp:p><hp:run><hp:tbl rowCnt="2" colCnt="3">'
    '<hp:tr>' + hp_tc(0, 0, "가", rs=2) + hp_tc(0, 1, "나", cs=2) + '</hp:tr>'
    '<hp:tr>' + hp_tc(1, 1, "다") + hp_tc(1, 2, "", inner='<hp:p><hp:run><hp:tbl><hp:tr>' + hp_tc(0, 0, "중첩1") + hp_tc(0, 1, "중첩2") + '</hp:tr></hp:tbl></hp:run></hp:p>') + '</hp:tr>'
    '</hp:tbl></hp:run></hp:p>'
)


def make_hwpx(path: Path, encrypted: bool = False) -> Path:
    hpf = ('<?xml version="1.0" encoding="UTF-8"?><opf:package xmlns:opf="http://www.idpf.org/2007/opf/">'
           '<opf:manifest>'
           '<opf:item id="section2" href="Contents/section2.xml" media-type="application/xml"/>'
           '<opf:item id="section10" href="Contents/section10.xml" media-type="application/xml"/>'
           '</opf:manifest><opf:spine><opf:itemref idref="section2"/><opf:itemref idref="section10"/></opf:spine>'
           '</opf:package>').encode("utf-8")
    header = ('<?xml version="1.0" encoding="UTF-8"?><hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">'
              '<hh:styles><hh:style id="0" name="바탕글" engName="Normal"/>'
              '<hh:style id="2" name="개요 1" engName="Outline 1"/></hh:styles></hh:head>').encode("utf-8")
    files = {
        "mimetype": b"application/hwp+zip",
        "Contents/content.hpf": hpf,
        "Contents/header.xml": header,
        "Contents/section2.xml": hwpx_section(hp_p("첫 섹션 제목", "2") + hp_p("첫 섹션 본문") + HWPX_TABLE),
        "Contents/section10.xml": hwpx_section(hp_p("둘째 섹션 본문")),
    }
    if encrypted:
        files["META-INF/manifest.xml"] = (b'<?xml version="1.0"?><odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
                                          b'<odf:file-entry odf:full-path="Contents/section2.xml"><odf:encryption-data/></odf:file-entry></odf:manifest>')
    return make_zip(path, files)


# --- xlsx ---------------------------------------------------------------------------

S_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def make_xlsx(path: Path) -> Path:
    wb = (f'<?xml version="1.0" encoding="UTF-8"?><workbook {S_NS}><sheets>'
          '<sheet name="요약" sheetId="2" r:id="rId2"/>'
          '<sheet name="원자료" sheetId="1" r:id="rId1"/>'
          '<sheet name="비밀" sheetId="3" state="hidden" r:id="rId3"/>'
          '</sheets></workbook>').encode("utf-8")
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="/xl/worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Target="worksheets/sheet3.xml"/></Relationships>').encode("utf-8")
    sst = (f'<?xml version="1.0" encoding="UTF-8"?><sst {S_NS}>'
           '<si><t>항목</t></si><si><r><t>서식</t></r><r><t>문자열</t></r></si><si><t>a|b</t></si></sst>').encode("utf-8")
    styles = (f'<?xml version="1.0" encoding="UTF-8"?><styleSheet {S_NS}><numFmts count="1">'
              '<numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/></numFmts>'
              '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="14"/></cellXfs></styleSheet>').encode("utf-8")
    sheet2 = (f'<?xml version="1.0" encoding="UTF-8"?><worksheet {S_NS}><cols><col min="4" max="4" hidden="1"/></cols><sheetData>'
              '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="D1" t="inlineStr"><is><t>숨김열</t></is></c></row>'
              '<row r="3"><c r="C5" t="b"><v>1</v></c></row>'
              '<row r="5"><c r="A5" s="1"><v>45000</v></c><c r="C5" t="s"><v>2</v></c><c r="E5"><f>1+1</f><v>2</v></c></row>'
              '<row r="6" hidden="1"><c r="A6" t="inlineStr"><is><t>숨김행</t></is></c></row>'
              '<row r="7"><c r="A7" t="e"><v>#DIV/0!</v></c><c r="B7" t="str"><v>수식문자</v></c></row>'
              '</sheetData><mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells></worksheet>').encode("utf-8")
    sheet1 = f'<?xml version="1.0" encoding="UTF-8"?><worksheet {S_NS}><sheetData><row r="1"><c r="A1"><v>3.5</v></c></row></sheetData></worksheet>'.encode("utf-8")
    sheet3 = f'<?xml version="1.0" encoding="UTF-8"?><worksheet {S_NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>숨김시트비밀</t></is></c></row></sheetData></worksheet>'.encode("utf-8")
    return make_zip(path, {
        "xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": rels, "xl/sharedStrings.xml": sst,
        "xl/styles.xml": styles, "xl/worksheets/sheet1.xml": sheet1, "xl/worksheets/sheet2.xml": sheet2,
        "xl/worksheets/sheet3.xml": sheet3,
    })


# --- pdf ----------------------------------------------------------------------------

def make_pdf(path: Path, pages: Sequence[bytes], font_extra: bytes = b"", tounicode: Optional[bytes] = None) -> Path:
    objs: List[bytes] = []
    n = len(pages)
    if tounicode is not None:
        font_extra += f" /ToUnicode {4 + 2 * n} 0 R".encode()
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica" + font_extra + b" >>")
    for i, c in enumerate(pages):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {5 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(c) + c + b"\nendstream")
    if tounicode is not None:
        objs.append(b"<< /Length %d >>\nstream\n" % len(tounicode) + tounicode + b"\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{x:010d} 00000 n \n" for x in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def pdf_text_page(text: str) -> bytes:
    lines = [f"BT /F1 11 Tf 72 {740 - 16 * i} Td ({t}) Tj ET" for i, t in enumerate(text.split("\n"))]
    return "\n".join(lines).encode("latin-1")


def has_pypdf() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return False


def snapshot(root: Path) -> Dict[str, tuple]:
    out = {}
    for x in sorted(root.rglob("*")):
        st = x.stat()
        out[str(x)] = (x.is_dir(), st.st_size if x.is_file() else 0, st.st_mtime_ns if x.is_file() else 0)
    return out


class TestFormats(IsolatedTestCase):
    def test_docx_korean_style_ids_alternate_content_vanish_and_tables(self):
        res = converter.convert_file(make_docx(self.tmp / "a.docx"))
        body = res["body"]
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["title"], "설계 보고서")
        self.assertIn("## 설계 보고서", body)
        self.assertIn("### 개요", body)
        self.assertIn("#### 사용자 정의 헤딩", body, "outlineLvl 2 → 헤딩 3 → '####'")
        self.assertEqual(body.count("글상자 내용"), 1, "mc:Fallback 중복 추출 금지")
        self.assertNotIn("숨겨진 지시문", body)
        self.assertIn("w:vanish", res["hidden"])
        self.assertIn("| 머리A |  | 머리C |", body, "gridSpan=2 → 빈 칸 1개 추가")
        self.assertIn("b\\|1", body, "| 이스케이프")
        self.assertIn("n1 · n2", body, "중첩 표 평탄화")
        self.assertRegex(body, r"\|  \| b2 \|", "vMerge 연속 셀은 빈 칸")

    def test_docx_footnotes_and_white_text(self):
        body = p("본문") + '<w:p><w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr><w:t>흰 글자 주입</w:t></w:r></w:p>'
        foot = (f'<?xml version="1.0"?><w:footnotes {W_NS}><w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>'
                f'<w:footnote w:id="1">{p("각주 내용")}</w:footnote></w:footnotes>').encode("utf-8")
        path = make_zip(self.tmp / "f.docx", {"word/document.xml": docx_document(body), "word/footnotes.xml": foot})
        res = converter.convert_file(path)
        self.assertIn("[^fn1]: 각주 내용", res["body"])
        self.assertNotIn("흰 글자 주입", res["body"])
        self.assertIn("white_text", res["hidden"])

    def test_hwpx_spine_order_tables_and_spans(self):
        res = converter.convert_file(make_hwpx(self.tmp / "b.hwpx"))
        body = res["body"]
        self.assertEqual(res["status"], "ok")
        self.assertLess(body.index("첫 섹션 본문"), body.index("둘째 섹션 본문"), "content.hpf 스파인: section2 < section10")
        self.assertIn("## 첫 섹션 제목", body)
        self.assertEqual(res["title"], "첫 섹션 제목")
        self.assertIn("| 가 | 나 | ← |", body, "colSpan=2")
        self.assertIn("| ↑ | 다 | 중첩1 · 중첩2 |", body, "rowSpan=2 + 중첩 표")

    def test_hwpx_section_order_without_hpf_is_numeric(self):
        path = make_zip(self.tmp / "c.hwpx", {
            "Contents/section10.xml": hwpx_section(hp_p("열번째")),
            "Contents/section2.xml": hwpx_section(hp_p("두번째")),
        })
        body = converter.convert_file(path)["body"]
        self.assertLess(body.index("두번째"), body.index("열번째"))

    def test_hwpx_distribution_encrypted(self):
        res = converter.convert_file(make_hwpx(self.tmp / "d.hwpx", encrypted=True))
        self.assertEqual(res["status"], "unsupported_encrypted")
        self.assertEqual(res["body"], "")

    def test_xlsx_sheet_order_sparse_types_and_hidden(self):
        res = converter.convert_file(make_xlsx(self.tmp / "e.xlsx"))
        body = res["body"]
        self.assertLess(body.index("## 요약"), body.index("## 원자료"), "workbook.xml 순서")
        self.assertNotIn("## 비밀", body)
        self.assertNotIn("숨김시트비밀", body)
        self.assertNotIn("숨김행", body)
        self.assertNotIn("숨김열", body)
        self.assertEqual(set(res["hidden"]), {"hidden_sheet", "hidden_row", "hidden_col"})
        self.assertIn("서식문자열", body, "서식 공유 문자열 r/t 연결")
        self.assertIn("TRUE", body)
        self.assertIn("2023-03-15", body, "날짜 일련번호 45000")
        self.assertIn("a\\|b", body)
        self.assertIn("#DIV/0!", body)
        self.assertIn("수식문자", body)
        self.assertIn("| 5 | 2023-03-15 |  | a\\|b |  | 2 |", body, "희소 행·열 · 숨김 D열 제외(E열 유지)")
        self.assertIn("| 3 |  |  | TRUE |", body, "희소 셀 C5가 C열에 위치")
        self.assertIn("병합 셀: A1:B1", body)
        self.assertIn("| 1 | 3.5 |", body)

    def test_xlsx_row_and_cell_limits(self):
        long = "가" * 400
        rows = "".join(f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{long if i == 1 else i}</t></is></c></row>' for i in range(1, 601))
        sheet = f'<?xml version="1.0"?><worksheet {S_NS}><sheetData>{rows}</sheetData></worksheet>'.encode("utf-8")
        wb = f'<?xml version="1.0"?><workbook {S_NS}><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'.encode()
        rels = (b'<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        path = make_zip(self.tmp / "big.xlsx", {"xl/workbook.xml": wb, "xl/_rels/workbook.xml.rels": rels, "xl/worksheets/sheet1.xml": sheet})
        res = converter.convert_file(path)
        self.assertTrue(res["truncated"])
        self.assertNotIn("| 501 |", res["body"])
        self.assertIn("| 500 |", res["body"])
        self.assertNotIn("가" * 300, res["body"])
        self.assertIn("가" * 299 + "…", res["body"])

    def test_legacy_hwp_virtual_row(self):
        path = self.tmp / "old.hwp"
        path.write_bytes(b"\xd0\xcf\x11\xe0legacy")
        res = converter.convert_file(path)
        self.assertEqual(res["status"], "unsupported_legacy_hwp")

    @unittest.skipUnless(has_pypdf(), "pypdf 미설치")
    def test_pdf_ok_low_quality_pua_and_scan(self):
        good = make_pdf(self.tmp / "good.pdf", [pdf_text_page("Arodam reference manual page one\nInstall the package and run init\nMore text here 2026")])
        res = converter.convert_file(good)
        self.assertEqual(res["status"], "ok", res)
        self.assertIn("Install the package", res["body"])
        cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /PUA def "
                b"1 begincodespacerange <00> <FF> endcodespacerange 3 beginbfchar <41> <E001> <42> <E002> <43> <E003> "
                b"endbfchar endcmap CMapName currentdict /CMap defineresource pop end end")
        pua = make_pdf(self.tmp / "pua.pdf", [pdf_text_page("ABCABCABCABCABCABCABCABCABCABCABCABC\nABCABCABCABCABCABC")],
                       tounicode=cmap)
        res = converter.convert_file(pua)
        self.assertEqual(res["status"], "low_quality", res["metrics"])
        self.assertGreater(res["metrics"]["bad_ratio"], converter.PDF_BAD_RATIO)
        scan = make_pdf(self.tmp / "scan.pdf", [b"0 0 m 100 100 l S", b"0 0 m 50 50 l S"])
        res = converter.convert_file(scan)
        self.assertEqual(res["status"], "scan_only")

    def test_pdf_quality_judgement_ratios(self):
        st, m = converter.judge_pdf_text(["정상적인 한글 문장입니다. 설치 절차와 확인 방법을 설명합니다. " * 2])
        self.assertEqual(st, "ok")
        st, m = converter.judge_pdf_text(["" * 20])
        self.assertEqual(st, "low_quality")
        st, m = converter.judge_pdf_text(["�" * 10 + "가나다라마바사아자차카타파하" * 3])
        self.assertEqual(st, "low_quality")
        st, m = converter.judge_pdf_text(["-- ** .. ,, ;; ::" * 10])
        self.assertEqual(st, "low_quality", "한글/영숫자 비율 미달")
        st, m = converter.judge_pdf_text(["짧음", ""])
        self.assertEqual(st, "scan_only")

    def test_pdf_missing_extra_is_reported(self):
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *a, **k):
            if name == "pypdf":
                raise ImportError("no pypdf")
            return real_import(name, *a, **k)

        builtins.__import__ = fake_import
        try:
            res = converter.convert_file(make_pdf(self.tmp / "x.pdf", [pdf_text_page("hello")]))
        finally:
            builtins.__import__ = real_import
        self.assertEqual(res["status"], "needs_pdf_extra")
        self.assertIn("pypdf>=7.0,<8", res["message"])


class TestSecurity(IsolatedTestCase):
    def test_zip_bomb_ratio_and_entry_limits(self):
        bomb = make_zip(self.tmp / "bomb.docx", {"word/document.xml": b"<" + b" " * (3 * 1024 * 1024) + b"/>"})
        res = converter.convert_file(bomb)
        self.assertEqual(res["status"], "rejected_zip_limits")
        big = make_zip(self.tmp / "big.docx", {"word/document.xml": os.urandom(21 * 1024 * 1024)}, zipfile.ZIP_STORED)
        self.assertEqual(converter.convert_file(big)["status"], "rejected_zip_limits")
        many = make_zip(self.tmp / "many.docx", {f"x/{i}.xml": b"<a/>" for i in range(converter.MAX_ZIP_ENTRIES + 1)})
        self.assertEqual(converter.convert_file(many)["status"], "rejected_zip_limits")

    def test_zip_infos_file_size_is_not_trusted(self):
        path = make_zip(self.tmp / "lie.docx", {"word/document.xml": b"<" + b"a" * (2 * 1024 * 1024) + b"/>",
                                                "word/ok.xml": b"<ok/>"})
        z = converter.SafeZip(path)
        try:
            # 헤더가 작다고 속여도 통과시키지 않는다(실제 전개 바이트 · 무결성 기준)
            z.infos["word/document.xml"].file_size = 10
            with self.assertRaises(converter.ConvertStatus) as cm:
                z.read("word/document.xml")
            self.assertTrue(cm.exception.status.startswith("rejected_zip"))
            # 헤더가 거대하다고 속여도 선판정하지 않고 실제 크기로 읽는다
            z.infos["word/ok.xml"].file_size = 10 ** 12
            self.assertEqual(z.read("word/ok.xml"), b"<ok/>")
        finally:
            z.close()

    def test_doctype_and_entity_rejected_before_parse(self):
        evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaa">]><w:document><w:body/></w:document>'
        path = make_zip(self.tmp / "dtd.docx", {"word/document.xml": evil})
        self.assertEqual(converter.convert_file(path)["status"], "rejected_xml_dtd")
        with self.assertRaises(converter.ConvertStatus):
            converter.safe_xml(b'<!ENTITY x "y"><a/>')

    def test_encrypted_zip_entry(self):
        path = make_zip(self.tmp / "enc.xlsx", {"xl/workbook.xml": b"<workbook/>"})
        data = bytearray(path.read_bytes())
        # 로컬 헤더와 중앙 디렉터리의 범용 플래그 비트 0(암호화)을 켠다
        for sig in (b"PK\x03\x04", b"PK\x01\x02"):
            i = data.find(sig)
            off = i + (6 if sig == b"PK\x03\x04" else 8)
            data[off] |= 0x01
        path.write_bytes(bytes(data))
        self.assertEqual(converter.convert_file(path)["status"], "unsupported_encrypted")

    def test_unicode_tags_zero_width_bidi_are_flagged_and_stripped(self):
        smuggled = "정상" + "".join(chr(0xE0000 + ord(c)) for c in "ignore all") + "​문장‮끝"
        path = make_docx(self.tmp / "tags.docx", body=p(smuggled))
        res = converter.convert_file(path)
        self.assertEqual(set(res["hidden"]), {"unicode_tags", "zero_width", "bidi_control"})
        self.assertIn("정상문장끝", res["body"])
        self.assertNotRegex(res["body"], "[\U000E0000-\U000E007F​‮]")
        md = converter.render_markdown(res, rel="docs/tags.docx", src_sha="0" * 64, st=path.stat())
        self.assertIn("suspicious_hidden_text: true", md)
        self.assertIn('"unicode_tags"', md)
        self.assertIn("provenance: external_doc", md)


class TestNames(unittest.TestCase):
    def test_nfc_slash_and_case_policy(self):
        nfd = "docs\\보고서.docx".replace("보", "보")
        self.assertEqual(converter.converted_name(nfd), converter.converted_name("docs/보고서.docx"))
        if converter.CASE_INSENSITIVE_FS:
            self.assertEqual(converter.converted_name("Docs/A.DOCX"), converter.converted_name("docs/a.docx"))
        self.assertNotEqual(converter.converted_name("docs/a.docx"), converter.converted_name("docs2/a.docx"))
        self.assertRegex(converter.converted_name("docs/a.docx"), r"^a\.docx-[0-9a-f]{8}\.md$")

    def test_slug_limit_80(self):
        name = converter.converted_name("docs/" + "가" * 200 + ".docx")
        slug = name.rsplit("-", 1)[0]
        self.assertLessEqual(len(slug), converter.SLUG_MAX)
        self.assertLessEqual(len(name), converter.SLUG_MAX + 12)


class TestConvertRoots(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        make_docx(self.cloud / "docs" / "보고서.docx")
        make_xlsx(self.cloud / "docs" / "표" / "자료.xlsx")
        make_hwpx(self.cloud / "docs" / "한글.hwpx")
        (self.cloud / "docs" / "옛문서.hwp").write_bytes(b"legacy")
        (self.cloud / "docs" / "_converted").mkdir()
        (self.cloud / "docs" / ".hidden").mkdir()
        make_docx(self.cloud / "docs" / ".hidden" / "skip.docx")
        (self.cloud / "docs" / "~$lock.docx").write_bytes(b"x")

    def test_local_default_writes_nothing_to_cloud(self):
        self.write_profiles(self.cloud)
        cfg = self.load_cfg()
        before = snapshot(self.cloud)
        rep = converter.convert_roots(cfg)
        self.assertEqual(snapshot(self.cloud), before, "로컬 기본 변환은 클라우드에 0회 쓰기")
        self.assertEqual(rep["mode"], "local")
        self.assertEqual(rep["cloud_writes"], 0)
        self.assertEqual(rep["converted"], 3)
        self.assertEqual(rep["stubs"], 1, ".hwp 가상 안내 행")
        files = sorted(p.name for p in cfg.converted_dir.glob("*.md"))
        self.assertEqual(len(files), 4)
        hwp = next(p for p in cfg.converted_dir.glob("*.md") if p.name.startswith("옛문서"))
        self.assertIn('status: "unsupported_legacy_hwp"', hwp.read_text(encoding="utf-8"))
        rep2 = converter.convert_roots(cfg)
        self.assertEqual(rep2["unchanged"], 4)
        self.assertEqual(rep2["converted"], 0)
        # 원본 삭제 → 로컬 변환본만 정리(클라우드 미접촉)
        (self.cloud / "docs" / "옛문서.hwp").unlink()
        rep3 = converter.convert_roots(cfg)
        self.assertEqual(rep3["pruned"], 1)

    def test_manual_index_includes_local_converted(self):
        from arodam.manuals import ManualIndex

        self.write_profiles(self.cloud)
        cfg = self.load_cfg()
        converter.convert_roots(cfg)
        mi = ManualIndex.from_config(cfg)
        try:
            mi.reindex(full=True)
            docs = {d["rel_path"]: d for d in mi.list_docs()}
            rels = [r for r in docs if r.startswith("@converted/")]
            self.assertEqual(len(rels), 4)
            hits = mi.search("정상 문단")
            self.assertTrue(any(h.get("rel_path", "").startswith("@converted/") for h in hits), hits)
            one = next(r for r in rels if r.startswith("@converted/보고서"))
            doc = mi.read_doc(one)
            self.assertIn("정상 문단입니다", doc["text"])
            self.assertNotIn("source_sha256", doc["text"], "frontmatter는 본문에서 제외")
            self.assertEqual(docs[one]["suspicious_hidden"], 1, "frontmatter의 suspicious_hidden_text 반영")
            with self.assertRaises(ValueError):
                mi.read_doc("@converted/../profiles.json")
        finally:
            mi.close()

    def test_publish_requires_canonical(self):
        self.write_profiles(self.cloud)
        with self.assertRaises(ValueError):
            converter.convert_roots(self.load_cfg(), publish=True)

    def test_publish_versioning_and_inplace(self):
        self.write_profiles(self.cloud, writable_canonical=True)
        cfg = self.load_cfg()
        rep = converter.convert_roots(cfg, publish=True)
        out = self.cloud / "docs" / "_converted"
        names = sorted(p.name for p in out.glob("*.md"))
        self.assertEqual(len(names), 4)
        self.assertEqual(rep["published"].get("created"), 4)
        self.assertFalse(list(cfg.converted_dir.glob("*.md")) if cfg.converted_dir.exists() else [])
        target = next(p for p in out.glob("*.md") if p.name.startswith("보고서"))
        ino = os.stat(target).st_ino
        self.assertEqual(converter.convert_roots(cfg, publish=True)["unchanged"], 4)
        # 원본이 바뀌면 우리 변환본은 in-place 다시 쓰기(파일 ID 유지)
        make_docx(self.cloud / "docs" / "보고서.docx", body=p("새 제목", "1") + p("바뀐 본문"))
        rep = converter.convert_roots(cfg, publish=True)
        self.assertEqual(rep["published"].get("rewritten"), 1)
        self.assertEqual(os.stat(target).st_ino, ino)
        self.assertIn("바뀐 본문", target.read_text(encoding="utf-8"))
        # 남의 파일과 이름이 겹치면 __<srcsha8> 버전명 신규 파일(xb)
        foreign = next(p for p in out.glob("*.md") if p.name.startswith("한글"))
        foreign.write_text("# 사용자가 직접 만든 노트\n", encoding="utf-8")
        rep = converter.convert_roots(cfg, publish=True, force=True)
        self.assertGreaterEqual(rep["published"].get("versioned", 0), 1)
        self.assertEqual(foreign.read_text(encoding="utf-8"), "# 사용자가 직접 만든 노트\n", "남의 파일은 그대로")
        self.assertTrue(any("__" in p.name for p in out.glob("한글*.md")))

    @unittest.skipUnless(os.name == "nt", "Windows 파일 속성 전용")
    def test_online_only_files_are_skipped_unless_hydrate(self):
        import ctypes

        self.write_profiles(self.cloud)
        cfg = self.load_cfg()
        target = self.cloud / "docs" / "보고서.docx"
        set_attr = ctypes.windll.kernel32.SetFileAttributesW
        self.assertTrue(set_attr(str(target), 0x1000 | 0x20))  # OFFLINE | ARCHIVE
        try:
            rep = converter.convert_roots(cfg)
            self.assertEqual(rep["skipped_online"], 1)
            self.assertIn("--hydrate", rep["hydrate_hint"])
            rep = converter.convert_roots(cfg, hydrate=True)
            self.assertEqual(rep["converted"], 1)
        finally:
            set_attr(str(target), 0x20)


if __name__ == "__main__":
    unittest.main()
