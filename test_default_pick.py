"""초기 화면 자동 종목 선정(코스피 최저 위치) 검증.

1) 순수 함수 단위 테스트: is_common_stock_name / lowest_position_stock / stock_position
2) 실제 네트워크 실행: get_lowest_kospi_stock()이 고른 종목과 소요 시간,
   코스피 상위 일반 종목 전체를 다시 계산해 정말 최저 괴리율인지 대조
3) Streamlit AppTest: 앱 첫 화면이 자동 선정 종목으로 열리고 캡션에 근거가 보이는지

Streamlit 세션 없이도 돌도록 app.py에서 함수 정의 구간만 잘라 캐시 데코레이터를
통과시키는 스텁(st)을 쓴다.

실행: python3 test_default_pick.py
"""
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import requests
from streamlit.testing.v1 import AppTest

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

# 자동 선정 로직
pick_src = src[
    src.index("# ── 초기 화면 기본 종목"):src.index('if "selected_query" not in st.session_state')
]
exec(pick_src, ns)

is_common_stock_name = ns["is_common_stock_name"]
stock_position = ns["stock_position"]
lowest_position_stock = ns["lowest_position_stock"]
get_lowest_kospi_stock = ns["get_lowest_kospi_stock"]
fetch_top_kospi_common_stocks = ns["fetch_top_kospi_common_stocks"]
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
stocks = fetch_top_kospi_common_stocks(2)
print(f"\n코스피 상위 일반 종목 {len(stocks)}개 (ETF·ETN·스팩·우선주 제외)")
check("코스피 상위 일반 종목 80개 이상", len(stocks) >= 80, len(stocks))
check("ETF 'KODEX 200' 미포함", all("KODEX" not in n for _, n, _ in stocks))
check("우선주 '삼성전자우' 미포함", all(n != "삼성전자우" for _, n, _ in stocks))

t0 = time.perf_counter()
pick = get_lowest_kospi_stock()
elapsed = time.perf_counter() - t0
check("get_lowest_kospi_stock 결과 있음", bool(pick), pick)
print(f"선정: {pick}")
print(f"소요: {elapsed:.2f}초 ({len(stocks)}종목, {ns['LOWEST_SCAN_WORKERS']}스레드)")
check("소요 시간 5초 이내", elapsed < 5.0, f"{elapsed:.2f}초")
check("선정 결과 필수 키", pick and all(k in pick for k in ["종목명", "코드", "현재가", "무릎", "무릎 대비(%)"]))

# 전체를 다시 계산해 '정말 최저'인지 대조
t1 = time.perf_counter()
all_pos = [stock_position(c, n, m) for c, n, m in stocks]
all_pos = [r for r in all_pos if r]
elapsed_all = time.perf_counter() - t1
lowest = min(all_pos, key=lambda r: r["_gap"])
print(f"전체 재계산 {len(all_pos)}종목 최저: {lowest['종목명']} {lowest['무릎 대비(%)']:+.1f}% "
      f"(계산 {elapsed_all:.2f}초, 순차)")
check("선정 종목 = 전체 최저 괴리율 종목", pick and pick["코드"] == lowest["코드"],
      f"pick={pick and pick['종목명']}, lowest={lowest['종목명']}")
below = [r for r in all_pos if r["_gap"] <= 0]
print(f"무릎 아래 종목 {len(below)}개 / 계산 성공 {len(all_pos)}개")
if below:
    check("무릎 아래가 있으면 선정 종목도 무릎 아래", pick["무릎 대비(%)"] <= 0, pick["무릎 대비(%)"])

# 빠른 계산(light)의 무릎 값이 스캐너·차트의 전체 계산과 같은지
if pick:
    raw = ns["fetch_ohlcv"](pick["코드"], "day", 4)
    knee_full = float(ns["compute_indicators"](raw, "day").iloc[-1]["무릎(파랑)"])
    check("light 계산 무릎 = 전체 계산 무릎", abs(knee_full - pick["무릎"]) < 1.0,
          f"full={knee_full:.1f}, pick={pick['무릎']}")

# ── 3. Streamlit 앱 첫 화면 ────────────────────────────────────────────
t2 = time.perf_counter()
at = AppTest.from_file("app.py", default_timeout=300).run()
app_elapsed = time.perf_counter() - t2
check("앱 실행 예외 없음", not at.exception, [e.value for e in at.exception])
metrics = {m.label: m.value for m in at.metric}
print(f"앱 첫 화면 지표: {metrics} (실행 {app_elapsed:.2f}초)")
check("앱 첫 화면 = 자동 선정 종목", pick and any(pick["종목명"] in k for k in metrics), list(metrics))
caps = [c.value for c in at.caption]
check("자동 선정 캡션 표시", any(c.startswith("초기 종목:") for c in caps), caps[:3])
check("스캐너 탭 존재", len(at.tabs) == 2, len(at.tabs))

# 사이드바에서 종목을 바꾸면 캡션이 사라지는지
at.text_input[0].set_value("삼성전자").run()
check("종목 변경 후 예외 없음", not at.exception, [e.value for e in at.exception])
caps2 = [c.value for c in at.caption]
check("종목 변경 후 자동 선정 캡션 사라짐", not any(c.startswith("초기 종목:") for c in caps2))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
