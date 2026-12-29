"""초기 화면 자동 종목 선정(코스피 흑자 기업 중 최저 위치) 검증.

1) 순수 함수 단위 테스트: is_common_stock_name / lowest_position_stock /
   pick_lowest_profitable(흑자 필터·배치·fallback) / stock_position
2) 실제 네트워크 실행: get_lowest_market_stock("ALL")이 고른 종목과 소요 시간,
   선정 종목이 흑자이고 그보다 낮은 위치 종목은 모두 적자(또는 재무 없음)인지 대조
3) Streamlit AppTest: 앱 첫 화면이 자동 선정 종목으로 열리고 캡션에 근거가 보이는지

Streamlit 세션 없이도 돌도록 app.py에서 함수 정의 구간만 잘라 캐시 데코레이터를
통과시키는 스텁(st)을 쓴다.

실행: python3 test_default_pick.py
"""
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import requests
from streamlit.testing.v1 import AppTest

# 다른 테스트가 남긴 '마지막 보던 종목' 런타임 파일과 격리해, 저장된 종목이 없는
# 첫 화면(=최저 위치 종목 자동 선정)을 검증한다.
os.environ["STOCK_POSITION_LAST_STOCK_FILE"] = os.path.join(
    tempfile.mkdtemp(prefix="stock_last_stock_isolated_"), "last_stock.json"
)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


class _FakeSt:
    """Streamlit 밖에서 app.py의 캐시 함수 몸통만 실행하기 위한 스텁."""

    def cache_data(self, *args, **kwargs):
        return lambda f: f


# ── app.py의 필요한 구간만 실행 ─────────────────────────────────────────
src = open("app.py", encoding="utf-8").read()
ns = {
    "np": np, "pd": pd, "re": __import__("re"), "requests": requests,
    "datetime": datetime, "timedelta": timedelta,
    "ThreadPoolExecutor": ThreadPoolExecutor, "as_completed": as_completed,
    "threading": threading,
    "st": _FakeSt(),
}

# 상수(BAND_Z, 기준선 계수, 기간 정의 등)
const_src = src[src.index('HEADERS = {"User-Agent"'):src.index("def is_index")]
exec(const_src, ns)

# 네이버 데이터 조회 + 지표 계산 + 시총 순위
net_src = src[src.index("@st.cache_data(ttl=600)\ndef fetch_ohlcv"):src.index("# ── 연간 실적·밸류에이션")]
exec(net_src, ns)

# 연간 실적 파싱(_to_num)부터 3시나리오 계산·자동 선정 로직까지
pick_src = src[
    src.index("def _to_num"):src.index('if "selected_query" not in st.session_state')
]
exec(pick_src, ns)

# const_src는 is_index 직전까지라 함수 정의는 직접 보충한다(앱 본문과 동일 규칙).
ns["is_index"] = lambda code: (code or "").upper() in ("KOSPI", "KOSDAQ")

is_common_stock_name = ns["is_common_stock_name"]
stock_position = ns["stock_position"]
lowest_position_stock = ns["lowest_position_stock"]
all_stock_positions = ns["all_stock_positions"]
fetch_latest_annual_op = ns["fetch_latest_annual_op"]
pick_lowest_profitable = ns["pick_lowest_profitable"]
get_lowest_market_stock = ns["get_lowest_market_stock"]
get_lowest_kospi_stock = ns["get_lowest_kospi_stock"]   # 호환 별칭
fetch_top_common_stocks = ns["fetch_top_common_stocks"]
LOWEST_SCAN_COUNT = ns["LOWEST_SCAN_COUNT"]
DEFAULT_STOCK = ns["DEFAULT_STOCK"]

# ── 1. 순수 함수 ────────────────────────────────────────────────────────
check("일반 종목 '삼성전자' 통과", is_common_stock_name("삼성전자"))
check("우선주 '삼성전자우' 제외", not is_common_stock_name("삼성전자우"))
check("우선주 '현대차2우B' 제외", not is_common_stock_name("현대차2우B"))
check("스팩 '하나스팩1호' 제외", not is_common_stock_name("하나스팩1호"))
check("빈 이름 제외", not is_common_stock_name(""))

fake = [
    {"종목명": "A", "코드": "000001", "시장": "KOSPI", "현재가": 1000, "무릎": 1000,
     "무릎 대비(%)": -20.0, "_gap": -20.0},
    {"종목명": "B", "코드": "000002", "시장": "KOSPI", "현재가": 1000, "무릎": 1000,
     "무릎 대비(%)": -35.0, "_gap": -35.0},
    {"종목명": "C", "코드": "000003", "시장": "KOSPI", "현재가": 1000, "무릎": 1000,
     "무릎 대비(%)": +5.0, "_gap": 5.0},
]


def _fake_position(stocks, max_workers=16):
    """stock_position을 페이크로 바꿔 lowest_position_stock의 선택·예외 처리를 본다."""
    orig = ns["stock_position"]
    table = {"000001": fake[0], "000002": fake[1], "000003": fake[2]}

    def fake_pos(code, name, market="KOSPI"):
        if code == "000009":
            raise RuntimeError("boom")
        if code == "000008":
            return None
        return table.get(code)

    ns["stock_position"] = fake_pos
    try:
        return lowest_position_stock(
            [("000001", "A", "KOSPI"), ("000002", "B", "KOSPI"),
             ("000003", "C", "KOSPI"), ("000009", "X", "KOSPI"), ("000008", "Y", "KOSPI")],
            max_workers,
        )
    finally:
        ns["stock_position"] = orig


best = _fake_position(None)
check("lowest_position_stock: 가장 낮은 괴리율(-35%) 선택", best and best["종목명"] == "B", best)
check("lowest_position_stock: 빈 목록은 None", lowest_position_stock([]) is None)
check("stock_position: 실패·데이터부족 종목은 걸러짐", best is not None)
check("기본 종목은 '신세계'", DEFAULT_STOCK == "신세계")

# ── 흑자 필터(pick_lowest_profitable) 단위 테스트 ────────────────────────
def _pos(code, name, gap):
    return {"종목명": name, "코드": code, "시장": "KOSPI", "현재가": 1000, "무릎": 1000,
            "무릎 대비(%)": gap, "_gap": gap}


def _fake_profit_pick(positions, ops, batch_size=5):
    """fetch_latest_annual_op을 페이크로 바꿔 흑자 필터 선택을 본다."""
    orig = ns["fetch_latest_annual_op"]

    def fake(code):
        v = ops.get(code, float("nan"))
        if v == "boom":
            raise RuntimeError("boom")
        return v

    ns["fetch_latest_annual_op"] = fake
    try:
        return pick_lowest_profitable(positions, batch_size)
    finally:
        ns["fetch_latest_annual_op"] = orig


cands = [_pos("000001", "A", -40.0), _pos("000002", "B", -35.0),
         _pos("000003", "C", -30.0), _pos("000004", "D", -10.0)]
p = _fake_profit_pick(cands, {"000001": -500.0, "000002": 1200.0, "000003": 300.0, "000004": 900.0})
check("흑자 필터: 1위 적자·2위 흑자면 2위 선택", p and p["코드"] == "000002", p)
check("흑자 필터: 선정 종목에 영업이익·흑자 표시", p and p["흑자"] is True and p["영업이익(억)"] == 1200, p)
p = _fake_profit_pick(cands, {"000001": -500.0, "000002": -1.0, "000003": 300.0})
check("흑자 필터: 배치(2개) 넘어 3위 흑자 선택", p and p["코드"] == "000003", p)
p = _fake_profit_pick(cands, {"000001": float("nan"), "000002": "boom", "000003": 50.0})
check("흑자 필터: 조회 실패·데이터 없음은 건너뜀", p and p["코드"] == "000003", p)
p = _fake_profit_pick(cands, {"000001": -1.0, "000002": -2.0, "000003": -3.0, "000004": -4.0})
check("흑자 필터: 전부 적자면 None", p is None, p)
p = _fake_profit_pick(cands, {})
check("흑자 필터: 재무 전부 실패면 None", p is None, p)
check("흑자 필터: 빈 목록은 None", pick_lowest_profitable([]) is None)
p = _fake_profit_pick(cands, {"000001": 0.0, "000002": 10.0})
check("흑자 필터: 영업이익 0은 적자 취급", p and p["코드"] == "000002", p)

# get_lowest_market_stock: 흑자 없음/위치 계산 실패 시 fallback + 코스피·코스닥 합산
_orig_positions = ns["all_stock_positions"]
_orig_top = ns["fetch_top_common_stocks"]
_orig_op = ns["fetch_latest_annual_op"]
_called = {}


def _fake_top(market="ALL", pages=2):
    _called["market"] = market
    return [("000001", "A", "KOSPI"), ("000002", "B", "KOSDAQ")]


ns["fetch_top_common_stocks"] = _fake_top
ns["all_stock_positions"] = lambda stocks, max_workers=32: [
    _pos("000001", "A", -40.0), _pos("000002", "B", -20.0)
]
ns["fetch_latest_annual_op"] = lambda code: -10.0
r = get_lowest_market_stock()
check("흑자 없음 → 흑자 필터 없이 최저 종목", r and r["코드"] == "000001" and r["흑자"] is False, r)
check("기본 조회 시장 = ALL(코스피+코스닥)", _called.get("market") == "ALL", _called)
ns["fetch_latest_annual_op"] = lambda code: 100.0
r = get_lowest_market_stock()
check("흑자 있으면 흑자 종목 표시", r and r["흑자"] is True and r["영업이익(억)"] == 100, r)
ns["all_stock_positions"] = lambda stocks, max_workers=32: []
r = get_lowest_market_stock()
check("위치 계산 전부 실패 → None(기본 종목)", r is None, r)
ns["all_stock_positions"] = _orig_positions
ns["fetch_top_common_stocks"] = _orig_top
ns["fetch_latest_annual_op"] = _orig_op

# 네트워크 실패 시 기본값으로 안전하게 되돌리는지
_orig_rank = ns["_fetch_market_rank"]

def _boom(*args, **kwargs):
    raise RuntimeError("network down")

ns["_fetch_market_rank"] = _boom
try:
    check("조회 실패 시 None(기본 종목 사용)", get_lowest_kospi_stock() is None)
finally:
    ns["_fetch_market_rank"] = _orig_rank

# ── 2. 실제 네트워크 실행 ───────────────────────────────────────────────
stocks = fetch_top_common_stocks("ALL", 2)
ksp = [s for s in stocks if s[2] == "KOSPI"]
ksd = [s for s in stocks if s[2] == "KOSDAQ"]
print(f"\n코스피·코스닥 상위 일반 종목 {len(stocks)}개 (코스피 {len(ksp)} · 코스닥 {len(ksd)}, ETF·ETN·스팩·우선주 제외)")
check("코스피 상위 일반 종목 80개 이상", len(ksp) >= 80, len(ksp))
check("코스닥 상위 일반 종목 80개 이상", len(ksd) >= 80, len(ksd))
check("조회 범위 = LOWEST_SCAN_COUNT 근사", len(stocks) >= 160, len(stocks))
check("ETF 'KODEX 200' 미포함", all("KODEX" not in n for _, n, _ in stocks))
check("우선주 '삼성전자우' 미포함", all(n != "삼성전자우" for _, n, _ in stocks))

t0 = time.perf_counter()
pick = get_lowest_market_stock("ALL")
elapsed = time.perf_counter() - t0
check("get_lowest_market_stock 결과 있음", bool(pick), pick)
print(f"선정: {pick}")
print(f"소요: {elapsed:.2f}초 ({len(stocks)}종목, {ns['LOWEST_SCAN_WORKERS']}스레드)")
check("소요 시간 8초 이내", elapsed < 8.0, f"{elapsed:.2f}초")
check("선정 결과 필수 키", pick and all(k in pick for k in ["종목명", "코드", "현재가", "무릎", "무릎 대비(%)"]))
check("선정 종목은 흑자 표시", pick and pick.get("흑자") is True, pick and pick.get("흑자"))

# 전체 위치를 다시 계산해 '흑자 기업 중 정말 최저'인지 대조
t1 = time.perf_counter()
all_pos = all_stock_positions(stocks)
elapsed_all = time.perf_counter() - t1
lowest = min(all_pos, key=lambda r: r["_gap"])
print(f"전체 재계산 {len(all_pos)}종목 최저: {lowest['종목명']} {lowest['무릎 대비(%)']:+.1f}% "
      f"(계산 {elapsed_all:.2f}초, 병렬)")
mine = [r for r in all_pos if r["코드"] == pick["코드"]]
check("선정 종목이 코스피·코스닥 상위 일반 종목 안에 있음", bool(mine), pick["코드"])
check("선정 종목 시장 표기", pick.get("시장") in ("KOSPI", "KOSDAQ"), pick.get("시장"))
if mine:
    check("선정 괴리율 재계산 일치", abs(mine[0]["_gap"] - pick["_gap"]) < 0.15,
          f'{mine[0]["_gap"]:+.2f} vs {pick["_gap"]:+.2f}')

op_pick = fetch_latest_annual_op(pick["코드"])
print(f"선정 종목 최근 연간 영업이익: {op_pick:,.0f}억원 ({pick.get('실적연도', '-')})")
check("선정 종목 최근 연간 영업이익 > 0", pd.notna(op_pick) and op_pick > 0, op_pick)

# 선정 종목보다 무릎 대비 낮은 종목은 모두 적자(또는 재무 조회 실패)여야 한다.
lower = [r for r in all_pos if r["_gap"] < pick["_gap"] - 0.05]
with ThreadPoolExecutor(max_workers=8) as ex:
    lower_ops = list(ex.map(lambda r: (r, fetch_latest_annual_op(r["코드"])), lower))
lower_profit = [(r, op) for r, op in lower_ops if pd.notna(op) and op > 0]
print(f"선정보다 낮은 위치 종목 {len(lower)}개 중 흑자 {len(lower_profit)}개")
check("더 낮은 위치에 흑자 기업 없음", not lower_profit,
      [(r["종목명"], round(op)) for r, op in lower_profit])
below = [r for r in all_pos if r["_gap"] <= 0]
print(f"무릎 아래 종목 {len(below)}개 / 계산 성공 {len(all_pos)}개")

# 빠른 계산(light)의 무릎 값이 스캐너·차트의 전체 계산과 같은지
if pick:
    raw = ns["fetch_ohlcv"](pick["코드"], "day", 4)
    knee_full = float(ns["compute_indicators"](raw, "day").iloc[-1]["무릎(파랑)"])
    check("light 계산 무릎 = 전체 계산 무릎", abs(knee_full - pick["무릎"]) < 1.0,
          f"full={knee_full:.1f}, pick={pick['무릎']}")

# ── 3. Streamlit 앱 첫 화면 ────────────────────────────────────────────
t2 = time.perf_counter()
# 이 AppTest 세션도 저장된 마지막 종목이 없는 첫 접속이어야 한다(공용 메모리 캐시 비움).
import streamlit as _st
_st.cache_resource.clear()
at = AppTest.from_file("app.py", default_timeout=300).run()
app_elapsed = time.perf_counter() - t2
check("앱 실행 예외 없음", not at.exception, [e.value for e in at.exception])
metrics = {m.label: m.value for m in at.metric}
print(f"앱 첫 화면 지표: {metrics} (실행 {app_elapsed:.2f}초)")
check("앱 첫 화면 = 자동 선정 종목", pick and any(pick["종목명"] in k for k in metrics), list(metrics))
caps = [c.value for c in at.caption]
check("자동 선정 캡션 표시", any(c.startswith("초기 종목:") for c in caps), caps[:3])
check("캡션에 코스피·코스닥 표시",
      any(c.startswith("초기 종목:") and "코스피·코스닥" in c for c in caps),
      [c for c in caps if c.startswith("초기 종목:")][:1])
check("캡션에 흑자 기업 기준 표시",
      any(c.startswith("초기 종목:") and "흑자" in c for c in caps),
      [c for c in caps if c.startswith("초기 종목:")][:1])
check("캡션에 영업이익 표시",
      any(c.startswith("초기 종목:") and "영업이익" in c for c in caps),
      [c for c in caps if c.startswith("초기 종목:")][:1])
# 상단 탭 바는 st.radio(key="active_tab")로 그린다(선택 종목 차트 열기 → 차트 탭 이동)
tab_radio = [r for r in at.radio if r.key == "active_tab"]
tab_labels = list(tab_radio[0].options) if tab_radio else []
check("스캐너 탭 존재", len(tab_radio) == 1 and "🔍 무릎 아래 종목 스캐너" in tab_labels, tab_labels)

# 사이드바에서 종목을 바꾸면 캡션이 사라지는지
next(t for t in at.text_input if t.label == "종목명·종목코드·지수").set_value("삼성전자").run()
check("종목 변경 후 예외 없음", not at.exception, [e.value for e in at.exception])
caps2 = [c.value for c in at.caption]
check("종목 변경 후 자동 선정 캡션 사라짐", not any(c.startswith("초기 종목:") for c in caps2))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
