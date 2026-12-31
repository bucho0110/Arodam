"""v0.9.9 토큰 효율 시험: 절 단위 안전 읽기 · 질문에 맞는 훅 포인터. 합성 문서만 쓴다(실무 자료 없음)."""

from __future__ import annotations

import json
import random
import unittest
from unittest import mock

from _support import IsolatedTestCase

from arodam import manuals, plugins, router, store
from arodam.manuals import ManualIndex, chunk_markdown, read_window

FILL = "정기 점검 때 값을 재고 기록한다. " * 30  # 약 600자


def window(text: str, line: int):
    return read_window(text, line, section=True)


def line_of(text: str, needle: str) -> int:
    return next(i for i, ln in enumerate(text.split("\n"), 1) if needle in ln)


class TestSectionWindow(unittest.TestCase):
    """줄이는 것보다 빠뜨리지 않는 것이 먼저다."""

    DOC = "\n".join([
        "# 점검 매뉴얼", "", "## 제1장 펌프", "", "### 1.1 진동", "", FILL, "", "#### 세부 기준", "", "허용 진폭 71", "",
        "### 1.2 소음", "", FILL, "", "## 제2장 보일러", "", "### 2.1 압력", "", FILL, ""])

    def test_heading_start_stops_before_next_same_or_higher_heading(self) -> None:
        w = window(self.DOC, line_of(self.DOC, "1.1 진동"))
        self.assertIn("허용 진폭 71", w["text"], "하위 절은 함께 담는다")
        self.assertNotIn("1.2 소음", w["text"])
        self.assertTrue(w["section_end"])
        w = window(self.DOC, line_of(self.DOC, "1.2 소음"))
        self.assertNotIn("제2장", w["text"], "더 높은 수준의 제목에서도 끊는다")

    def test_empty_parent_heading_keeps_children(self) -> None:
        w = window(self.DOC, line_of(self.DOC, "제1장 펌프"))
        self.assertIn("1.1 진동", w["text"])
        self.assertIn("1.2 소음", w["text"])
        self.assertNotIn("제2장", w["text"])

    def test_middle_of_section_uses_enclosing_heading(self) -> None:
        w = window(self.DOC, line_of(self.DOC, "1.1 진동") + 2)
        self.assertIn("허용 진폭 71", w["text"])
        self.assertNotIn("1.2 소음", w["text"])

    def test_heading_only_or_tiny_section_reads_on_until_there_is_body(self) -> None:
        toc = "# 목차\n" + "\n".join(f"## {i}. 이름이 조금 긴 항목 제목 {i}번입니다" for i in range(1, 60)) + "\n본문 시작\n"
        w = window(toc, 5)
        self.assertGreaterEqual(len(w["text"]), manuals.SECTION_MIN_CHARS)
        self.assertIn("본문 시작", w["text"], "제목만 돌려주지 않는다")
        tiny = "# T\n## 가\n짧은 글\n## 나\n둘째 글\n## 다\n" + FILL
        self.assertIn("둘째 글", window(tiny, 2)["text"])

    def test_page_marks_and_continued_titles_are_not_boundaries(self) -> None:
        pdf = "# 지침\n\n" + "\n\n".join(f"## p.{i}\n\n{i}쪽 " + FILL for i in range(1, 5))
        w = window(pdf, line_of(pdf, "## p.2"))
        self.assertIn("## p.4", w["text"])
        self.assertEqual(w["line_end"], w["line_total"])
        doc = "# A\n## 표 3\n" + FILL + "\n## 표 3 (계속)\n이어지는 행\n## 표 3 (continued)\n끝 행\n## 표 4\n" + FILL
        w = window(doc, 2)
        self.assertIn("끝 행", w["text"])
        self.assertNotIn("표 4", w["text"])

    def test_code_fence_comments_do_not_cut_the_section(self) -> None:
        plain = "```sh\n# 주석은 제목이 아니다\n## 이것도\n```"
        nested = "````md\n```\n# 예시 제목\n```\n````"
        for code in (plain, nested):
            w = window(f"# A\n## 설치\n{FILL}\n{code}\n실행한다\n## 다음\n{FILL}", 2)
            self.assertIn("실행한다", w["text"], code)
            self.assertNotIn("## 다음", w["text"], code)
        # 닫지 않았거나 짝이 맞지 않는 울타리: 어디까지 코드인지 애매하면 끊지 않고 더 읽는다
        for code in ("```sh\n# 닫지 않은 울타리", "````sh\n```\n# 주석\n````"):
            self.assertIn("끝 문장", window(f"# A\n## 설치\n{FILL}\n{code}\n## 다음\n끝 문장", 2)["text"], code)

    def test_lead_in_sentence_keeps_the_list_that_follows(self) -> None:
        for lead in ("세부 구분은 다음과 같다.", "대상은 **아래와 같습니다.**", "구분:"):
            doc = f"# A\n## 구분\n{FILL}\n{lead}\n## □ 도시\n도시 설명\n{FILL}\n## 다음\n끝"
            w = window(doc, 2)
            self.assertIn("도시 설명", w["text"], lead)
            self.assertNotIn("## 다음", w["text"], lead)

    def test_unfinished_section_is_short_and_says_so(self) -> None:
        rows = "\n".join(f"{i}번째 줄 " + "가" * 60 for i in range(400))
        w = window("# 긴 절\n" + rows, 1)
        self.assertFalse(w["section_end"])
        self.assertLessEqual(len(w["text"]), manuals.OPEN_SECTION_CHARS)
        self.assertGreater(len(w["text"]), manuals.OPEN_SECTION_CHARS * 0.9)
        # 상한 안에 끝나는 절은 짧은 상한과 상관없이 전부 준다
        five = "# A\n## 가\n" + "\n".join("나" * 99 for _ in range(50)) + "\n## 다\n" + FILL
        w = window(five, 2)
        self.assertTrue(w["section_end"])
        self.assertGreater(len(w["text"]), manuals.OPEN_SECTION_CHARS)

    def test_one_long_body_line_under_a_heading_is_included(self) -> None:
        doc = "# A\n## 표\n\n" + "값 " * 2500 + "\n둘째 줄 " + "다" * 3000
        w = window(doc, 2)
        self.assertIn("값 값", w["text"])
        self.assertEqual(w["line_end"], 4)

    def test_table_keeps_header_and_note(self) -> None:
        rows = [f"| {i} | {i * 7} kPa |" for i in range(200)]
        note = "주) 상온 기준이다. " + "라" * 200
        doc = "\n".join(["# A", "| 번호 | 기준 압력 |", "| --- | --- |", *rows, "", note, "", FILL * 9])
        w = window(doc, line_of(doc, "| 150 |"))
        self.assertEqual(w["table_head"], "| 번호 | 기준 압력 |\n| --- | --- |")
        self.assertTrue(w["text"].startswith("| 150 |"), "본문은 원문 그대로")
        for start in (1, 2, 3, line_of(doc, "주)")):
            self.assertEqual(window(doc, start)["table_head"], "", "표 중간이 아니면 붙이지 않는다")
        # 짧은 상한이 표 끝에 걸려도 바로 아래 단서는 함께 준다
        n = next(i for i in range(200) if sum(len(r) + 1 for r in rows[i:]) <= manuals.OPEN_SECTION_CHARS)
        self.assertIn(note, window(doc, line_of(doc, f"| {n} |"))["text"])

    def test_every_search_unit_fits_and_reading_on_loses_nothing(self) -> None:
        table = "| 항목 | 값 |\n| --- | --- |\n" + "\n".join(f"| 항목 {i} | {i} |" for i in range(260)) + "\n주) 단서 " + "라" * 300
        doc = "\n".join([self.DOC, "## 제3장 표", table, "## p.7", FILL * 20, "### 3.1 (계속)", FILL, "```", "# x", "```", "끝"])
        lines = doc.split("\n")
        for c in chunk_markdown(doc):
            w = window(doc, c["line_start"])
            self.assertGreaterEqual(w["line_end"], c["line_end"], c["breadcrumb"])
        pos, got = 1, []
        while pos <= len(lines):
            w = window(doc, pos)
            got.append(w["text"])
            pos = w["line_end"] + 1
        self.assertEqual("\n".join(got), doc)

    def test_random_documents_keep_the_invariants(self) -> None:
        """울타리·표·빈 제목·긴 줄이 아무렇게나 섞여도 원문을 빠뜨리지 않고, 찾은 단위를 자르지 않는다."""
        rows = ["# 제목", "## 절", "### 소절", "## p.3", "## 표 (계속)", "```", "````sh", "~~~", "# 주석", "| 항목 | 값 |", "| --- | --- |",
                "| a | 1 |", "주) 단서", "", "본문입니다.", "다음과 같다.", "가" * 900, "긴 줄 " * 900, "##", "    # 들여쓴 줄"]
        for seed in range(400):
            rnd = random.Random(seed)
            lines = [rnd.choice(rows) for _ in range(rnd.choice((3, 12, 60)))]
            doc = "\n".join(lines)
            pos, got = 1, []
            while pos <= len(lines):
                w = window(doc, pos)
                got.append(w["text"])
                self.assertGreaterEqual(w["line_end"], pos, seed)
                pos = w["line_end"] + 1
            self.assertEqual("\n".join(got), doc, seed)
            for c in chunk_markdown(doc):
                unit = sum(len(x) + 1 for x in lines[c["line_start"] - 1:c["line_end"]])
                if unit <= manuals.OPEN_SECTION_CHARS:
                    self.assertGreaterEqual(window(doc, c["line_start"])["line_end"], c["line_end"], (seed, c["line_start"]))

    def test_note_reads_keep_the_plain_window(self) -> None:
        w = read_window(self.DOC, line_of(self.DOC, "1.1 진동"))
        self.assertIn("2.1 압력", w["text"])
        self.assertFalse(w["section_end"])
        self.assertEqual(w["table_head"], "")


class _Brain(IsolatedTestCase):
    """장마다 같은 절 이름이 되풀이되는 매뉴얼(이름만으로는 절을 가릴 수 없다)."""

    PARTS = ("급수펌프", "보조보일러", "송풍기", "응축기")
    ITEMS = (("부식 여유 확인", "잔여 두께"), ("진동 측정", "허용 진폭"), ("소음 측정", "허용 소음도"))

    def setUp(self) -> None:
        super().setUp()
        self.cloud = self.make_brain(doc_roots=["docs"])
        self.write_profiles(self.cloud)
        self.cfg = self.load_cfg()
        for name, title in (("boiler", "보일러 설비 점검 매뉴얼"), ("plant", "플랜트 유지관리 매뉴얼")):
            out = [f"# {title}", ""]
            for i, part in enumerate(self.PARTS, 1):
                out += [f"## 제{i}장 {part}", ""]
                for j, (item, val) in enumerate(self.ITEMS, 1):
                    out += [f"### {i}.{j} {item}", "", f"{part}의 {item} 결과 {val}는 {i * 10 + j}이다. " + FILL, ""]
            (self.cloud / "docs" / f"{name}.md").write_text("\n".join(out), encoding="utf-8")
        mi = ManualIndex.from_config(self.cfg)
        mi.reindex()
        mi.close()
        from arodam import hooks

        hooks.sync_rules_cache(self.cfg.kb_root, self.cfg.rules_cache_path)

    def ask(self, prompt: str, session: str = "", lang: str = "ko") -> str:
        r = router.build_hook_response(
            {"prompt": prompt, "session_id": session}, "claude", rules_cache=self.cfg.rules_cache_path,
            manual_db=self.cfg.manual_db_path, state_dir=self.cfg.state_dir, lang=lang)
        return r.get("hookSpecificOutput", {}).get("additionalContext", "")

    def where(self, doc: str, part: str, item: str) -> str:
        lines = (self.cloud / "docs" / f"{doc}.md").read_text(encoding="utf-8").split("\n")
        a = next(i for i, x in enumerate(lines) if part in x and x.startswith("## "))
        return f'doc_path="docs/{doc}.md" line={next(i for i in range(a, len(lines)) if item in lines[i]) + 1}'


class TestQuestionPointers(_Brain):
    def add_doc(self, name: str, text: str) -> None:
        (self.cloud / "docs" / name).write_text(text, encoding="utf-8")
        mi = ManualIndex.from_config(self.cfg)
        mi.reindex()
        mi.close()

    def first(self, prompt: str, lang: str = "ko") -> str:
        return next((x for x in self.ask(prompt, lang=lang).split("\n") if "doc_path=" in x), "")

    def test_points_at_the_section_the_question_asks_about(self) -> None:
        for part in self.PARTS:
            for item, val in self.ITEMS:
                for q in (f"보일러 설비 점검 매뉴얼에서 {part} {item}의 {val} 기준을 확인해서 값만 알려줘.",
                          f"어제 하던 점검표 작업을 이어서 하자. 보일러 설비 점검 매뉴얼에서 {part} 쪽 {item} 항목을 찾아 {val}가 맞는지 보고 고쳐줘."):
                    self.assertIn(self.where("boiler", part, item), self.first(q), q)

    def test_other_section_of_same_document_is_announced_again_briefly(self) -> None:
        fan = "보일러 설비 점검 매뉴얼에서 송풍기 진동 측정 허용 진폭 확인해줘"
        first = self.ask(fan, "s")
        self.assertIn("arodam_manual, arodam_read", first)
        self.assertEqual(self.ask(fan, "s"), "", "같은 절은 되풀이하지 않는다")
        second = self.ask("보일러 설비 점검 매뉴얼에서 응축기 소음 측정 허용 소음도 확인해줘", "s")
        self.assertIn(self.where("boiler", "응축기", "소음 측정"), second)
        self.assertNotIn("arodam_manual, arodam_read", second)
        self.assertLess(len(second), len(first))
        self.assertEqual(self.ask(fan, "s"), "")
        self.assertIn("arodam_manual, arodam_read", self.ask("응축기 소음 측정 매뉴얼 문서 찾아줘", "other"), "새 세션은 전체 안내")

    def test_long_request_keeps_the_topic(self) -> None:
        """앞뒤에 문서와 무관한 말이 길게 붙어도 규칙이 걸린 구절이 묻는 절을 가리킨다."""
        a = ("안녕하세요. 어제 오후에 이야기한 내용을 바탕으로 이번 주 안에 마무리할 일이 몇 가지 있습니다. 메일 답장이 아직 오지 않아서 일정이 "
             "조금 밀렸고, 담당자가 바뀌면서 폴더 이름과 파일 위치도 달라졌습니다. 급한 것부터 하나씩 처리하려고 합니다.")
        b = "말투는 정중하게, 결과는 짧게 정리해 주시고 모르는 부분은 추측하지 말고 물어봐 주세요."
        # 잡담에 나오는 말도 색인에 있어야 실제처럼 경쟁한다
        self.add_doc("minutes.md", "# 주간 회의록\n\n" + "".join(f"## {i}차 회의\n\n{a} {b}\n\n" for i in range(1, 6)))
        q = "보일러 설비 점검 매뉴얼에서 응축기 진동 측정의 허용 진폭을 확인해 주세요."
        for text in (f"{a} {q}", f"{q} {a} {b}", f"{a} {q} {b}", a.replace(". ", ", ") + " " + q):
            self.assertIn(self.where("boiler", "응축기", "진동 측정"), self.first(text), text)
        # 키워드와 주제가 다른 문장에 있어도 가까운 문장에서 주제를 찾는다(문서 이름을 안 말했으니 어느 매뉴얼이든 맞다)
        self.assertIn("4.2 진동 측정", self.first("참고 매뉴얼 문서를 찾아 주세요. 응축기 진동 측정의 허용 진폭이 필요합니다. " + a))

    def test_naming_the_document_does_not_pull_in_its_introduction(self) -> None:
        intro = "이 매뉴얼은 가스터빈 설비 정비에 쓴다. 가스터빈 설비 정비의 순서와 가스터빈 설비 정비 매뉴얼의 쓰임을 적었다."
        self.add_doc("turbine.md", f"# 가스터빈 설비 정비 매뉴얼\n\n{intro}\n\n## 시동 준비\n\n{FILL}\n\n## 필터\n\n윤활유 점도는 46이다. {FILL}\n")
        self.assertIn('doc_path="docs/turbine.md" line=9', self.first("가스터빈 설비 정비 매뉴얼에서 윤활유 확인해줘"))

    def test_small_words_missing_from_the_documents_do_not_hide_the_answer(self) -> None:
        q = "모레 오전 납품 직전 급히 서울 본사 임원 두분 앞에서 쓸 송풍기 진폭 매뉴얼에서 찾아줘"
        self.assertIn("3.2 진동 측정", self.first(q))

    def test_weak_overlap_gets_no_pointer(self) -> None:
        words = ("가락지", "나팔꽃", "다람쥐", "라디오")
        self.add_doc("words.md", "# 낱말 모음\n\n" + "".join(f"## {i}번\n\n{w} 하나. {FILL}\n\n" for i, w in enumerate(words)))
        self.assertIn("doc_path=", self.ask("문서 확인: 가락지"))
        t = self.ask("문서 확인: " + " ".join(words))
        self.assertIn("[ARODAM-ROUTE]", t)
        self.assertNotIn("doc_path=", t, "네 낱말 가운데 하나만 맞는 절은 가리키지 않는다")

    def test_english_manual_and_sentence_final_keyword(self) -> None:
        out = ["# Boiler plant inspection manual", ""]
        for i, part in enumerate(("Feed pump", "Air blower", "Condenser"), 1):
            out += [f"## Chapter {i} {part}", ""]
            for j, (item, val) in enumerate((("Corrosion allowance", "residual thickness"), ("Vibration check", "permissible amplitude")), 1):
                out += [f"### {i}.{j} {item}", "", f"The {val} of the {part.lower()} is {i * 10 + j}. " + "Record the reading. " * 25, ""]
        self.add_doc("en.md", "\n".join(out))
        line = out.index("### 2.2 Vibration check") + 1
        q = "Please check the permissible amplitude for the air blower in the inspection manual."
        self.assertIn(f'doc_path="docs/en.md" line={line}', self.first(q, "en"))

    def test_new_seed_memories_are_added_to_the_brief_form(self) -> None:
        fan = "보일러 설비 점검 매뉴얼에서 송풍기 진동 측정 허용 진폭 확인해줘"
        found = [["note_a", "note_b"], ["note_b", "note_c"], ["note_b", "note_c"]]
        with mock.patch.object(router, "active_seeds", side_effect=lambda *a: found.pop(0)):
            self.assertIn("note_a, note_b", self.ask(fan, "s"))
            self.assertNotIn("[ARODAM-ROUTE]", self.ask(fan, "s"), "같은 절을 다시 물으면 안내하지 않는다")
            t = self.ask(fan.replace("송풍기", "응축기"), "s")
        self.assertIn("note_c", t, "안내하지 않은 턴의 기억을 알린 것으로 치지 않는다")
        self.assertNotIn("note_b", t, "이미 알린 기억은 되풀이하지 않는다")
        self.assertEqual(len(found), 1, "안내를 생략한 턴에는 기억을 조회하지 않는다")

    def test_fingerprint_includes_line(self) -> None:
        r = {"id": "R", "pointers": [{"rel_path": "docs/a.md", "line_start": 5}]}
        other = {"id": "R", "pointers": [{"rel_path": "docs/a.md", "line_start": 90}]}
        self.assertNotEqual(router.route_fingerprint(r), router.route_fingerprint(other))
        self.assertEqual(router.route_fingerprint(r), router.route_fingerprint(json.loads(json.dumps(r))))

    def test_long_session_keeps_the_latest_marks(self) -> None:
        for i in range(260):
            router.check_and_mark_seen(self.cfg.state_dir, "k", [f"fp{i}", "id:R"], now=1000.0 + i)
        self.assertEqual(router.check_and_mark_seen(self.cfg.state_dir, "k", ["fp259", "id:R", "fp0"], now=2000.0),
                         [True, True, False])

    def test_unrelated_request_gets_no_pointer(self) -> None:
        t = self.ask("이 문서 파일 이름에 날짜가 붙었는지 확인하고 폴더 위치만 바꿔줘")
        self.assertIn("[ARODAM-ROUTE]", t)
        self.assertNotIn("doc_path=", t)

    def test_question_syntax_and_length_are_safe(self) -> None:
        for q in ('매뉴얼 "진동 측정" OR * NEAR( 송풍기 ) AND -- \' ; 찾아줘', "매뉴얼 " + "송풍기진동 " * 90 + "찾아줘", "매뉴얼 %_%_ \\ 찾아줘"):
            self.assertIn("[ARODAM-ROUTE]", self.ask(q))

    def test_two_letter_words_only(self) -> None:
        self.add_doc("valve.md", "# 밸브 안내\n## 개요\n글\n## 밸브 도색\n색은 회색이다\n")
        p = router.manual_pointers(self.cfg.manual_db_path, ["문서"], question="밸브 도색 문서")
        self.assertEqual((p[0]["rel_path"], p[0]["line_start"]), ("docs/valve.md", 4))

    def test_crumb_drops_title_and_keeps_the_section_name(self) -> None:
        self.assertEqual(router.pointer_crumb("매뉴얼 > 제2장 보일러 > 2.5 부식", "매뉴얼"), "제2장 보일러 › 2.5 부식")
        long = " > ".join(["매뉴얼", "아주 긴 편 이름 " * 6, "아주 긴 장 이름 " * 6, "2.5 부식 여유 확인"])
        self.assertTrue(router.pointer_crumb(long, "매뉴얼").endswith("2.5 부식 여유 확인"))
        self.assertLessEqual(len(router.pointer_crumb("가" * 300, "나")), router.POINTER_MAX)
        self.assertNotIn("`", router.pointer_crumb("a > `rm` <b>x</b>", "a"))

    def test_hook_process_stays_light_with_pointers(self) -> None:
        code = (
            "import sys, json, io\nfrom arodam import hooks\n"
            "sys.stdin = io.TextIOWrapper(io.BytesIO(json.dumps({'prompt': '매뉴얼에서 송풍기 진동 측정 허용 진폭 찾아줘', 'session_id': 'z'}).encode()))\n"
            "hooks.main(['route', '--agent', 'claude'])\n"
            "sys.stderr.write(json.dumps([m for m in ('arodam.store','arodam.manuals','arodam.server','arodam.writer') if m in sys.modules]))\n")
        cp = self.run_py(["-c", code])
        self.assertIn("doc_path=", json.loads(cp.stdout)["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(json.loads(cp.stderr), [])
        self.assertIs(store._KO_ASK_WORDS, plugins.base.KO_ASK_WORDS, "요청어 목록은 한 벌만 둔다")


class TestReadOverMcp(_Brain):
    def read(self, args: dict) -> str:
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "arodam_read", "arguments": args}}]
        cp = self.run_py(["-m", "arodam.cli", "serve"], stdin="".join(json.dumps(m) + "\n" for m in msgs).encode())
        rows = [json.loads(x) for x in cp.stdout.decode("utf-8").splitlines() if x.strip()]
        return next(r for r in rows if r["id"] == 2)["result"]["content"][0]["text"]

    def test_reply_tells_section_end_from_unfinished_text(self) -> None:
        self.write_profiles(self.cloud, language="ko")
        table = "| 항목 | 값 |\n| --- | --- |\n" + "\n".join(f"| 항목 {i} | {i} |" for i in range(900))
        (self.cloud / "docs" / "list.md").write_text("# 목록\n" + table, encoding="utf-8")
        doc = (self.cloud / "docs" / "boiler.md").read_text(encoding="utf-8")
        t = self.read({"doc_path": "docs/boiler.md", "line": line_of(doc, "2.1 부식 여유 확인")})
        head = t.split("\n", 1)[0]
        self.assertTrue("이 절은 여기까지" in head or "end of this section" in head, head)
        self.assertRegex(head, r"line=\d+")
        self.assertIn("21이다", t)
        self.assertNotIn("2.2 진동 측정", t)
        t = self.read({"doc_path": "docs/list.md", "line": 300})
        self.assertRegex(t.split("\n", 1)[0], r"(뒤에 내용이 더 있음|more content follows).*line=\d+")
        self.assertIn("| 항목 | 값 |\n| --- | --- |\n| 항목 296 |", t, "표 중간이면 머리행을 함께 준다")
        self.assertEqual(t.count("<<EXTERNAL_DOC"), 1)
        self.assertLess(t.index("<<EXTERNAL_DOC"), t.index("| 항목 | 값 |"), "머리행도 외부 데이터 경계 안에 둔다")


if __name__ == "__main__":
    unittest.main()
