"""마지막으로 보던 종목 기억·복원 검증.

새로고침(F5)마다 '가장 저평가(최저 위치) 종목'으로 되돌아가지 않고, 마지막으로 보던
종목 차트가 그대로 다시 열리는지 확인한다.

1) 순수 함수 단위 테스트: normalize_stock_code / stock_query_for_last_stock /
   initial_query_from_url / remember_last_stock / 런타임 파일 저장·복원
2) Streamlit AppTest:
   - 저장된 종목이 없으면 기존처럼 최저 위치 종목 자동 선정 + 기록(초기 종목 캡션)
   - 검색 확정·자동완성 후보 클릭·스캐너 탭 '선택 종목 차트 열기' 시 ?q=코드 갱신
   - 새로고침(새 세션 + 같은 query_params ?q=코드) → 최저 위치 종목 조회 없이 그 종목
   - URL만 있고 메모리·파일이 없어도 ?q=코드/지수로 열림
   - 맨 주소 재접속(URL에 q 없음) → 서버 메모리/런타임 파일의 마지막 종목 복원
   - 잘못된 ?q 값·저장 없음 → 기존 자동 선정 폴백
   - 전체보기 진입/복원에도 선택 종목과 ?q 유지

실행: python3 test_last_stock.py
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

FAILS = []

TAB_CHART = "📈 종목·지수 차트"
TAB_SCAN = "🔍 무릎 아래 종목 스캐너"

# 테스트가 실제 /tmp 런타임 파일을 건드리지 않도록 격리 경로를 쓴다.
_TEST_DIR = tempfile.mkdtemp(prefix="stock_last_stock_test_")
LAST_FILE = os.path.join(_TEST_DIR, "last_stock.json")
os.environ["STOCK_POSITION_LAST_STOCK_FILE"] = LAST_FILE


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def by_key(seq, key):
    return next((x for x in seq if getattr(x, "key", None) == key), None)


def auto_caps(at):
    return [c.value for c in at.caption if c.value.startswith("초기 종목:")]


def metric_labels(at):
    return [m.label for m in at.metric]


def reset_last_stock(clear_memory=True, remove_file=True):
    """저장된 마지막 종목을 비운다(서버 메모리 캐시 + 런타임 파일)."""
    if clear_memory:
        st.cache_resource.clear()
    if remove_file:
        for p in (LAST_FILE, LAST_FILE + ".tmp"):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass


def read_last_file():
    try:
        with open(LAST_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ── 1. 순수 함수 단위 테스트(app.py의 해당 구간만 실행) ────────────────────
src = open("app.py", encoding="utf-8").read()
block = src[
    src.index("# ── 마지막으로 보던 종목 기억·복원"):
    src.index("def _to_num(cell: dict) -> float:")
]


class _FakeQueryParams(dict):
    def __setitem__(self, k, v):
        super().__setitem__(k, str(v))


class _FakeSt:
    def __init__(self):
        self.query_params = _FakeQueryParams()

    def cache_resource(self, *args, **kwargs):
        return lambda f: f


fake_st = _FakeSt()
_mem = {"code": "", "name": ""}
ns = {
    "re": re,
    "json": json,
    "os": os,
    "Path": Path,
    "INDEX_CODES": {"KOSPI", "KOSDAQ"},
    "INDEX_ALIASES": {
        "코스피": ("KOSPI", "코스피 지수"),
        "kospi": ("KOSPI", "코스피 지수"),
        "코스닥": ("KOSDAQ", "코스닥 지수"),
        "kosdaq": ("KOSDAQ", "코스닥 지수"),
    },
    "is_index": lambda code: (code or "").upper() in ("KOSPI", "KOSDAQ"),
    "st": fake_st,
}
exec(block, ns)
ns["_last_stock_store"] = lambda: _mem  # 가짜 메모리 보관함 공유

normalize_stock_code = ns["normalize_stock_code"]
index_display_name = ns["index_display_name"]
stock_query_for_last_stock = ns["stock_query_for_last_stock"]
initial_query_from_url = ns["initial_query_from_url"]
remember_last_stock = ns["remember_last_stock"]
load_last_stock = ns["load_last_stock"]
load_last_stock_file = ns["load_last_stock_file"]
save_last_stock_file = ns["save_last_stock_file"]
LAST_STOCK_PARAM = ns["LAST_STOCK_PARAM"]

check("정규화: 6자리 코드 그대로", normalize_stock_code("005930") == "005930")
check("정규화: 대소문자 지수", normalize_stock_code("kospi") == "KOSPI"
      and normalize_stock_code("Kosdaq") == "KOSDAQ")
check("정규화: 리스트 첫 값", normalize_stock_code(["000660", "005930"]) == "000660")
check("정규화: 종목명·잘못된 값은 빈 문자열",
      normalize_stock_code("삼성전자") == "" and normalize_stock_code("12345") == ""
      and normalize_stock_code("") == "" and normalize_stock_code(None) == "")
check("지수 표시 이름", index_display_name("KOSPI") == "코스피 지수"
      and index_display_name("KOSDAQ") == "코스닥 지수")
check("검색어 복원: 이름 우선", stock_query_for_last_stock({"code": "005930", "name": "삼성전자"}) == "삼성전자")
check("검색어 복원: 이름 없으면 코드", stock_query_for_last_stock({"code": "005930", "name": ""}) == "005930")
check("검색어 복원: 지수 이름 없으면 지수명", stock_query_for_last_stock({"code": "KOSPI"}) == "코스피 지수")
check("검색어 복원: 빈 저장값", stock_query_for_last_stock({}) == "")

# 런타임 파일 저장·복원
for p in (LAST_FILE, LAST_FILE + ".tmp"):
    try:
        os.remove(p)
    except FileNotFoundError:
        pass
check("파일 없을 때 빈 dict", load_last_stock_file() == {})
save_last_stock_file("005930", "삼성전자")
check("파일 저장 → 복원", load_last_stock_file() == {"code": "005930", "name": "삼성전자"},
      load_last_stock_file())
with open(LAST_FILE, "w", encoding="utf-8") as f:
    f.write("not-json{")
check("깨진 파일은 안전하게 무시", load_last_stock_file() == {})
with open(LAST_FILE, "w", encoding="utf-8") as f:
    json.dump({"code": "삼성전자", "name": "?"}, f)
check("잘못된 코드가 든 파일도 무시", load_last_stock_file() == {})

# remember_last_stock: 메모리 + 파일 + URL(q) 세 곳 모두 갱신
os.remove(LAST_FILE)
_mem.update({"code": "", "name": ""})
fake_st.query_params.clear()
remember_last_stock("005930", "삼성전자")
check("기록: URL ?q=005930", fake_st.query_params.get("q") == "005930", dict(fake_st.query_params))
check("기록: 메모리", _mem == {"code": "005930", "name": "삼성전자"}, str(_mem))
check("기록: 파일", read_last_file() == {"code": "005930", "name": "삼성전자"}, str(read_last_file()))
remember_last_stock("KOSPI", "코스피 지수")
check("기록: 지수 ?q=KOSPI로 갱신", fake_st.query_params.get("q") == "KOSPI")
remember_last_stock("invalid-code", "x")
check("기록: 잘못된 코드는 무시", fake_st.query_params.get("q") == "KOSPI"
      and _mem["code"] == "KOSPI")

# load_last_stock: 메모리 → 파일 순
_mem.update({"code": "", "name": ""})
check("로드: 메모리 비면 파일", load_last_stock() == {"code": "KOSPI", "name": "코스피 지수"},
      load_last_stock())
_mem.update({"code": "005930", "name": "삼성전자"})
check("로드: 메모리가 파일보다 우선", load_last_stock() == {"code": "005930", "name": "삼성전자"},
      load_last_stock())

# initial_query_from_url: URL ?q 우선, 메모리 코드와 같으면 이름으로 복원
fake_st.query_params["q"] = "005930"
check("URL 복원: 같은 코드의 저장 이름 사용", initial_query_from_url() == "삼성전자")
_mem.update({"code": "000660", "name": "SK하이닉스"})
check("URL 복원: 다른 종목이 저장돼 있으면 URL 코드 사용", initial_query_from_url() == "005930")
save_last_stock_file("000660", "SK하이닉스")
fake_st.query_params["q"] = "KOSPI"
_mem.update({"code": "", "name": ""})
check("URL 복원: 지수(q=KOSPI)", initial_query_from_url() == "코스피 지수")
fake_st.query_params["q"] = "kosdaq"
check("URL 복원: 소문자 지수", initial_query_from_url() == "코스닥 지수")
fake_st.query_params["q"] = "삼성전자"
check("URL 복원: 잘못된 값은 빈 문자열", initial_query_from_url() == "")
fake_st.query_params.clear()
check("URL 복원: q 없음", initial_query_from_url() == "")

# ── 2. Streamlit AppTest ────────────────────────────────────────────────
# 2-1) 저장된 마지막 종목이 없으면 기존처럼 최저 위치 종목 자동 선정 + 기록
reset_last_stock()
at = AppTest.from_file("app.py", default_timeout=300).run()
check("저장 없음: 앱 첫 실행 예외 없음", not at.exception, exc_msgs(at))
check("저장 없음: 기존 최저 위치 종목 자동 선정(초기 종목 캡션)", bool(auto_caps(at)), at.caption[:2])
auto = at.session_state.get("auto_pick") or {}
auto_code = auto.get("코드", "")
check("자동 선정 종목이 URL ?q=코드로 기록",
      bool(auto_code) and at.query_params.get("q") == auto_code,
      f"auto={auto_code} / q={dict(at.query_params)}")
check("자동 선정 종목이 런타임 파일에도 기록", read_last_file().get("code") == auto_code,
      str(read_last_file()))

# 2-2) 사이드바에서 종목 확정 → URL·파일 갱신, 자동 선정 캡션 사라짐
by_key(at.sidebar.text_input, "selected_query").set_value("삼성전자")
at.run()
check("삼성전자 조회 예외 없음", not at.exception, exc_msgs(at))
check("검색 확정: ?q=005930", at.query_params.get("q") == "005930", dict(at.query_params))
check("검색 확정: 런타임 파일 code/name",
      read_last_file() == {"code": "005930", "name": "삼성전자"}, str(read_last_file()))
check("검색 확정: 차트 지표 = 삼성전자 (005930)",
      "삼성전자 (005930)" in metric_labels(at), metric_labels(at)[:3])
check("검색 확정 후 초기 종목 캡션 없음", not auto_caps(at), auto_caps(at))

# 2-3) 자동완성 후보 클릭(삼성SDI) → ?q=006400
by_key(at.sidebar.text_input, "selected_query").set_value("삼성")
at.run()
cand = by_key(at.button, "main_sug_006400")
check("후보 '삼성SDI (006400)' 버튼 표시", cand is not None and cand.label == "삼성SDI (006400)",
      [(b.key, b.label) for b in at.button][:6])
if cand is not None:
    cand.click()
    at.run()
    check("후보 클릭 예외 없음", not at.exception, exc_msgs(at))
    check("후보 클릭: selected_query = 삼성SDI", at.session_state.get("selected_query") == "삼성SDI")
    check("후보 클릭: ?q=006400", at.query_params.get("q") == "006400", dict(at.query_params))
    check("후보 클릭: 런타임 파일 code=006400", read_last_file().get("code") == "006400",
          str(read_last_file()))

    # 2-4) 전체보기 진입·복원에도 선택 종목과 ?q 유지
    enter = by_key(at.button, "chart_fs_enter")
    check("'⛶ 가로 전체보기' 버튼 존재", enter is not None)
    if enter is not None:
        enter.click()
        at.run()
        check("전체보기 진입 예외 없음", not at.exception, exc_msgs(at))
        # 전체보기 중에는 사이드바 검색 위젯이 사라져 selected_query 위젯 키가 비워지므로
        # (기존 설계) 보관해 둔 chart_prefs.query로 종목을 유지한다.
        check("전체보기: 보관된 선택 종목·?q 유지",
              (at.session_state.get("chart_prefs") or {}).get("query") == "삼성SDI"
              and at.query_params.get("q") == "006400",
              f"{at.session_state.get('chart_prefs')} / {dict(at.query_params)}")
        check("전체보기: 요약에 삼성SDI (006400) 표시",
              any("삼성SDI (006400)" in m.value for m in at.markdown),
              [m.value[:60] for m in at.markdown][:3])
        exit_btn = by_key(at.button, "chart_fs_exit")
        check("전체보기 닫기 버튼 존재", exit_btn is not None)
        if exit_btn is not None:
            exit_btn.click()
            at.run()
            check("기본 화면 복원 예외 없음", not at.exception, exc_msgs(at))
            check("복원: 선택 종목·?q 유지",
                  at.session_state.get("selected_query") == "삼성SDI"
                  and at.query_params.get("q") == "006400",
                  f"{at.session_state.get('selected_query')} / {dict(at.query_params)}")

# 다시 삼성전자로 확정해 두고 새로고침 시나리오로
by_key(at.sidebar.text_input, "selected_query").set_value("삼성전자")
at.run()
check("새로고침 준비: ?q=005930", at.query_params.get("q") == "005930", dict(at.query_params))

# 2-5) 새로고침: 새 세션 + 같은 URL(?q=005930) → 최저 위치 종목 조회 없이 그 종목
at2 = AppTest.from_file("app.py", default_timeout=300)
at2.query_params["q"] = "005930"
at2.run()
check("새로고침(같은 ?q): 예외 없음", not at2.exception, exc_msgs(at2))
check("새로고침: 최저 위치 종목 자동 선정을 하지 않음(초기 종목 캡션 없음)",
      not auto_caps(at2), auto_caps(at2))
check("새로고침: auto_pick 계산 안 함", "auto_pick" not in at2.session_state)
check("새로고침: 선택 종목 = 삼성전자", at2.session_state.get("selected_query") == "삼성전자",
      at2.session_state.get("selected_query"))
check("새로고침: 차트 지표 = 삼성전자 (005930)",
      "삼성전자 (005930)" in metric_labels(at2), metric_labels(at2)[:3])
check("새로고침: ?q=005930 유지", at2.query_params.get("q") == "005930")

# 2-6) 서버 메모리·파일이 모두 비어도 URL ?q=코드만으로 열림(서버 재시작 후 북마크)
reset_last_stock(clear_memory=True, remove_file=True)
at3 = AppTest.from_file("app.py", default_timeout=300)
at3.query_params["q"] = "005930"
at3.run()
check("URL만(저장 없음): 예외 없음", not at3.exception, exc_msgs(at3))
check("URL만: 자동 선정 없이 해당 코드로 열림",
      at3.session_state.get("selected_query") == "005930" and not auto_caps(at3),
      f"{at3.session_state.get('selected_query')} / caps={auto_caps(at3)}")
check("URL만: 차트 지표 = 삼성전자 (005930)",
      "삼성전자 (005930)" in metric_labels(at3), metric_labels(at3)[:3])
check("URL만: ?q=005930 유지", at3.query_params.get("q") == "005930")

# 2-7) 맨 주소 재접속(URL에 q 없음) → 서버 메모리의 마지막 종목 복원
at_bare = AppTest.from_file("app.py", default_timeout=300).run()
check("맨 주소(메모리): 예외 없음", not at_bare.exception, exc_msgs(at_bare))
check("맨 주소(메모리): 마지막 종목 삼성전자 복원",
      at_bare.session_state.get("selected_query") == "삼성전자" and not auto_caps(at_bare),
      f"{at_bare.session_state.get('selected_query')} / caps={auto_caps(at_bare)}")
check("맨 주소(메모리): 차트 지표 = 삼성전자 (005930)",
      "삼성전자 (005930)" in metric_labels(at_bare), metric_labels(at_bare)[:3])
check("맨 주소(메모리): URL ?q=005930 자동 기록", at_bare.query_params.get("q") == "005930",
      dict(at_bare.query_params))

# 2-8) 맨 주소 + 서버 메모리만 비움(서버 프로세스 재시작, 같은 컨테이너 파일은 남음) → 파일로 복원
reset_last_stock(clear_memory=True, remove_file=False)
check("파일 남아 있음", read_last_file().get("code") == "005930", str(read_last_file()))
at_file = AppTest.from_file("app.py", default_timeout=300).run()
check("맨 주소(파일): 예외 없음", not at_file.exception, exc_msgs(at_file))
check("맨 주소(파일): 마지막 종목 삼성전자 복원",
      at_file.session_state.get("selected_query") == "삼성전자" and not auto_caps(at_file),
      f"{at_file.session_state.get('selected_query')} / caps={auto_caps(at_file)}")
check("맨 주소(파일): 차트 지표 = 삼성전자 (005930)",
      "삼성전자 (005930)" in metric_labels(at_file), metric_labels(at_file)[:3])

# 2-9) 지수 ?q=kospi (소문자) → 코스피 지수로 복원, ?q는 대문자로 정규화
reset_last_stock(clear_memory=True, remove_file=True)
at_idx = AppTest.from_file("app.py", default_timeout=300)
at_idx.query_params["q"] = "kospi"
at_idx.run()
check("지수 ?q=kospi: 예외 없음", not at_idx.exception, exc_msgs(at_idx))
check("지수 ?q=kospi: 선택 종목 = 코스피 지수",
      at_idx.session_state.get("selected_query") == "코스피 지수" and not auto_caps(at_idx),
      at_idx.session_state.get("selected_query"))
check("지수 ?q=kospi: 차트 지표 = 코스피 지수 (KOSPI)",
      "코스피 지수 (KOSPI)" in metric_labels(at_idx), metric_labels(at_idx)[:3])
check("지수 ?q=kospi → ?q=KOSPI 정규화", at_idx.query_params.get("q") == "KOSPI",
      dict(at_idx.query_params))

# 2-10) 잘못된 ?q 값 + 저장 없음 → 기존 자동 선정 폴백
reset_last_stock(clear_memory=True, remove_file=True)
at_bad = AppTest.from_file("app.py", default_timeout=300)
at_bad.query_params["q"] = "잘못된값"
at_bad.run()
check("잘못된 ?q: 예외 없음", not at_bad.exception, exc_msgs(at_bad))
check("잘못된 ?q: 기존 최저 위치 종목 자동 선정으로 폴백", bool(auto_caps(at_bad)), at_bad.caption[:2])
auto_bad = at_bad.session_state.get("auto_pick") or {}
check("잘못된 ?q → 자동 선정 종목 코드로 ?q 덮어씀",
      bool(auto_bad.get("코드")) and at_bad.query_params.get("q") == auto_bad.get("코드"),
      f"{auto_bad.get('코드')} / {dict(at_bad.query_params)}")

# 2-11) 스캐너 탭 '선택 종목 차트 열기' → 그 종목 차트가 열리고 ?q 갱신
at_scan = AppTest.from_file("app.py", default_timeout=300)
at_scan.session_state["selected_query"] = "신세계"
at_scan.session_state["active_tab"] = TAB_SCAN
at_scan.session_state["scan_results"] = pd.DataFrame([
    {"종목명": "삼성전자", "코드": "005930", "시장": "KOSPI", "현재가": 70000, "등락률(%)": 0.5,
     "무릎(파랑)": 80000, "무릎 대비(%)": -12.5, "영업이익(억)": 30000, "PER": 12.0, "ROE(%)": 9.0,
     "실적연도": "2025", "현재 구간": "발목", "1년 고점 위치": "무릎 이상", "고점 대비(%)": -20.0},
])
at_scan.session_state["scan_total"] = 100
at_scan.run()
check("스캐너 탭 실행 예외 없음", not at_scan.exception, exc_msgs(at_scan))
scan_btn = [b for b in at_scan.button if b.label == "선택 종목 차트 열기"]
check("스캐너 탭 '선택 종목 차트 열기' 버튼", len(scan_btn) == 1, [b.label for b in at_scan.button])
if scan_btn:
    scan_btn[0].click()
    at_scan.run()
    check("스캐너→차트 클릭 예외 없음", not at_scan.exception, exc_msgs(at_scan))
    check("스캐너→차트: active_tab = 차트", at_scan.session_state.get("active_tab") == TAB_CHART,
          str(at_scan.session_state.get("active_tab")))
    check("스캐너→차트: selected_query = 삼성전자",
          at_scan.session_state.get("selected_query") == "삼성전자")
    check("스캐너→차트: ?q=005930", at_scan.query_params.get("q") == "005930",
          dict(at_scan.query_params))
    check("스캐너→차트: 차트 지표 = 삼성전자 (005930)",
          "삼성전자 (005930)" in metric_labels(at_scan), metric_labels(at_scan)[:3])

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
