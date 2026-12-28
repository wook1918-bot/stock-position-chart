"""차트 가로 전체보기 기능 검증.

1) 헬퍼 함수 단위 테스트(app.py에서 함수 정의 구간만 추출해 실행)
   - prepare_chart_view: 빈 입력·검색 실패·데이터 부족·정상(기간별 봉 수) 경로
   - summarize_chart_position: 현재가·등락률·위치 구간·행동 구간 계산
   - build_position_chart: 일반/전체보기(compact) 높이·확대 설정은 달라도
     트레이스·데이터는 같은 공통 경로를 쓰는지
2) Streamlit AppTest 통합 테스트
   - 차트 탭의 '⛶ 가로 전체보기' 버튼, 다른 탭에는 없음
   - 버튼 클릭 → chart_fullscreen=True 전용 모드: 탭/사이드바/검색폼/요약카드/
     단계별 가격표·연간 실적 표/설명 캡션 숨김, 종목명·현재가 요약 + 닫기 버튼 +
     가로 회전 안내 + zoom/modebar 켜진 차트 1개
   - '↩️ 기본 화면으로' → chart_fullscreen=False, 기존 선택 종목·탭·조회 설정
     (봉 구분·조회 기간·로그/확대 설정) 복원
   - 전체보기 플래그를 직접 켠 채 다른 탭 상태로 진입해도 차트 전용 화면만 그리는지

실행: python3 test_chart_fullscreen.py
"""
import json
import re
import sys
import threading

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


TAB_CHART = "📈 종목·지수 차트"
TAB_BUY = "✅ 매수 구간 종목 스캐너"
TAB_SCAN = "🔍 무릎 아래 종목 스캐너"
TAB_DEEKELLY = "📝 댕기왕자 무릎 아래 종목"
FULLSCREEN_DESKTOP_HEIGHT = 740
FULLSCREEN_MOBILE_HEIGHT = 320


# ── 0. app.py의 헬퍼 함수 구간만 추출 ────────────────────────────────────
src = open("app.py", encoding="utf-8").read()


def extract_def(name: str) -> str:
    m = re.search(rf"(?m)^def {re.escape(name)}\(", src)
    assert m, f"app.py에서 def {name} 을 찾지 못했습니다"
    rest = src[m.end():]
    nxt = re.search(r"(?m)^(?:def |@st\.|if |# ──|active_tab =)", rest)
    return src[m.start(): m.end() + nxt.start()] if nxt else src[m.start():]


class _FakeSt:
    def cache_data(self, *args, **kwargs):
        return lambda f: f


ns = {
    "np": np, "pd": pd, "re": re, "go": go, "make_subplots": make_subplots,
    "threading": threading, "st": _FakeSt(),
}
const_src = src[src.index('HEADERS = {"User-Agent"'):src.index("def is_index")]
exec(const_src, ns)
action_src = src[src.index("ACTION_GUIDE = ["):src.index("def classify_action")]
exec(action_src, ns)
for _fn in [
    "is_index", "pick_x_ticks", "fmt_price", "describe_price_zone", "classify_action",
    "knee_confirmed_cross", "support_break_markers",
    "prepare_chart_view", "summarize_chart_position", "build_position_chart",
]:
    exec(extract_def(_fn), ns)

prepare_chart_view = ns["prepare_chart_view"]
summarize_chart_position = ns["summarize_chart_position"]
build_position_chart = ns["build_position_chart"]


def make_view(n: int = 120) -> pd.DataFrame:
    """지표 계산이 끝난 차트 표시 구간처럼 보이는 합성 DataFrame."""
    idx = pd.bdate_range("2025-01-02", periods=n)
    dates = [d.strftime("%Y-%m-%d") for d in idx]
    t = np.arange(n)
    close = 10000 + 600 * np.sin(t / 12.0) + 80 * np.cos(t / 5.0)
    open_ = close - 40 * np.sin(t / 7.0)
    high = np.maximum(open_, close) + 120
    low = np.minimum(open_, close) - 120
    df = pd.DataFrame({
        "date": [d.strftime("%Y%m%d") for d in idx],
        "date_str": dates,
        "open": open_, "high": high, "low": low, "close": close,
        "volume": 100000 + 5000 * (t % 17),
        "slow_k": 40 + 20 * np.sin(t / 6.0),
        "slow_d": 45 + 18 * np.sin(t / 8.0),
        "기준선": np.full(n, 10000.0),
        "변동성": np.full(n, 0.5),
    })
    bands = {
        "바닥(빨강)": 8000.0, "발목(보라)": 9000.0, "무릎(파랑)": 10000.0,
        "허벅지(주황)": 11000.0, "허리(검정)": 12000.0,
        "어깨(초록)": 13000.0, "상투(빨강)": 14000.0,
    }
    for k, v in bands.items():
        df[k] = np.full(n, v, dtype=float)
    return df


# ── 1. prepare_chart_view ────────────────────────────────────────────────
d0, k0, m0 = prepare_chart_view("   ", "day", "1년")
check("prepare_chart_view: 빈 입력은 empty", d0 is None and k0 == "empty", (k0, m0))

orig_search, orig_ohlcv, orig_ind = ns.get("search_stock"), ns.get("fetch_ohlcv"), ns.get("compute_indicators")
try:
    ns["search_stock"] = lambda q: (None, None)
    d1, k1, m1 = prepare_chart_view("없는종목", "day", "1년")
    check("prepare_chart_view: 검색 실패는 error",
          d1 is None and k1 == "error" and "없는종목" in m1, (k1, m1))

    ns["search_stock"] = lambda q: ("005930", "삼성전자")
    ns["fetch_ohlcv"] = lambda code, tf, years=8: pd.DataFrame()
    d2, k2, m2 = prepare_chart_view("삼성전자", "day", "1년")
    check("prepare_chart_view: 데이터 부족은 warning",
          d2 is None and k2 == "warning" and "삼성전자" in m2, (k2, m2))

    full = make_view(300)
    # compute_indicators는 timeframe과 무관하게 밴드 계산 결과만 돌려준다고 가정(경로 검증용)
    ns["fetch_ohlcv"] = lambda code, tf, years=8: full
    ns["compute_indicators"] = lambda raw, tf: raw
    d3, k3, m3 = prepare_chart_view("삼성전자", "day", "1년")
    check("prepare_chart_view: 정상 조회 결과·250봉(일봉 1년)",
          d3 is not None and k3 is None and d3["code"] == "005930"
          and d3["name"] == "삼성전자" and d3["idx_flag"] is False
          and len(d3["view"]) == 250 and d3["bars"] == 250,
          (k3, None if d3 is None else len(d3["view"])))
    d4, _, _ = prepare_chart_view("삼성전자", "week", "2년")
    check("prepare_chart_view: 주봉 2년은 104봉", d4 is not None and len(d4["view"]) == 104,
          None if d4 is None else len(d4["view"]))

    ns["search_stock"] = lambda q: ("KOSPI", "코스피 지수")
    d5, _, _ = prepare_chart_view("코스피", "day", "1년")
    check("prepare_chart_view: 지수는 idx_flag=True", d5 is not None and d5["idx_flag"] is True)
finally:
    for _k, _v in (("search_stock", orig_search), ("fetch_ohlcv", orig_ohlcv),
                   ("compute_indicators", orig_ind)):
        if _v is not None:
            ns[_k] = _v
        else:
            ns.pop(_k, None)


# ── 2. summarize_chart_position ──────────────────────────────────────────
view = make_view(120)
pos = summarize_chart_position(view, False)
last = view.iloc[-1]
prev = view.iloc[-2]
manual_chg = (last["close"] - prev["close"]) / prev["close"] * 100.0
check("summarize: 현재가 = 마지막 종가", abs(pos["cur_p"] - last["close"]) < 1e-9)
check("summarize: 등락률 계산 일치", abs(pos["chg"] - manual_chg) < 1e-9)
check("summarize: last/prev 행이 마지막 두 봉", pos["last"]["date_str"] == last["date_str"]
      and pos["prev"]["date_str"] == prev["date_str"])
expected_zone = ns["describe_price_zone"](pos["cur_p"], last)
_above = [
    (b.split("(")[0], float(last[b]))
    for b, _, _, _, _ in ns["BAND_Z"]
    if pd.notna(last[b]) and pos["cur_p"] < float(last[b])
]
if _above:
    expected_zone = f"{expected_zone} ({_above[0][0]} 대비 {(pos['cur_p'] / _above[0][1] - 1.0) * 100.0:+.1f}%)"
check("summarize: 위치 구간 문자열", pos["zone"] == expected_zone, (pos["zone"], expected_zone))
check("summarize: 행동 구간 = classify_action",
      (pos["action"], pos["action_desc"]) == tuple(ns["classify_action"](pos["cur_p"], last)[1:]))


# ── 3. build_position_chart: 일반/전체보기 공통 경로 ────────────────────────
fig_norm = build_position_chart(view, False, pos["cur_p"], "day", False, True, height=680)
fig_fs = build_position_chart(view, False, pos["cur_p"], "day", True, True,
                              height=FULLSCREEN_MOBILE_HEIGHT, compact=True)
check("build: 일반 차트 높이 680", fig_norm.layout.height == 680)
check("build: 전체보기 높이 지정값", fig_fs.layout.height == FULLSCREEN_MOBILE_HEIGHT)
check("build: 일반은 고정(fixedrange) + zoom 꺼짐",
      fig_norm.layout.dragmode is False
      and bool(fig_norm.layout.xaxis.fixedrange) is True
      and bool(fig_norm.layout.yaxis.fixedrange) is True)
check("build: 전체보기는 zoom 켜짐 + fixedrange 해제",
      fig_fs.layout.dragmode == "zoom"
      and not fig_fs.layout.xaxis.fixedrange
      and not fig_fs.layout.yaxis.fixedrange)
names_norm = [t.name for t in fig_norm.data]
names_fs = [t.name for t in fig_fs.data]
check("build: 전체보기와 일반 차트 트레이스 구성 동일", names_norm == names_fs,
      (len(names_norm), len(names_fs)))
check("build: 전체보기 트레이스 개수 > 10", len(fig_fs.data) > 10, len(fig_fs.data))
check("build: 연속 트레이스(주가·밴드 등) x축 데이터 길이 = 표시 봉 수",
      max(len(t.x) for t in fig_fs.data if t.x is not None) == len(view)
      and len(fig_fs.data[names_fs.index("주가")].x) == len(view))
check("build: 데이터 값 그대로(캔들 close 일치)",
      list(fig_fs.data[names_fs.index("주가")].close) == list(view["close"]))
fs_area = next((t for t in fig_fs.data if t.name == "매수 구간"), None)
norm_area = next((t for t in fig_norm.data if t.name == "매수 구간"), None)
check("build: 전체보기 컴팩트는 음영 범례 숨김(트레이스 수는 유지)",
      fs_area is not None and norm_area is not None
      and getattr(fs_area, "showlegend", None) is False
      and getattr(norm_area, "showlegend", True) is not False)
check("build: 로그 스케일 y축 type=log", fig_fs.layout.yaxis.type == "log")
check("build: X축 눈금 7개 이하(카테고리)", fig_fs.layout.xaxis.type == "category"
      and len(fig_fs.layout.xaxis.tickvals) <= 7)


# ── 4. AppTest: 일반 화면 → 전체보기 → 기본 화면 복귀 ──────────────────────
def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def radio_by_key(at, key):
    return next((r for r in at.radio if r.key == key), None)


def button_by_key(at, key):
    return next((b for b in at.button if b.key == key), None)


def plotly_el(at):
    els = at.get("plotly_chart")
    return els[0] if els else None


at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 첫 실행 예외 없음", not at.exception, exc_msgs(at))
check("일반 화면: 전체보기 전 chart_fullscreen 없음/False",
      not at.session_state.get("chart_fullscreen", False))

# 선택 종목·조회 설정을 정해 둔다
sidebar_q = at.sidebar.text_input
check("일반 화면: 사이드바 종목 입력 상자(key=selected_query)",
      len(sidebar_q) == 1 and sidebar_q[0].key == "selected_query")
sidebar_q[0].set_value("삼성전자")
at.run()
check("삼성전자 조회 예외 없음", not at.exception, exc_msgs(at))

enter_btn = button_by_key(at, "chart_fs_enter")
check("차트 탭에 '⛶ 가로 전체보기' 버튼 존재",
      enter_btn is not None and enter_btn.label == "⛶ 가로 전체보기",
      [(b.key, b.label) for b in at.button])
check("일반 화면: 상단 타이틀·탭 바·사이드바 표시",
      len(at.title) == 1 and radio_by_key(at, "active_tab") is not None
      and len(at.sidebar.text_input) == 1)
check("일반 화면: 요약 카드·단계별 가격표·설명 캡션 표시",
      len(at.metric) >= 4 and len(at.dataframe) >= 1 and len(at.caption) >= 1)

tf_radio = radio_by_key(at, "tf_label")
per_radio = radio_by_key(at, "chart_period")
check("일반 화면: 봉 구분(key=tf_label)·조회 기간(key=chart_period) 라디오",
      tf_radio is not None and per_radio is not None,
      [(r.key, r.label) for r in at.radio])
tf_radio.set_value("주봉")
at.run()
radio_by_key(at, "chart_period").set_value("2년")
at.run()
check("주봉·2년 설정 후 예외 없음", not at.exception, exc_msgs(at))
check("주봉·2년 설정 반영", at.session_state["tf_label"] == "주봉"
      and at.session_state["chart_period"] == "2년")

# 전체보기 진입
button_by_key(at, "chart_fs_enter").click()
at.run()
check("전체보기 진입 예외 없음", not at.exception, exc_msgs(at))
check("전체보기: chart_fullscreen=True", at.session_state.get("chart_fullscreen") is True)
prefs = at.session_state.get("chart_prefs") or {}
check("전체보기: 선택 종목·탭·설정을 chart_prefs에 보관",
      prefs.get("query") == "삼성전자" and prefs.get("active_tab") == TAB_CHART
      and prefs.get("period") == "2년" and prefs.get("tf_label") == "주봉"
      and prefs.get("use_log") is True and prefs.get("allow_zoom") is False, str(prefs))

# 전용 모드 렌더링 가드: 헤더·탭·사이드바·검색/필터 폼·요약 카드·표·설명 캡션 숨김
check("전체보기: 타이틀·상단 탭 라디오 숨김",
      len(at.title) == 0 and len(at.radio) == 0, [r.label for r in at.radio])
check("전체보기: 사이드바·검색/설정 폼 숨김", len(at.sidebar.text_input) == 0
      and len(at.sidebar.checkbox) == 0 and len(at.text_input) == 0)
check("전체보기: 요약 카드·표·하위 제목·확장/선택 폼 숨김",
      len(at.metric) == 0 and len(at.dataframe) == 0 and len(at.subheader) == 0
      and len(at.expander) == 0 and len(at.selectbox) == 0 and len(at.number_input) == 0)
check("전체보기: 일반 화면 설명 캡션 숨김", len(at.caption) == 0,
      [c.value[:40] for c in at.caption])

md_texts = [m.value for m in at.markdown]
summary = next((t for t in md_texts if "현재가" in t and "삼성전자" in t), "")
check("전체보기: 맨 위 한 줄에 종목명/현재가 요약", bool(summary),
      [t[:60] for t in md_texts])
check("전체보기: 요약에 종목명·코드·현재가·등락률·위치/행동 포함",
      "삼성전자 (005930)" in summary and "현재가" in summary
      and "%" in summary and "·" in summary, summary[:160])
check("전체보기: 휴대폰 가로 회전 안내 캡션", "가로로 돌리면" in summary)

exit_btn = button_by_key(at, "chart_fs_exit")
check("전체보기: '↩️ 기본 화면으로' 닫기 버튼 1개",
      exit_btn is not None and exit_btn.label == "↩️ 기본 화면으로"
      and len(at.button) == 1, [(b.key, b.label) for b in at.button])

fs_el = plotly_el(at)
check("전체보기: Plotly 차트 1개", fs_el is not None and len(at.get("plotly_chart")) == 1)
if fs_el is not None:
    fs_cfg = json.loads(fs_el.proto.config)
    fs_spec = json.loads(fs_el.proto.spec)
    check("전체보기 차트: scrollZoom·displayModeBar 기본 켜짐",
          fs_cfg.get("scrollZoom") is True and fs_cfg.get("displayModeBar") is True
          and fs_cfg.get("displaylogo") is False, str(fs_cfg))
    check("전체보기 차트: 높이가 휴대폰/PC 높이 중 하나",
          fs_spec["layout"].get("height") in (FULLSCREEN_DESKTOP_HEIGHT, FULLSCREEN_MOBILE_HEIGHT),
          fs_spec["layout"].get("height"))
    check("전체보기 차트: dragmode=zoom, fixedrange 해제",
          fs_spec["layout"].get("dragmode") == "zoom"
          and not fs_spec["layout"].get("xaxis", {}).get("fixedrange"))
    xs = [d.get("x") for d in fs_spec["data"] if d.get("x")]
    check("전체보기 차트: 저장한 조회 설정(주봉 2년=104봉) 반영",
          bool(xs) and max(len(x) for x in xs) == 104, sorted({len(x) for x in xs}))

# 기본 화면으로 복귀
button_by_key(at, "chart_fs_exit").click()
at.run()
check("기본 화면 복귀 예외 없음", not at.exception, exc_msgs(at))
check("복귀: chart_fullscreen=False", at.session_state.get("chart_fullscreen") is False)
check("복귀: 기존 선택 종목 유지", at.session_state.get("selected_query") == "삼성전자",
      at.session_state.get("selected_query"))
tab_r = radio_by_key(at, "active_tab")
check("복귀: 차트 탭 유지(active_tab 라디오·세션)",
      at.session_state.get("active_tab") == TAB_CHART
      and tab_r is not None and tab_r.value == TAB_CHART,
      at.session_state.get("active_tab"))
tf_after = radio_by_key(at, "tf_label")
per_after = radio_by_key(at, "chart_period")
check("복귀: 봉 구분(주봉)·조회 기간(2년) 설정 유지",
      tf_after is not None and tf_after.value == "주봉"
      and per_after is not None and per_after.value == "2년",
      (tf_after.value if tf_after else None, per_after.value if per_after else None))
check("복귀: 사이드바 검색 상자에 기존 종목 표시",
      len(at.sidebar.text_input) == 1 and at.sidebar.text_input[0].value == "삼성전자")
check("복귀: 일반 화면 요소(타이틀·요약 카드·표·설명 캡션) 복원",
      len(at.title) == 1 and len(at.metric) >= 4 and len(at.dataframe) >= 1
      and len(at.caption) >= 1)
check("복귀: 전체보기 버튼 다시 표시", button_by_key(at, "chart_fs_enter") is not None)
norm_el = plotly_el(at)
if norm_el is not None:
    norm_cfg = json.loads(norm_el.proto.config)
    check("복귀: 일반 차트는 확대/모드바 꺼진 상태 복원(scrollZoom=False, displayModeBar=False)",
          norm_cfg.get("scrollZoom") is False and norm_cfg.get("displayModeBar") is False,
          str(norm_cfg))

# 다른 탭에는 전체보기 버튼이 없어야 한다
radio_by_key(at, "active_tab").set_value(TAB_SCAN)
at.run()
check("스캐너 탭에는 전체보기 버튼 없음",
      button_by_key(at, "chart_fs_enter") is None and not at.exception, exc_msgs(at))
radio_by_key(at, "active_tab").set_value(TAB_BUY)
at.run()
check("매수 구간 탭에는 전체보기 버튼 없음",
      button_by_key(at, "chart_fs_enter") is None and not at.exception, exc_msgs(at))
radio_by_key(at, "active_tab").set_value(TAB_DEEKELLY)
at.run()
check("댕기왕자 탭에는 전체보기 버튼 없음",
      button_by_key(at, "chart_fs_enter") is None and not at.exception, exc_msgs(at))

# ── 5. 전용 모드 가드: 플래그를 직접 켜고 다른 탭 상태로 진입해도 차트만 ──────
at2 = AppTest.from_file("app.py", default_timeout=300)
at2.session_state["chart_fullscreen"] = True
at2.session_state["selected_query"] = "삼성전자"
at2.session_state["active_tab"] = TAB_BUY
at2.session_state["chart_prefs"] = {
    "query": "삼성전자", "tf_label": "일봉", "use_log": True,
    "allow_zoom": False, "period": "1년", "active_tab": TAB_BUY,
}
at2.run()
check("직접 진입 가드: 예외 없음", not at2.exception, exc_msgs(at2))
check("직접 진입 가드: active_tab=TAB_BUY여도 차트 전용 화면만 렌더",
      len(at2.radio) == 0 and not any(b.key == "buy_run" for b in at2.button)
      and plotly_el(at2) is not None and button_by_key(at2, "chart_fs_exit") is not None,
      [(b.key, b.label) for b in at2.button])
check("직접 진입 가드: 탭·사이드바·요약카드 숨김",
      len(at2.sidebar.text_input) == 0 and len(at2.metric) == 0 and len(at2.title) == 0)
button_by_key(at2, "chart_fs_exit").click()
at2.run()
check("직접 진입 후 복귀: 예외 없음", not at2.exception, exc_msgs(at2))
check("직접 진입 후 복귀: chart_fullscreen=False, 선호 탭 복원",
      at2.session_state.get("chart_fullscreen") is False
      and at2.session_state.get("active_tab") == TAB_BUY
      and radio_by_key(at2, "active_tab") is not None
      and radio_by_key(at2, "active_tab").value == TAB_BUY,
      at2.session_state.get("active_tab"))
check("직접 진입 후 복귀: 선택 종목 유지", at2.session_state.get("selected_query") == "삼성전자")

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
