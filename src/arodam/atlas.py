"""Arodam Atlas (아로담 성도) — 3D 별자리 ↔ 2D 방사형 목차 트리 뷰어 생성기 (Tier 5).

- 단일 정적 HTML(외부 리소스 0 · ``default-src 'none'`` + 해시 기반 script/style CSP) · 다크 기본 · [한/EN]
- 3D 별자리 기본 ↔ 2D 평면 전환(``3``) · 커서 기준 확대 0.12×–16× · 화면 맞춤(``F``) · 더블클릭 날아가기
- 제약 방사형 목차 트리 배치 · 의미 기반 이름표(LOD + 충돌 억제) · 스포트라이트 · 로컬 보기(``L``) · 목차 접기
- 노드: 길잡이별(Lodestar · 정중앙 읽기 전용 AI 규칙) · 라우팅 트리거 · 정본 기억 · 템플릿 · _inbox · 인계(handoff 버킷) · 참고 문서(클라우드+로컬 외부)
- 엣지: 길잡이 연결(``constitution``) · 라우팅 트리거(``trigger``) · ``[[위키링크]]`` · ``tocEdges`` · 인계 버킷
- 출처 폴더(``source_root`` / ``folder_path``) 성좌 라벨 · 필터 칩 · 툴팁/패널 최상단 경로 배지
- 레이어·필터·표시 옵션 ``localStorage`` 영구 저장 + ``[기본값 복원]``
- 'AI 명령 복사': 노드 ID · 상대경로 포인터 + "<prefix>read로 열어 확인해 줘"만 복사(본문·제목 제외)
- ``--no-body``: 설명·발췌를 싣지 않는다
- ``--live``: 127.0.0.1 전용 로컬 뷰어(읽기 전용 GET 4종 ``/`` · ``/graph.json`` · ``/healthz`` · ``/favicon.ico`` +
  CSRF/토큰 방어 ``POST /open-launcher``) + 다중 브레인 읽기 전용 전환(비활성 브레인 ``--no-body`` 강제 격리)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import posixpath
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlsplit

from . import __version__
from . import _paths

ASSET_DIR = Path(__file__).resolve().parent / "atlas_assets"
# 공식 로고 1종(ARODAM_Nebula.png 기반 황금 길잡이별)만 쓴다: 파비콘 32px · 헤더 마크 128px(28px 표시 · HiDPI 4배 선명)
BRAND_ICON_PATH = Path(__file__).resolve().parent / "assets" / "arodam_32.png"
BRAND_HEADER_ICON_PATH = Path(__file__).resolve().parent / "assets" / "arodam_128.png"
# 대표(황금 길잡이별) 9프레임 아이콘: /favicon.ico 서빙과 --app 창 작업표시줄 아이콘(WM_SETICON)에 쓴다
BRAND_ICO_PATH = Path(__file__).resolve().parent / "assets" / "arodam.ico"
BRAND_ICON_PLACEHOLDER = "__ARODAM_BRAND_ICON__"
MAX_EXCERPT = 1600
MAX_DESC = 200
MAX_TOC_EDGES = 60
MAX_PAIR_PER_KEY = 8
RE_TOC_INDEX_NAME = re.compile(r"^00_index_.*\.md$", re.I)
MAX_CONSTITUTION_BYTES = 65_536
MAX_CONSTITUTION_NODES = 32
DEFAULT_CONSTITUTION_ROOT_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
LOCAL_REF_PREFIX = "@local/"
LOCAL_CORE_PREFIX = "@local-core/"
LIVE_ROUTES = ("/", "/graph.json", "/healthz", "/favicon.ico")
# 앱 창 모드 기본 포트: 같은 출처(127.0.0.1:18427)를 유지해야 localStorage 보기 설정이 다음 실행에도 남는다
DEFAULT_APP_PORT = 18427

I18N: Dict[str, Dict[str, str]] = {
    "ko": {
        "app_title": "아로담 성도 (Arodam Atlas)",
        "app_subtitle": "공유 장기기억 별자리",
        "search_placeholder": "제목·경로·태그·출처 폴더 검색",
        "aria_search": "노드 검색",
        "aria_canvas": "3D·2D 별자리 캔버스",
        "aria_panel": "노드 상세",
        "aria_legend": "범례",
        "brain_select_aria": "브레인 전환(읽기 전용)",
        "lang_toggle": "EN",
        "theme_toggle": "테마",
        "edges_toggle": "연결선",
        "labels_toggle": "이름표",
        "folder_labels_toggle": "폴더 라벨",
        "rotate_on": "회전 ■",
        "rotate_off": "회전 ▶",
        "reset_view": "시점 초기화",
        "reset_defaults": "기본값 복원",
        "reset_defaults_done": "보기 설정을 기본값으로 복원했습니다.",
        "help_open": "도움말",
        "open_launcher": "런처 열기",
        "open_launcher_tip": "아로담 런처(활성 브레인 설정·폴더·AI 연결)를 엽니다",
        "open_launcher_done": "아로담 런처를 열었습니다.",
        "open_launcher_isolated_done": "아로담 런처를 열었습니다 (이 PC의 활성 브레인 기준).",
        "open_launcher_busy": "런처를 이미 여는 중입니다. 잠시 후 다시 시도하세요.",
        "open_launcher_error": "런처를 열지 못했습니다(성도 서버가 중지되었나요?).",
        "search_jump": "검색 결과 {cur}/{total}: {title}",
        "help_title": "사용법",
        "help_drag": "3D: 드래그로 360° 자유 회전 · 2D: 드래그로 화면 이동(지도처럼)",
        "help_pan": "우클릭·Shift+드래그: 화면 이동(팬) · 터치 핀치: 확대",
        "help_wheel": "휠: 커서 위치 기준 확대·축소 (0.12×–16×)",
        "help_click": "클릭: 노드 상세 보기",
        "help_search": "검색창: 제목·경로·태그·출처 폴더 검색(접힌 목차 안도 자동 표시 · Enter로 결과 이동)",
        "help_keys": "단축키: Esc 선택 해제 · r 자동 회전 · +/- 확대 · F 화면 맞춤 · 3 2D/3D · L 로컬 보기",
        "help_legend": "범례를 누르면 해당 스코프·종류를 숨기거나 보입니다(자동 저장)",
        "help_folders": "출처 폴더 칩 클릭: 숨기기/보이기 · 더블클릭: 해당 폴더만 보기",
        "help_constitution": "정중앙 황금별은 AI가 늘 먼저 읽는 읽기 전용 기본 규칙(길잡이별)입니다",
        "help_copy": "'AI 명령 복사'는 노드 ID와 경로만 복사합니다(본문 제외)",
        "help_close": "닫기",
        "legend_folders": "출처 폴더",
        "legend_scopes": "스코프",
        "legend_kinds": "종류",
        "kind_constitution": "길잡이별",
        "kind_trigger": "라우팅 트리거",
        "kind_memory": "정본 기억",
        "kind_template": "템플릿",
        "kind_inbox": "인박스",
        "kind_handoff": "인계 카드",
        "kind_hub": "인계 버킷",
        "kind_manual": "참고 문서",
        "folder_constitution": "길잡이별",
        "folder_routing": "라우팅 규칙",
        "folder_knowledge": "기억 저장소",
        "folder_virtual": "가상 문서",
        "folder_local_badge": "로컬",
        "folder_local_badge_tip": "연결된 로컬 폴더(@local/…) · 읽기 전용",
        "legend_brain_folders": "아로담 브레인",
        "legend_local_folders": "연결된 로컬 폴더",
        "legend_local_show_all": "모두 켜기",
        "legend_local_hide_all": "모두 끄기",
        "legend_local_toggle_tip": "연결된 로컬 폴더 전체를 한 번에 보이기/숨기기(자동 저장)",
        "field_id": "노드 ID",
        "field_path": "상대 경로",
        "field_source_root": "출처 폴더",
        "field_folder_path": "폴더 위치",
        "field_canonical_ref": "참조 규칙",
        "field_kind": "종류",
        "field_scope": "스코프",
        "field_type": "유형",
        "field_status": "상태",
        "field_tags": "태그",
        "field_updated": "갱신일",
        "field_created": "생성 시각(로컬)",
        "field_device": "기기",
        "field_provenance": "출처",
        "field_description": "설명",
        "field_excerpt": "발췌",
        "type_constitution": "길잡이 규칙",
        "type_trigger": "라우팅 트리거",
        "type_feedback": "피드백",
        "type_case": "사례",
        "type_procedure": "절차",
        "type_reference": "참고",
        "type_template": "템플릿",
        "type_handoff": "인계",
        "type_rule_proposal": "규칙 제안",
        "type_doc": "문서",
        "status_active": "활성",
        "status_done": "완료",
        "status_stale": "낡음",
        "provenance_agent": "AI 작성",
        "provenance_user": "사용자 작성",
        "provenance_external_doc": "외부 문서 유래",
        "provenance_import": "가져오기",
        "panel_empty": "노드를 클릭하면 상세 정보가 여기에 나옵니다.",
        "panel_close": "닫기",
        "neighbors": "연결",
        "neighbors_list": "연결된 노드",
        "neighbors_none": "연결 없음",
        "count_suffix": "{n}개",
        "copy_ai": "AI 명령 복사",
        "copy_ai_done": "복사했습니다. AI 대화창에 붙여 넣으세요.",
        "copy_ai_failed": "자동 복사에 실패했습니다.",
        "copy_fallback_hint": "아래 내용을 직접 선택해 복사하세요.",
        "copy_ai_template": "노드 ID: {id}\n상대 경로: {path}\n{tool}로 열어 확인해 줘",
        "constitution_readonly_badge": "읽기 전용 길잡이별 · AI 자동 수정 불가 · 원본 참조 전용",
        "brain_isolated_note": "비활성 브레인 — 본문 격리(--no-body) · 읽기 전용 전환",
        "brain_static_hint": "다른 브레인을 보려면 `arodam atlas --live --app` 또는 `--profile`을 사용하세요.",
        "warning_external": "외부 문서를 읽은 세션에서 저장된 노트입니다. 내용을 검토한 뒤 정본에 반영하세요.",
        "warning_hidden_text": "숨김 문자(제로폭·BiDi·Unicode Tags)가 감지되었습니다(참고용 경고 · 모든 기법 탐지 보장 안 함).",
        "no_body_mode": "본문 미포함 모드(--no-body)로 생성되어 설명·발췌가 없습니다.",
        "stats_line": "노드 {nodes} · 연결 {edges} · 길잡이별 {cores} · 트리거 {triggers} · 문서 {docs} · 인계 {handoffs} · 생성 {time}",
        "stats_nodes": "노드",
        "stats_edges": "연결",
        "stats_docs": "문서",
        "stats_handoffs": "인계",
        "stats_generated": "생성 시각",
        "live_on": "라이브",
        "live_off": "정적 스냅숏",
        "live_updated": "라이브 갱신 {time}",
        "live_error": "라이브 갱신 실패(서버 중지?)",
        "edge_constitution": "길잡이 연결",
        "edge_trigger": "트리거 연결",
        "edge_wikilink": "위키링크",
        "edge_toc": "목차 연결",
        "edge_pair": "신·구판 짝",
        "toc_toggle": "목차선",
        "pair_toggle": "신·구 짝선",
        "version_pill": "v{version}",
        "edge_handoff": "인계 버킷",
        "bucket_handoff": "인계 버킷",
        "bucket_handoff_desc": "다른 기기·세션이 남긴 인계 카드 모음",
        "footer_readonly": "읽기 전용 뷰어 · 원본 파일을 바꾸지 않습니다",
        "footer_privacy": "외부 네트워크 요청 없음",
        "footer_time": "시각은 이 PC의 로컬 시간대로 표시됩니다",
        "footer_brand": "Arodam v{version}",
        "filter_all": "전체",
        "no_results": "결과 없음",
        "loading": "불러오는 중…",
        "error_no_data": "표시할 데이터가 없습니다",
        "unknown": "알 수 없음",
        "help_live": "라이브 모드(--live)는 15초마다 읽기 전용으로 새로 고칩니다",
        "theme_dark": "어두운 테마",
        "theme_light": "밝은 테마",
        "selected_none": "선택된 노드 없음",
        "view_to_2d": "2D 평면",
        "view_to_3d": "3D 별자리",
        "view_mode_tip": "3D 별자리 ↔ 2D 평면 전환 (단축키 3)",
        "fit_view": "화면 맞춤",
        "fit_view_tip": "보이는 노드 전체를 화면에 맞춥니다 (단축키 F)",
        "local_view": "로컬 보기",
        "local_view_tip": "선택한 노드와 직접 연결된 노드만 표시합니다 (단축키 L)",
        "local_view_need_sel": "노드를 하나 선택하면 그 노드와 직접 연결된 노드만 보입니다.",
        "collapse_big": "대형 목차 접기",
        "collapse_big_tip": "하위 문서가 25건 이상인 목차를 한 번에 접거나 펼칩니다",
        "collapse_big_none": "접을 만한 대형 목차(하위 25건 이상)가 없습니다.",
        "collapse_n": "하위 {n}건 접기",
        "expand_n": "하위 {n}건 펼치기",
        "toc_children": "목차 하위",
        "toc_children_value": "직속 {n}건 · 전체 {d}건",
        "zoom_level": "확대 {k}×",
        "help_view": "3D 별자리가 기본입니다. [2D 평면] 버튼이나 3 키로 평면 목차 트리와 오갑니다",
        "help_fit": "F 또는 [화면 맞춤]: 보이는 노드 전체를 화면에 맞춤 · 더블클릭: 그 노드로 날아가 확대",
        "help_lod": "확대할수록 이름표가 더 많이 나타나며, 겹치는 이름표는 자동으로 숨깁니다",
        "help_local": "L 또는 [로컬 보기]: 선택한 노드와 직접 연결된 노드만 표시",
        "help_collapse": "Shift+클릭 또는 상세 패널 버튼: 목차 하위 접기/펼치기 · [대형 목차 접기]: 큰 목차 한 번에",
    },
    "en": {
        "app_title": "Arodam Atlas",
        "app_subtitle": "Constellation of shared long-term memory",
        "search_placeholder": "Search title, path, tags, folder",
        "aria_search": "Search nodes",
        "aria_canvas": "3D/2D constellation canvas",
        "aria_panel": "Node details",
        "aria_legend": "Legend",
        "brain_select_aria": "Switch brain (read-only)",
        "lang_toggle": "한",
        "theme_toggle": "Theme",
        "edges_toggle": "Edges",
        "labels_toggle": "Labels",
        "folder_labels_toggle": "Folders",
        "rotate_on": "Rotate ■",
        "rotate_off": "Rotate ▶",
        "reset_view": "Reset view",
        "reset_defaults": "Reset defaults",
        "reset_defaults_done": "View preferences reset to defaults.",
        "help_open": "Help",
        "open_launcher": "Launcher",
        "open_launcher_tip": "Open Arodam Launcher (active brain setup, folders, AI connect)",
        "open_launcher_done": "Opened Arodam Launcher.",
        "open_launcher_isolated_done": "Opened Arodam Launcher (for this PC's active brain).",
        "open_launcher_busy": "Already opening Launcher. Please wait a moment.",
        "open_launcher_error": "Could not open Launcher (is the Atlas server running?).",
        "search_jump": "Match {cur}/{total}: {title}",
        "help_title": "How to use",
        "help_drag": "3D: drag for free 360° rotation · 2D: drag to pan (like a map)",
        "help_pan": "Right-drag / Shift+drag: pan · Touch pinch: zoom",
        "help_wheel": "Wheel: zoom around the cursor (0.12×–16×)",
        "help_click": "Click: show node details",
        "help_search": "Search box: find by title, path, tag or folder (reveals folded TOC matches · Enter jumps)",
        "help_keys": "Keys: Esc clear · r auto-rotate · +/- zoom · F fit · 3 2D/3D · L local view",
        "help_legend": "Click a legend row to toggle that scope or kind (auto-saved)",
        "help_folders": "Click a folder chip to toggle · double-click to isolate that folder",
        "help_constitution": "The central golden star shows read-only AI core rules (Lodestars)",
        "help_copy": "'Copy AI command' copies only the node ID and path (no body)",
        "help_close": "Close",
        "legend_folders": "Source folders",
        "legend_scopes": "Scopes",
        "legend_kinds": "Kinds",
        "kind_constitution": "Lodestar",
        "kind_trigger": "Routing trigger",
        "kind_memory": "Canonical memory",
        "kind_template": "Template",
        "kind_inbox": "Inbox",
        "kind_handoff": "Handoff card",
        "kind_hub": "Handoff bucket",
        "kind_manual": "Reference doc",
        "folder_constitution": "Lodestar",
        "folder_routing": "Routing Rules",
        "folder_knowledge": "Knowledge Base",
        "folder_virtual": "Virtual",
        "folder_local_badge": "RO",
        "folder_local_badge_tip": "Connected local folder (@local/…) · read-only",
        "legend_brain_folders": "Arodam Brain",
        "legend_local_folders": "Local Folders",
        "legend_local_show_all": "Show all",
        "legend_local_hide_all": "Hide all",
        "legend_local_toggle_tip": "Show or hide every connected local folder at once (auto-saved)",
        "field_id": "Node ID",
        "field_path": "Relative path",
        "field_source_root": "Source folder",
        "field_folder_path": "Folder path",
        "field_canonical_ref": "Canonical ref",
        "field_kind": "Kind",
        "field_scope": "Scope",
        "field_type": "Type",
        "field_status": "Status",
        "field_tags": "Tags",
        "field_updated": "Updated",
        "field_created": "Created (local)",
        "field_device": "Device",
        "field_provenance": "Provenance",
        "field_description": "Description",
        "field_excerpt": "Excerpt",
        "type_constitution": "Lodestar rule",
        "type_trigger": "Routing trigger",
        "type_feedback": "Feedback",
        "type_case": "Case",
        "type_procedure": "Procedure",
        "type_reference": "Reference",
        "type_template": "Template",
        "type_handoff": "Handoff",
        "type_rule_proposal": "Rule proposal",
        "type_doc": "Document",
        "status_active": "Active",
        "status_done": "Done",
        "status_stale": "Stale",
        "provenance_agent": "Written by AI",
        "provenance_user": "Written by user",
        "provenance_external_doc": "Derived from external docs",
        "provenance_import": "Imported",
        "panel_empty": "Click a node to see its details here.",
        "panel_close": "Close",
        "neighbors": "Links",
        "neighbors_list": "Connected nodes",
        "neighbors_none": "No links",
        "count_suffix": "{n}",
        "copy_ai": "Copy AI command",
        "copy_ai_done": "Copied. Paste it into your AI chat.",
        "copy_ai_failed": "Automatic copy failed.",
        "copy_fallback_hint": "Select and copy the text below manually.",
        "copy_ai_template": "Node ID: {id}\nRelative path: {path}\nOpen it with {tool} and check it.",
        "constitution_readonly_badge": "Read-only Lodestar · never modified by AI",
        "brain_isolated_note": "Inactive brain — body omitted (--no-body) · read-only",
        "brain_static_hint": "Run `arodam atlas --live --open` or pass `--profile` to view other brains.",
        "warning_external": "Saved in a session that read external documents. Review before promoting to canonical.",
        "warning_hidden_text": "Hidden characters (zero-width, BiDi, Unicode Tags) detected (best-effort warning).",
        "no_body_mode": "Generated with --no-body: descriptions and excerpts are omitted.",
        "stats_line": "Nodes {nodes} · Links {edges} · Lodestars {cores} · Triggers {triggers} · Docs {docs} · Handoffs {handoffs} · Generated {time}",
        "stats_nodes": "Nodes",
        "stats_edges": "Links",
        "stats_docs": "Docs",
        "stats_handoffs": "Handoffs",
        "stats_generated": "Generated",
        "live_on": "Live",
        "live_off": "Static snapshot",
        "live_updated": "Live update {time}",
        "live_error": "Live update failed (server stopped?)",
        "edge_constitution": "Lodestar link",
        "edge_trigger": "Trigger link",
        "edge_wikilink": "Wikilink",
        "edge_toc": "TOC link",
        "edge_pair": "Current/prior pair",
        "toc_toggle": "TOC links",
        "pair_toggle": "Prior pairs",
        "version_pill": "v{version}",
        "edge_handoff": "Handoff bucket",
        "bucket_handoff": "Handoff bucket",
        "bucket_handoff_desc": "Handoff cards left by other devices or sessions",
        "footer_readonly": "Read-only viewer · never modifies source files",
        "footer_privacy": "No external network requests",
        "footer_time": "Times are shown in this PC's local time zone",
        "footer_brand": "Arodam v{version}",
        "filter_all": "All",
        "no_results": "No results",
        "loading": "Loading…",
        "error_no_data": "No data to display",
        "unknown": "Unknown",
        "help_live": "Live mode (--live) refreshes read-only every 15 seconds",
        "theme_dark": "Dark theme",
        "theme_light": "Light theme",
        "selected_none": "No node selected",
        "view_to_2d": "2D plane",
        "view_to_3d": "3D constellation",
        "view_mode_tip": "Switch 3D constellation ↔ 2D plane (key 3)",
        "fit_view": "Fit",
        "fit_view_tip": "Fit all visible nodes into the view (key F)",
        "local_view": "Local 1-hop",
        "local_view_tip": "Show only the selected node and its direct neighbors (key L)",
        "local_view_need_sel": "Select a node to see only it and its direct neighbors.",
        "collapse_big": "Fold large TOCs",
        "collapse_big_tip": "Fold or unfold every TOC with 25 or more descendants at once",
        "collapse_big_none": "No large TOC (25+ descendants) to fold.",
        "collapse_n": "Fold {n} children",
        "expand_n": "Unfold {n} children",
        "toc_children": "TOC children",
        "toc_children_value": "{n} direct · {d} total",
        "zoom_level": "Zoom {k}×",
        "help_view": "3D constellation is the default. Use [2D plane] or key 3 to switch to the flat TOC tree",
        "help_fit": "F or [Fit]: fit all visible nodes · Double-click: fly to that node and zoom in",
        "help_lod": "More labels appear as you zoom in; overlapping labels are hidden automatically",
        "help_local": "L or [Local 1-hop]: show only the selected node and its direct neighbors",
        "help_collapse": "Shift+click or the panel button: fold/unfold a TOC subtree · [Fold large TOCs]: all big ones at once",
    },
}

HTML_BODY = """<canvas id="stage" data-i18n-aria="aria_canvas" role="img"></canvas>
<header>
<img class="brand-ico" src="__ARODAM_BRAND_ICON__" width="28" height="28" alt="">
<h1 data-i18n="app_title">아로담 성도 (Arodam Atlas)</h1>
<span id="ver-pill" class="ver-pill"></span>
<span class="sub" data-i18n="app_subtitle"></span>
<select id="brain-sel" class="hidden" data-i18n-aria="brain_select_aria"></select>
<input id="q" type="search" data-i18n-ph="search_placeholder" data-i18n-aria="aria_search" autocomplete="off">
<button id="btn-view-mode" class="primary" type="button" data-i18n-title="view_mode_tip"></button>
<button id="btn-fit" type="button" data-i18n="fit_view" data-i18n-title="fit_view_tip"></button>
<button id="btn-local" type="button" data-i18n="local_view" data-i18n-title="local_view_tip"></button>
<button id="btn-collapse-big" type="button" data-i18n="collapse_big" data-i18n-title="collapse_big_tip"></button>
<button id="btn-rotate" type="button"></button>
<button id="btn-edges" type="button" data-i18n="edges_toggle"></button>
<button id="btn-toc" type="button" data-i18n="toc_toggle"></button>
<button id="btn-pair" type="button" data-i18n="pair_toggle"></button>
<button id="btn-labels" type="button" data-i18n="labels_toggle"></button>
<button id="btn-folder-labels" type="button" data-i18n="folder_labels_toggle"></button>
<button id="btn-reset" type="button" data-i18n="reset_view"></button>
<button id="btn-reset-prefs" type="button" data-i18n="reset_defaults"></button>
<button id="btn-open-launcher" class="hidden" type="button" data-i18n="open_launcher" data-i18n-title="open_launcher_tip"></button>
<button id="btn-theme" type="button" data-i18n="theme_toggle"></button>
<button id="btn-lang" type="button" data-i18n="lang_toggle"></button>
<button id="btn-help" type="button" data-i18n="help_open"></button>
</header>
<nav id="legend" data-i18n-aria="aria_legend"></nav>
<aside id="panel" data-i18n-aria="aria_panel"></aside>
<div id="tip"></div>
<div id="toast" role="status" aria-live="polite"></div>
<section id="help" class="hidden"><h3 data-i18n="help_title"></h3><ul>
<li data-i18n="help_view"></li><li data-i18n="help_drag"></li><li data-i18n="help_pan"></li><li data-i18n="help_wheel"></li><li data-i18n="help_click"></li>
<li data-i18n="help_fit"></li><li data-i18n="help_lod"></li><li data-i18n="help_local"></li>
<li data-i18n="help_collapse"></li><li data-i18n="help_search"></li><li data-i18n="help_keys"></li><li data-i18n="help_legend"></li>
<li data-i18n="help_folders"></li><li data-i18n="help_constitution"></li>
<li data-i18n="help_copy"></li><li data-i18n="help_live"></li></ul><button id="btn-help-close" type="button" data-i18n="help_close"></button></section>
<footer><span id="stats"></span><span id="zoom-ind"></span><span id="live"></span><span data-i18n="footer_readonly"></span>
<span data-i18n="footer_privacy"></span><span data-i18n="footer_time"></span><span id="brand" class="brand"></span></footer>
"""


def _clip(s: Any, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _resolve_link(target: str, by_stem: Dict[str, List[int]], by_rel: Dict[str, int]) -> Optional[int]:
    """위키링크 최단 경로 규칙: 경로가 있으면 경로 끝 일치, 없으면 파일 이름(확장자 제외) 일치 중 최단 경로."""
    t = unicodedata.normalize("NFC", target.strip()).replace("\\", "/").lower()
    if t.endswith(".md"):
        t = t[:-3]
    if "/" in t:
        cands = [i for rel, i in by_rel.items() if rel[:-3].endswith(t) if rel.endswith(".md")]
        return min(cands, key=lambda i: i) if cands else None
    cands = by_stem.get(t) or []
    return cands[0] if cands else None


def _heading_title(path: Path, text: str) -> str:
    for ln in text.splitlines()[:40]:
        s = ln.strip()
        if s.startswith("# "):
            return _clip(s[2:].strip(), 120)
    return _clip(path.name, 120)


def _local_core_base(cloud: Path, files: Sequence[Path], local_roots: Sequence[Tuple[str, Path]]) -> Optional[Path]:
    """붙인 폴더 밖 길잡이별 파일들의 표시 기준 폴더.

    같은 이름(AGENTS.md 등)의 파일이 여러 개여도 라벨이 겹치지 않도록, 브레인 클라우드 루트의 상위 폴더
    (예: 작업 루트) 아래면 그것을, 아니면 대상 파일들의 공통 상위 폴더를 기준으로 삼는다.
    드라이브 문자·사용자 홈 같은 절대경로는 라벨에 넣지 않는다.
    """
    outside: List[Path] = []
    for p in files:
        try:
            if any(_paths.is_under(p, base) for _alias, base in local_roots):
                continue
        except OSError:
            continue
        outside.append(p)
    if not outside:
        return None
    try:
        parent = cloud.resolve().parent
        if parent != parent.parent and all(_paths.is_under(p, parent) for p in outside):
            return parent
    except OSError:
        pass
    try:
        import os  # noqa: PLC0415

        common = Path(os.path.commonpath([str(p.resolve().parent) for p in outside]))
    except (OSError, ValueError):
        return None
    if len(outside) == 1:
        common = common.parent  # 파일 하나면 '부모폴더/파일이름'까지 보여 준다
    return None if common == common.parent else common


def _local_core_rel(p: Path, base: Optional[Path]) -> str:
    """기준 폴더에 대한 상대 표시경로. 기준이 없거나 벗어나면 '부모폴더/파일이름'."""
    if base is not None:
        try:
            rel = p.resolve().relative_to(base).as_posix()
            if rel and rel != ".":
                return rel
        except (OSError, ValueError):
            pass
    par = p.parent.name
    return f"{par}/{p.name}" if par else p.name


def _iter_constitution_files(cfg: Any) -> List[Tuple[str, Path]]:
    """읽기 전용 AI 길잡이별(규칙) 파일 목록((표시 상대경로, 실제 Path)). 절대 쓰기·이동하지 않는다."""
    out: List[Tuple[str, Path]] = []
    seen: set = set()
    cloud = Path(cfg.cloud_root)

    def add(rel_label: str, p: Path) -> None:
        if len(out) >= MAX_CONSTITUTION_NODES:
            return
        try:
            if p.is_symlink() or not p.is_file():
                return
            st = p.stat()
            if _paths.is_online_only(st):
                return
            key = _paths.norm_path(p)
        except OSError:
            return
        if key in seen:
            return
        seen.add(key)
        out.append((unicodedata.normalize("NFC", rel_label.replace("\\", "/")), p))

    specs = tuple(getattr(cfg, "constitution_files", ()) or ())
    local_specs = tuple(getattr(cfg, "local_constitution_files", ()) or ())
    if specs:
        for pat in specs:
            if any(ch in pat for ch in "*?["):
                for p in sorted(cloud.glob(pat)):
                    if _paths.is_under(p, cloud) and p.is_file():
                        add(p.relative_to(cloud).as_posix(), p)
            else:
                p = _paths.safe_join(cloud, pat)
                if p is not None and p.is_file():
                    add(p.relative_to(cloud).as_posix(), p)
    local_roots: List[Tuple[str, Path]] = []
    for item in getattr(cfg, "local_doc_roots", ()) or ():
        try:
            local_roots.append((str(item["alias"]), Path(item["path"])))
        except (KeyError, TypeError):
            continue
    local_files = [Path(s).expanduser() for s in local_specs]
    local_files = [p for p in local_files if p.is_file()]
    core_base = _local_core_base(cloud, local_files, local_roots)
    for lp in local_files:
        # 붙인 외부 폴더(@local/<alias>) 안의 길잡이별 파일은 같은 상대경로 표기를 써서 문서 노드와 겹치지 않게 한다
        label = ""
        for alias, base in local_roots:
            try:
                if _paths.is_under(lp, base):
                    label = f"{LOCAL_REF_PREFIX}{alias}/{lp.resolve().relative_to(base.resolve()).as_posix()}"
                    break
            except (OSError, ValueError):
                continue
        if not label:
            label = LOCAL_CORE_PREFIX + _local_core_rel(lp, core_base)
        add(label, lp)
    if not specs and not local_specs:
        for nm in DEFAULT_CONSTITUTION_ROOT_FILES:
            p = cloud / nm
            if p.is_file():
                add(nm, p)
    return out


def _norm_ref(ref: Any) -> str:
    """경로 참조 정규화: NFC · 슬래시 통일 · 소문자 · 앞의 ./ 와 끝의 #앵커 제거."""
    s = unicodedata.normalize("NFC", str(ref or "")).strip().replace("\\", "/").lower()
    s = s.split("#", 1)[0].strip()
    while s.startswith("./"):
        s = s[2:]
    return s.strip("/")


def _ref_segments(norm: str) -> List[str]:
    """비교용 경로 조각. '@local/<alias>/…' · '@local-core/…' 접두어는 떼고 별칭은 조각으로 남긴다."""
    if norm.startswith(LOCAL_REF_PREFIX):
        norm = norm[len(LOCAL_REF_PREFIX):]
    elif norm.startswith(LOCAL_CORE_PREFIX):
        norm = norm[len(LOCAL_CORE_PREFIX):]
    return [seg for seg in norm.split("/") if seg and seg != "."]


class _PathMatcher:
    """도메인 중립 경로 매칭: 정확 일치 → 유일한 최장 정규화 접미 일치.

    접미 일치는 (a) 뒤에서부터 2개 이상의 경로 조각이 같거나, (b) 후보의 '@local/<alias>/' 뒤 꼬리 경로가
    통째로 참조 끝과 같을 때만 인정한다. 가장 긴 일치가 둘 이상이면(모호) 연결하지 않는다.
    """

    def __init__(self) -> None:
        self.exact: Dict[str, int] = {}
        self.entries: List[Tuple[List[str], List[str], int]] = []

    def add(self, rel: str, idx: int) -> None:
        norm = _norm_ref(rel)
        if not norm:
            return
        self.exact.setdefault(norm, idx)
        segs = _ref_segments(norm)
        tail = segs[1:] if norm.startswith(LOCAL_REF_PREFIX) and len(segs) > 1 else segs
        self.entries.append((segs, tail, idx))

    def match(self, ref: Any) -> Optional[int]:
        norm = _norm_ref(ref)
        if not norm:
            return None
        if norm in self.exact:
            return self.exact[norm]
        rsegs = _ref_segments(norm)
        if not rsegs:
            return None
        best_score = 0
        best: List[int] = []
        for segs, tail, idx in self.entries:
            k = 0
            while k < len(segs) and k < len(rsegs) and segs[-1 - k] == rsegs[-1 - k]:
                k += 1
            if k == 0:
                continue
            whole_tail = k >= len(tail) and len(tail) >= 1
            if k < 2 and not whole_tail:
                continue
            if k > best_score:
                best_score, best = k, [idx]
            elif k == best_score and idx not in best:
                best.append(idx)
        return best[0] if len(best) == 1 else None


def _match_constitution(ref: str, const_by_path: Dict[str, int], const_by_name: Dict[str, int],
                        matcher: Optional[_PathMatcher] = None) -> Optional[int]:
    """canonical_ref 또는 primary_path 문자열에서 길잡이별 노드를 찾는다(정확 → 유일 접미 → 파일 이름)."""
    low = _norm_ref(ref)
    if not low:
        return None
    if low in const_by_path:
        return const_by_path[low]
    if matcher is None:
        matcher = _PathMatcher()
        for k, idx in const_by_path.items():
            matcher.add(k, idx)
    hit = matcher.match(low)
    if hit is not None:
        return hit
    bn = posixpath.basename(low)
    return const_by_name.get(bn)


def _list_profiles_meta(cfg: Any) -> List[Dict[str, Any]]:
    """로컬 profiles.json에 등록된 브레인 이름 목록만 반환(경로·본문 미노출)."""
    from . import config as _config

    try:
        data = _config.load_profiles(Path(cfg.home))
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, dict):
        return []
    profs = data.get("profiles") or {}
    active = data.get("active_profile")
    cur = getattr(cfg, "profile_name", None)
    return [
        {"name": nm, "is_active_profile": nm == active, "selected": nm == cur}
        for nm in sorted(profs)
    ]


def manual_rows_paths(manual_rows: Sequence[Tuple[int, Mapping[str, Any]]]) -> List[Tuple[str, str]]:
    """(rel_path, version_role) 목록."""
    return [(str(d["rel_path"]), str(d.get("version_role") or "")) for _i, d in manual_rows]


def _toc_rank(name_low: str, toc_names: frozenset) -> int:
    """같은 폴더에 목차 후보가 여럿이면 00_INDEX_* · 00_목차 · index → 플러그인 목차명 → README 순."""
    if RE_TOC_INDEX_NAME.match(name_low) or name_low in ("00_목차.md", "index.md"):
        return 0
    if name_low in toc_names and name_low != "readme.md":
        return 1
    if name_low == "readme.md":
        return 2
    return 9


def compute_toc_links(paths: Sequence[Tuple[str, str]], plugin: Any) -> List[Tuple[str, str]]:
    """목차 계층선 (상위 목차 rel_path, 하위 rel_path) 목록.

    1) ``plugin.toc_parent(rel, existing)``이 manual 경로 안의 다른 문서를 돌려주면 그것을 쓴다.
    2) 아니면 같은 폴더 → 상위 폴더 순으로 목차 문서(``toc_names()`` · ``00_INDEX_*.md`` · ``00_목차.md`` ·
       ``README.md`` 또는 version_role=toc)를 찾는다. 목차 문서 자신은 한 단계 위 폴더부터 찾는다.
    3) 순환이 생기는 연결은 버린다.
    """
    existing = frozenset(p for p, _r in paths)
    by_low = {p.lower(): p for p in existing}
    try:
        toc_names = frozenset(str(n).lower() for n in (plugin.toc_names() or ()))
    except Exception:  # noqa: BLE001 — 플러그인 오류는 기본값으로
        toc_names = frozenset()
    toc_names = toc_names | frozenset({"readme.md", "index.md", "00_목차.md"})
    best_in_dir: Dict[str, Tuple[int, str]] = {}
    for p, role in paths:
        name_low = posixpath.basename(p).lower()
        rank = _toc_rank(name_low, toc_names)
        if rank == 9 and role == "toc":
            rank = 3
        if rank == 9:
            continue
        d = posixpath.dirname(p)
        cur = best_in_dir.get(d)
        if cur is None or (rank, p) < cur:
            best_in_dir[d] = (rank, p)
    parent_of: Dict[str, str] = {}
    hook = getattr(plugin, "toc_parent", None)
    for p in sorted(existing):
        par: Optional[str] = None
        if callable(hook):
            try:
                cand = hook(p, existing)
            except Exception:  # noqa: BLE001 — 플러그인 오류는 폴백으로
                cand = None
            if cand:
                cand_s = by_low.get(str(cand).replace("\\", "/").lower())
                if cand_s and cand_s != p:
                    par = cand_s
        if par is None:
            d = posixpath.dirname(p)
            if best_in_dir.get(d, (0, ""))[1] == p:
                d = posixpath.dirname(d) if d else None
            while d is not None:
                hit = best_in_dir.get(d)
                if hit and hit[1] != p:
                    par = hit[1]
                    break
                if not d:
                    break
                d = posixpath.dirname(d)
        if par is not None:
            parent_of[p] = par
    out: List[Tuple[str, str]] = []
    for child in sorted(parent_of):
        par = parent_of[child]
        seen = {child}
        cur: Optional[str] = par
        cyclic = False
        while cur is not None:
            if cur in seen:
                cyclic = True
                break
            seen.add(cur)
            cur = parent_of.get(cur)
        if cyclic:
            parent_of.pop(child, None)
            continue
        out.append((par, child))
    return out


def compute_pair_links(manual_rows: Sequence[Tuple[int, Mapping[str, Any]]]) -> List[Tuple[int, int]]:
    """같은 비어 있지 않은 pair_key를 가진 current ↔ prior_ref 짝선 (current 노드, prior 노드)."""
    cur_by: Dict[str, List[int]] = {}
    prior_by: Dict[str, List[int]] = {}
    for idx, d in manual_rows:
        key = str(d.get("pair_key") or "").strip()
        if not key:
            continue
        role = str(d.get("version_role") or "")
        if role == "prior_ref":
            prior_by.setdefault(key, []).append(idx)
        elif role == "current":
            cur_by.setdefault(key, []).append(idx)
    out: List[Tuple[int, int]] = []
    for key in sorted(cur_by):
        for c in cur_by[key][:MAX_PAIR_PER_KEY]:
            for pr in prior_by.get(key, [])[:MAX_PAIR_PER_KEY]:
                out.append((c, pr))
    return out


def build_graph(
    cfg: Any,
    *,
    include_manuals: bool = True,
    no_body: bool = False,
    brain_isolated: bool = False,
) -> Dict[str, Any]:
    from . import router as _router
    from .manuals import ManualIndex
    from .plugins import plugin_for_config
    from .store import KnowledgeStore

    nodes: List[Dict[str, Any]] = []
    edges: List[Tuple[int, int, str]] = []
    edge_seen: set = set()

    def add_edge(a: int, b: int, kind: str) -> None:
        if a == b or a < 0 or b < 0:
            return
        key = (a, b, kind)
        if key not in edge_seen:
            edge_seen.add(key)
            edges.append((a, b, kind))

    kb_root_label = getattr(cfg, "knowledge_rel", "KNOWLEDGE") or "KNOWLEDGE"

    # 1) 길잡이별 (읽기 전용 · 정중앙 배치 · 내부 키는 constitution 유지)
    const_indices: List[int] = []
    const_by_path: Dict[str, int] = {}
    const_by_name: Dict[str, int] = {}
    primary_const_idx: Optional[int] = None
    for rel_label, cpath in _iter_constitution_files(cfg):
        try:
            raw_text = cpath.read_bytes()[:MAX_CONSTITUTION_BYTES].decode("utf-8", errors="replace")
        except OSError:
            continue
        idx = len(nodes)
        title = _heading_title(cpath, raw_text)
        node: Dict[str, Any] = {
            "id": "const:" + rel_label,
            "kind": "constitution",
            "path": rel_label,
            "title": title,
            "scope": None,
            "type": "constitution",
            "status": "active",
            "tags": ["read-only", "core"],
            "source_root": "constitution",
            "folder_path": posixpath.dirname(rel_label) or ".",
            "readonly_core": True,
        }
        if not no_body:
            node["desc"] = _clip(f"길잡이별 · AI 상시 규칙 ({rel_label}) · 읽기 전용", MAX_DESC)
            node["excerpt"] = _clip(raw_text, MAX_EXCERPT)
        nodes.append(node)
        const_indices.append(idx)
        low_rel = rel_label.lower()
        const_by_path[low_rel] = idx
        bn = posixpath.basename(low_rel)
        const_by_name.setdefault(bn, idx)
        if primary_const_idx is None and bn in ("agents.md", "claude.md", "gemini.md"):
            primary_const_idx = idx
    const_matcher = _PathMatcher()
    for k, idx in const_by_path.items():
        const_matcher.add(k, idx)
    if primary_const_idx is None and const_indices:
        primary_const_idx = const_indices[0]
    if primary_const_idx is not None:
        for ci in const_indices:
            if ci != primary_const_idx:
                add_edge(primary_const_idx, ci, "constitution")

    # 2) 장기기억 · 템플릿 · _inbox · 인계
    st = KnowledgeStore.from_config(cfg)
    try:
        notes = st.list_notes()
    finally:
        st.close()
    by_stem: Dict[str, List[int]] = {}
    by_rel: Dict[str, int] = {}
    note_indices: List[Tuple[int, Dict[str, Any]]] = []
    pending_canon: List[Tuple[int, str]] = []
    handoffs: List[int] = []
    for n in notes:
        kind = n["dir_kind"]
        if n["type"] == "handoff":
            kind = "handoff"
        idx = len(nodes)
        full_rel = f"{kb_root_label}/{n['rel_path']}"
        node = {
            "id": "kb:" + n["rel_path"],
            "kind": kind,
            "path": full_rel,
            "title": _clip(n["name"], 120),
            "scope": n["scope"],
            "type": n["type"],
            "status": n["status"],
            "tags": n["tags"][:12],
            "canonical_ref": n.get("canonical_ref") or None,
            "updated": n["updated"],
            "created": n["created_at"],
            "provenance": n["provenance"],
            "device": n["source_device"],
            "source_root": kb_root_label,
            "folder_path": posixpath.dirname(full_rel) or kb_root_label,
        }
        if not no_body:
            node["desc"] = _clip(n["description"], MAX_DESC)
            node["excerpt"] = _clip(n["excerpt"], MAX_EXCERPT)
        nodes.append(node)
        note_indices.append((idx, n))
        stem = posixpath.splitext(posixpath.basename(n["rel_path"]))[0].lower()
        by_stem.setdefault(stem, []).append(idx)
        by_stem.setdefault(str(n["name"]).lower(), []).append(idx)
        by_rel[n["rel_path"].lower()] = idx
        if kind == "handoff":
            handoffs.append(idx)
        if n.get("canonical_ref"):
            pending_canon.append((idx, str(n["canonical_ref"])))
    for lst in by_stem.values():
        lst.sort(key=lambda i: (nodes[i]["path"].count("/"), nodes[i]["path"]))
    for idx, n in note_indices:
        for target in n["links"]:
            j = _resolve_link(target, by_stem, by_rel)
            if j is not None and j != idx:
                add_edge(idx, j, "wikilink")

    handoff_hub_idx: Optional[int] = None
    if handoffs:
        handoff_hub_idx = len(nodes)
        nodes.append({
            "id": "bucket:handoff",
            "kind": "hub",
            "path": f"{kb_root_label}/_inbox",
            "title": "handoff",
            "scope": None,
            "type": None,
            "status": None,
            "tags": [],
            "source_root": kb_root_label,
            "folder_path": f"{kb_root_label}/_inbox",
        })
        for h in handoffs:
            add_edge(handoff_hub_idx, h, "handoff")

    # 3) 참고 문서 (클라우드 doc_roots + PC 전용 local_doc_roots)
    manual_by_rel: Dict[str, int] = {}
    manual_rows: List[Tuple[int, Dict[str, Any]]] = []
    toc_edge_count = 0
    pair_edge_count = 0
    has_roots = getattr(cfg, "has_doc_roots", bool(cfg.doc_roots))
    if include_manuals and has_roots and Path(cfg.manual_db_path).is_file():
        mi = ManualIndex.from_config(cfg, plugin_for_config(cfg))
        try:
            docs = mi.list_docs()
        finally:
            mi.close()
        plugin_g = plugin_for_config(cfg)
        for d in docs:
            rel_d = str(d["rel_path"])
            if rel_d.lower() in const_by_path:
                # 이미 길잡이별로 표시된 파일은 중복 노드를 만들지 않는다
                continue
            idx = len(nodes)
            src_root = str(d.get("root") or posixpath.dirname(rel_d) or "docs")
            nodes.append({
                "id": "doc:" + rel_d,
                "kind": "manual",
                "path": rel_d,
                "title": _clip(d["title"], 120),
                "scope": None,
                "type": "doc",
                "status": None,
                "tags": [d["badge"]] if d["badge"] else [],
                "hidden_text": bool(d["suspicious_hidden"]),
                "source_root": src_root,
                "folder_path": posixpath.dirname(rel_d) or src_root,
                "category": d.get("category") or "",
                "version_role": d.get("version_role") or "",
                "pair_key": d.get("pair_key") or "",
            })
            manual_by_rel[rel_d.lower()] = idx
            manual_rows.append((idx, d))
        for parent_rel, child_rel in compute_toc_links(manual_rows_paths(manual_rows), plugin_g):
            add_edge(manual_by_rel[parent_rel.lower()], manual_by_rel[child_rel.lower()], "toc")
            toc_edge_count += 1
        for cur_idx, prior_idx in compute_pair_links(manual_rows):
            add_edge(cur_idx, prior_idx, "pair")
            pair_edge_count += 1
    manual_matcher = _PathMatcher()
    for rel_low, m_idx in manual_by_rel.items():
        manual_matcher.add(rel_low, m_idx)

    # 기억 canonical_ref → 길잡이별(정확·유일 접미·파일 이름) 또는 참고 문서(@local/<alias>/… 포함, 정확·유일 접미)
    # 'AGENTS.md#5.2; Alpha/.agents/AGENTS.md#4.4'처럼 ';'로 이은 복수 참조는 하나씩 연결한다(중복 엣지는 add_edge가 거른다)
    for note_idx, ref in pending_canon:
        for one in str(ref).split(";"):
            one = one.strip()
            if not one:
                continue
            ci = _match_constitution(one, const_by_path, const_by_name, const_matcher)
            if ci is not None:
                add_edge(ci, note_idx, "constitution")
                continue
            m_hit = manual_matcher.match(one)
            if m_hit is not None:
                add_edge(note_idx, m_hit, "wikilink")

    # 4) 라우팅 트리거 (routing_rules.json 읽기 전용) & 연결선
    rules_file = Path(cfg.kb_root) / "routing_rules.json"
    if rules_file.is_file():
        try:
            rules_raw = json.loads(rules_file.read_text(encoding="utf-8-sig"))
            rules = _router.validate_rules(rules_raw)
        except Exception:  # noqa: BLE001 — fail-open
            rules = None
        if rules is not None:
            for r in rules.get("routes", []):
                rid = str(r["id"])
                t_idx = len(nodes)
                tnode: Dict[str, Any] = {
                    "id": "route:" + rid,
                    "kind": "trigger",
                    "path": f"{kb_root_label}/routing_rules.json#{rid}",
                    "title": _clip(r.get("title") or rid, 120),
                    "scope": r.get("kb_scope"),
                    "type": "trigger",
                    "status": "active",
                    "tags": list(r.get("keywords") or [])[:10],
                    "source_root": "routing",
                    "folder_path": f"{kb_root_label}/routing_rules.json",
                }
                nodes.append(tnode)
                explicit_linked = 0
                for pp in r.get("primary_paths") or []:
                    pp_norm = _norm_ref(pp)
                    ci = _match_constitution(pp_norm, const_by_path, const_by_name, const_matcher)
                    if ci is not None:
                        add_edge(ci, t_idx, "constitution")
                        explicit_linked += 1
                        continue
                    mi_idx = manual_matcher.match(pp_norm)
                    if mi_idx is not None:
                        add_edge(t_idx, mi_idx, "trigger")
                        explicit_linked += 1
                        continue
                    note_j = _resolve_link(pp_norm, by_stem, by_rel)
                    if note_j is not None:
                        add_edge(t_idx, note_j, "trigger")
                        explicit_linked += 1
                for sm in r.get("seed_memories") or []:
                    note_j = _resolve_link(str(sm), by_stem, by_rel)
                    if note_j is not None:
                        add_edge(t_idx, note_j, "trigger")
                        explicit_linked += 1
                if explicit_linked == 0:
                    tools = set(r.get("tools") or [])
                    linked = 0
                    if "inbox" in tools and handoff_hub_idx is not None:
                        add_edge(t_idx, handoff_hub_idx, "trigger")
                        linked += 1
                    if "manual" in tools and manual_rows:
                        cat = r.get("manual_category")
                        cands = [i for i, d in manual_rows if (not cat or d.get("category") == cat) and d.get("version_role") == "toc"]
                        if not cands:
                            cands = [i for i, d in manual_rows if not cat or d.get("category") == cat]
                        for mi_idx in cands[:6]:
                            add_edge(t_idx, mi_idx, "trigger")
                            linked += 1
                    if "search" in tools:
                        sc = r.get("kb_scope")
                        kws = {k.lower() for k in (r.get("keywords") or []) if len(k) >= 2}
                        for n_idx, n_raw in note_indices:
                            if linked >= 6:
                                break
                            if sc and n_raw.get("scope") == sc:
                                add_edge(t_idx, n_idx, "trigger")
                                linked += 1
                            elif not sc and kws:
                                hay = (str(n_raw.get("name") or "") + " " + " ".join(n_raw.get("tags") or [])).lower()
                                if any(k in hay for k in kws):
                                    add_edge(t_idx, n_idx, "trigger")
                                    linked += 1

    # 출처 폴더 순서(길잡이별 → KNOWLEDGE → 클라우드/로컬 문서 폴더 → 라우팅)
    seen_roots: List[str] = []
    for nd in nodes:
        sr = str(nd.get("source_root") or "")
        if sr and sr not in seen_roots:
            seen_roots.append(sr)

    return {
        "meta": {
            "version": __version__,
            "generated_at": _paths.utc_now_iso(),
            "tool_prefix": cfg.tool_prefix,
            "no_body": bool(no_body),
            "brain_isolated": bool(brain_isolated),
            "profile": getattr(cfg, "profile_name", None) or "",
            "profiles": _list_profiles_meta(cfg),
            "source_roots": seen_roots,
            "kb_root": kb_root_label,
            "lang_default": cfg.lang if cfg.lang in ("ko", "en") else "auto",
            "scopes": [{"id": s["id"], "label": s["label"], "color": s["color"]} for s in cfg.scopes],
            "toc_edges": toc_edge_count,
            "pair_edges": pair_edge_count,
        },
        "nodes": nodes,
        "edges": [list(e) for e in edges],
    }


def _json_for_html(obj: Any) -> str:
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _sha256_b64(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def load_assets() -> Tuple[str, str]:
    js = (ASSET_DIR / "atlas.js").read_text(encoding="utf-8")
    css = (ASSET_DIR / "atlas.css").read_text(encoding="utf-8")
    return js, css


def assets_hash() -> str:
    js, css = load_assets()
    return hashlib.sha256((js + "\n" + css).encode("utf-8")).hexdigest()[:12]


_BRAND_ICON_CACHE: Dict[str, str] = {}


def _png_data_uri(path: Path) -> str:
    """PNG 파일 → data:image/png;base64 URI(경로별로 한 번만 읽어 캐시). 없거나 PNG가 아니면 빈 문자열(fail-open)."""
    key = str(path)
    if key not in _BRAND_ICON_CACHE:
        uri = ""
        try:
            raw = Path(path).read_bytes()
            if raw.startswith(b"\x89PNG\r\n\x1a\n"):
                uri = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        except OSError:
            uri = ""
        _BRAND_ICON_CACHE[key] = uri
    return _BRAND_ICON_CACHE[key]


def load_brand_icon_uri() -> str:
    """패키지 동봉 assets/arodam_32.png → 파비콘용 data URI."""
    return _png_data_uri(BRAND_ICON_PATH)


def load_brand_header_icon_uri() -> str:
    """패키지 동봉 assets/arodam_128.png → 헤더 로고용 data URI."""
    return _png_data_uri(BRAND_HEADER_ICON_PATH)


def _body_with_brand(icon_uri: str) -> str:
    if icon_uri:
        return HTML_BODY.replace(BRAND_ICON_PLACEHOLDER, icon_uri)
    # 아이콘 파일이 없으면 깨진 이미지 대신 태그째 뺀다
    return re.sub(r'<img class="brand-ico"[^>]*>\n', "", HTML_BODY)


def csp_for(js: str, css: str, live: bool, *, http_header: bool = False) -> str:
    return (
        "default-src 'none'; "
        f"script-src 'sha256-{_sha256_b64(js)}'; "
        f"style-src 'sha256-{_sha256_b64(css)}'; "
        "img-src data:; "
        + ("connect-src 'self'; " if live else "")
        + "base-uri 'none'; form-action 'none'"
        + ("; frame-ancestors 'none'" if http_header else "")
    )


def render_html(graph: Dict[str, Any], *, live: bool = False, launch_token: str = "") -> str:
    js, css = load_assets()
    data = dict(graph)
    meta = dict(graph.get("meta") or {}, live=bool(live), tpl_hash=assets_hash())
    if live and launch_token:
        meta["launch_token"] = str(launch_token)
    data["meta"] = meta
    data["i18n"] = I18N
    png_uri = load_brand_icon_uri()
    header_uri = load_brand_header_icon_uri()
    # 파비콘은 공식 PNG 32 하나(없으면 생략 · 라이브 모드는 /favicon.ico도 서빙)
    favicon = f"<link rel=\"icon\" type=\"image/png\" sizes=\"32x32\" href=\"{png_uri}\">\n" if png_uri else ""
    return (
        "<!DOCTYPE html>\n<html lang=\"ko\" data-theme=\"dark\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<meta http-equiv=\"Content-Security-Policy\" content=\"{csp_for(js, css, live)}\">\n"
        "<meta name=\"referrer\" content=\"no-referrer\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta name=\"color-scheme\" content=\"dark light\">\n"
        "<title>Arodam Atlas</title>\n"
        f"{favicon}"
        f"<style>{css}</style>\n</head>\n<body>\n{_body_with_brand(header_uri)}"
        f"<script type=\"application/json\" id=\"arodam-data\">{_json_for_html(data)}</script>\n"
        f"<script>{js}</script>\n</body>\n</html>\n"
    )


def write_atlas(cfg: Any, out: Optional[Path] = None, *, no_body: bool = False, include_manuals: bool = True) -> Path:
    target = Path(out) if out else Path(cfg.atlas_out)
    _paths.assert_not_in_sync_dir(target, (cfg.cloud_root,), what="성도 HTML")
    html = render_html(build_graph(cfg, include_manuals=include_manuals, no_body=no_body))
    _paths.atomic_write_text(target, html)
    return target


# ---------------------------------------------------------------------------
# --live: 읽기 전용 GET 3종 + ETag(304) + 다중 브레인 읽기전용 전환 + SO_EXCLUSIVEADDRUSE
# ---------------------------------------------------------------------------

def _stat_sig(path: Path) -> str:
    try:
        st = path.stat()
        return f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return "none"


def compute_graph_etag(cfg: Any, *, include_manuals: bool, no_body: bool) -> str:
    """DB(WAL 포함)·_merged.log·routing_rules·길잡이별 파일·에셋 해시만으로 빠른 변경 지문을 계산한다."""
    parts = [
        __version__,
        assets_hash(),
        str(getattr(cfg, "profile_name", "") or ""),
        str(int(bool(include_manuals))),
        str(int(bool(no_body))),
        _stat_sig(Path(cfg.db_path)),
        _stat_sig(Path(str(cfg.db_path) + "-wal")),
        _stat_sig(Path(cfg.kb_root) / "_merged.log"),
        _stat_sig(Path(cfg.kb_root) / "routing_rules.json"),
        _stat_sig(Path(cfg.manual_db_path)) if include_manuals else "no_man",
        _stat_sig(Path(str(cfg.manual_db_path) + "-wal")) if include_manuals else "no_man_wal",
    ]
    for _lbl, cp in _iter_constitution_files(cfg):
        parts.append(_stat_sig(cp))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


LAUNCH_COOLDOWN_SEC = 3.0


def _launcher_cmd(cfg: Any) -> List[str]:
    """성도 헤더 [런처 열기] 버튼이 실행하는 고정 명령(요청 인자 미허용)."""
    py_exe = sys.executable
    if os.name == "nt":
        pyw = Path(py_exe).with_name("pythonw.exe")
        if pyw.is_file():
            py_exe = str(pyw)
    cmd = [py_exe, "-P", "-B", "-X", "utf8", "-m", "arodam.gui"]
    prof = getattr(cfg, "profile_name", None)
    if prof:
        cmd.extend(["--profile", str(prof)])
    elif getattr(cfg, "source", "") == "explicit_file" and getattr(cfg, "manifest_path", None):
        cmd.extend(["--config", str(cfg.manifest_path)])
    return cmd


def _launch_launcher_process(cfg: Any) -> None:
    cmd = _launcher_cmd(cfg)
    flags = 0
    extra: Dict[str, Any] = {}
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        extra["creationflags"] = flags
    else:
        extra["start_new_session"] = True
    subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra
    )


class _ExclusiveLiveServer(ThreadingHTTPServer):
    """Windows에서 같은 포트 이중 바인딩(포트 하이재킹)을 차단하는 127.0.0.1 서버."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


def make_handler(
    cfg: Any,
    *,
    no_body: bool,
    include_manuals: bool,
    launcher_fn: Optional[Callable[[Any], Any]] = None,
) -> type:
    lock = threading.Lock()
    caches: Dict[str, Dict[str, Any]] = {}
    launch_token = secrets.token_urlsafe(24)
    last_launch_ts = [0.0]
    run_launcher = launcher_fn or _launch_launcher_process

    def _resolve_profile_cfg(req_profile: Optional[str]) -> Optional[Tuple[Any, bool, bool]]:
        """(대상 ArodamConfig, 적용할 no_body, brain_isolated 여부). 미등록 프로필은 None."""
        cur_name = getattr(cfg, "profile_name", None) or ""
        if not req_profile or req_profile == cur_name:
            return cfg, bool(no_body), False
        from . import config as _config

        try:
            pdata = _config.load_profiles(Path(cfg.home))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(pdata, dict) or req_profile not in (pdata.get("profiles") or {}):
            return None
        try:
            other_cfg = _config.load_config(profile=req_profile, cwd=str(cfg.cloud_root))
        except Exception:  # noqa: BLE001
            return None
        # 비활성 브레인은 항상 --no-body 기본 격리(데이터 혼합 방지)
        return other_cfg, True, True

    def _get_cached(target_cfg: Any, eff_no_body: bool, isolated: bool) -> Tuple[str, Dict[str, Any], bytes]:
        ckey = f"{getattr(target_cfg, 'profile_name', '') or '__default__'}|{int(eff_no_body)}"
        cache = caches.setdefault(ckey, {"etag": None, "graph": None, "json_bytes": None})
        etag = compute_graph_etag(target_cfg, include_manuals=include_manuals, no_body=eff_no_body)
        if cache["etag"] == etag and cache["graph"] is not None and cache["json_bytes"] is not None:
            return etag, cache["graph"], cache["json_bytes"]
        graph = build_graph(target_cfg, include_manuals=include_manuals, no_body=eff_no_body, brain_isolated=isolated)
        etag = compute_graph_etag(target_cfg, include_manuals=include_manuals, no_body=eff_no_body)
        graph["meta"]["etag"] = etag
        graph["meta"]["tpl_hash"] = assets_hash()
        jb = json.dumps(graph, ensure_ascii=False).encode("utf-8")
        cache["etag"] = etag
        cache["graph"] = graph
        cache["json_bytes"] = jb
        return etag, graph, jb

    class Handler(BaseHTTPRequestHandler):
        server_version = "ArodamAtlas"
        sys_version = ""

        def log_message(self, *_a: Any) -> None:  # 콘솔 소음 억제
            return

        def _server_port(self) -> int:
            return int(self.server.server_address[1])

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
            return host in ("127.0.0.1", "localhost")

        def _host_exact_ok(self) -> Optional[str]:
            raw = (self.headers.get("Host") or "").strip().lower()
            port = self._server_port()
            return raw if raw in (f"127.0.0.1:{port}", f"localhost:{port}") else None

        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(code)
            if ctype:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            parts = urlsplit(self.path)
            path = parts.path
            if path not in LIVE_ROUTES:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            if path == "/favicon.ico":
                try:
                    ico = BRAND_ICO_PATH.read_bytes()
                except OSError:
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                self._send(200, ico, "image/x-icon")
                return
            if path == "/healthz":
                # 중복 실행·옵션 일치 감지용(경로·비밀값·토큰 미포함)
                body = {
                    "ok": True,
                    "version": __version__,
                    "brain_id": cfg_brain_id(cfg),
                    "no_body": bool(no_body),
                    "include_manuals": bool(include_manuals),
                }
                self._send(200, json.dumps(body).encode("utf-8"), "application/json")
                return
            qs = parse_qs(parts.query, keep_blank_values=False)
            req_profile = (qs.get("profile") or [None])[0]
            resolved = _resolve_profile_cfg(req_profile)
            if resolved is None:
                self._send(404, b"unknown profile", "text/plain; charset=utf-8")
                return
            target_cfg, eff_no_body, isolated = resolved
            with lock:
                etag_now = compute_graph_etag(target_cfg, include_manuals=include_manuals, no_body=eff_no_body)
                quoted = f'"{etag_now}"'
                if path == "/graph.json":
                    inm = (self.headers.get("If-None-Match") or "").strip()
                    if inm == quoted or inm == etag_now:
                        self._send(304, b"", "", {"ETag": quoted})
                        return
                    etag_now, _g, jb = _get_cached(target_cfg, eff_no_body, isolated)
                    self._send(200, jb, "application/json; charset=utf-8", {"ETag": f'"{etag_now}"'})
                    return
                etag_now, graph, _jb = _get_cached(target_cfg, eff_no_body, isolated)
            js, css = load_assets()
            html = render_html(graph, live=True, launch_token=launch_token)
            self._send(
                200,
                html.encode("utf-8"),
                "text/html; charset=utf-8",
                {"Content-Security-Policy": csp_for(js, css, True, http_header=True), "ETag": f'"{etag_now}"'},
            )

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path != "/open-launcher":
                self._send(405, b"method not allowed", "text/plain; charset=utf-8", {"Allow": "GET"})
                return
            host_exact = self._host_exact_ok()
            if not host_exact:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin != f"http://{host_exact}":
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            sfs = self.headers.get("Sec-Fetch-Site")
            if sfs is not None and sfs.strip().lower() != "same-origin":
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if self.headers.get("Transfer-Encoding"):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            cl = self.headers.get("Content-Length")
            if cl is not None and cl.strip() != "0":
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            tok = (self.headers.get("X-Arodam-Token") or "").strip()
            if not tok or not secrets.compare_digest(tok, launch_token):
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            now = time.monotonic()
            with lock:
                prev = last_launch_ts[0]
                if prev > 0.0 and (now - prev) < LAUNCH_COOLDOWN_SEC:
                    self._send(429, b"too many requests", "text/plain; charset=utf-8", {"Retry-After": "3"})
                    return
                last_launch_ts[0] = now
            try:
                run_launcher(cfg)
            except OSError:
                with lock:
                    last_launch_ts[0] = prev
                self._send(500, b"launcher error", "text/plain; charset=utf-8")
                return
            self._send(204, b"", "")

        def _deny(self) -> None:
            self._send(405, b"method not allowed", "text/plain; charset=utf-8", {"Allow": "GET"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _deny  # noqa: N815

    return Handler


def make_live_server(
    cfg: Any,
    port: int = 0,
    *,
    no_body: bool = False,
    include_manuals: bool = True,
    launcher_fn: Optional[Callable[[Any], Any]] = None,
) -> ThreadingHTTPServer:
    return _ExclusiveLiveServer(
        ("127.0.0.1", int(port)),
        make_handler(cfg, no_body=no_body, include_manuals=include_manuals, launcher_fn=launcher_fn),
    )


# ── 격리된 전용 앱 창(--app) 도우미 ─────────────────────────────────────────────


def cfg_brain_id(cfg: Any) -> str:
    """설정의 12자리 브레인 식별자(경로 해시). 없으면 빈 문자열."""
    v = getattr(cfg, "brain_id", None) or getattr(cfg, "brain", None) or ""
    return str(v)


def find_app_browser(*, _which: Any = None, _exists: Any = None, _platform: Optional[str] = None,
                     _env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """--app 창을 띄울 Chromium 계열 브라우저 실행 파일(Edge 우선, Chrome 지원). 없으면 None."""
    which = _which or shutil.which
    exists = _exists or (lambda p: Path(p).is_file())
    plat = _platform or sys.platform
    env = os.environ if _env is None else _env
    cands: List[str] = []
    if plat.startswith("win"):
        pf86 = env.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
        pf = env.get("ProgramFiles") or r"C:\Program Files"
        lad = env.get("LOCALAPPDATA") or ""
        for base, rel in ((pf86, r"Microsoft\Edge\Application\msedge.exe"), (pf, r"Microsoft\Edge\Application\msedge.exe"),
                          (lad, r"Microsoft\Edge\Application\msedge.exe"), (pf, r"Google\Chrome\Application\chrome.exe"),
                          (pf86, r"Google\Chrome\Application\chrome.exe"), (lad, r"Google\Chrome\Application\chrome.exe")):
            if base:
                cands.append(str(Path(base).joinpath(*rel.split("\\"))))
        names: Tuple[str, ...] = ("msedge", "chrome", "chromium")
    elif plat == "darwin":
        cands = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                 "/Applications/Chromium.app/Contents/MacOS/Chromium"]
        names = ("google-chrome", "chromium", "microsoft-edge")
    else:
        names = ("chromium", "chromium-browser", "google-chrome", "microsoft-edge")
    for c in cands:
        try:
            if exists(c):
                return c
        except OSError:
            continue
    for n in names:
        found = which(n)
        if found:
            return str(found)
    return None


def app_profile_dir(brain_id: str = "", env: Optional[Mapping[str, str]] = None) -> Path:
    """앱 창 전용 브라우저 프로필(PC 로컬 전용, 클라우드 동기화 폴더에 두지 않는다)."""
    e = os.environ if env is None else env
    safe = brain_id if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", brain_id or "") else "default"
    home = (e.get("ARODAM_HOME") or "").strip()
    if home:
        base = Path(home)
    elif os.name == "nt" and (e.get("LOCALAPPDATA") or "").strip():
        base = Path(e["LOCALAPPDATA"].strip()) / "arodam"
    else:
        user = (e.get("USERPROFILE") or e.get("HOME") or "").strip()
        base = (Path(user) if user else Path.home()) / ".arodam"
    return base / "atlas_app" / safe


def build_app_browser_cmd(browser: str, url: str, profile_dir: Path) -> List[str]:
    """기존 브라우저 계정·쿠키·확장과 분리된 --app 창 명령."""
    return [browser, f"--app={url}", f"--user-data-dir={profile_dir}", "--no-first-run",
            "--no-default-browser-check", "--disable-sync", "--window-size=1360,860"]


def probe_existing_live(
    port: int,
    brain_id: str,
    timeout: float = 0.25,
    *,
    no_body: Optional[bool] = None,
    include_manuals: Optional[bool] = None,
) -> Optional[str]:
    """같은 브레인·같은 노출 옵션의 라이브 서버가 이미 그 포트에서 돌고 있으면 그 URL, 아니면 None."""
    import urllib.request  # noqa: PLC0415 — 앱 창 모드에서만 쓴다

    url = f"http://127.0.0.1:{int(port)}/"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 시스템 프록시 우회
    try:
        with opener.open(url + "healthz", timeout=timeout) as resp:
            data = json.loads(resp.read(4096).decode("utf-8"))
    except Exception:  # noqa: BLE001 — 연결 거부·시간 초과·다른 서비스는 모두 "없음"
        return None
    if not (isinstance(data, dict) and data.get("ok") is True and brain_id and data.get("brain_id") == brain_id):
        return None
    if no_body is not None:
        srv_nb = data.get("no_body")
        if srv_nb is None:
            if no_body is True:
                return None  # 구버전 서버는 본문을 노출할 수 있으므로 --no-body 요청 시 재사용하지 않는다
        elif bool(srv_nb) != bool(no_body):
            return None
    if include_manuals is not None:
        srv_im = data.get("include_manuals")
        if srv_im is not None and bool(srv_im) != bool(include_manuals):
            return None
    return url
