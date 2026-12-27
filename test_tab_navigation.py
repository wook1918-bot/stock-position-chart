"""'선택 종목 차트 열기' 클릭 시 차트 탭 자동 이동 검증.

상단 화면 전환을 st.radio(key="active_tab")로 바꾼 뒤
1) 4개 화면(차트·매수 구간 스캐너·무릎 아래 스캐너·댕기왕자 무릎 아래 종목)이
   각각 정상 전환되는지
2) 3개 목록 탭 어디에서 '선택 종목 차트 열기'를 눌러도
   active_tab == '📈 종목·지수 차트'와 selected_query가 함께 바뀌어 차트 화면이 열리는지
3) 탭을 오가도 스캔 결과(buy_scan_results·scan_results)가 유지되는지
Streamlit AppTest로 확인한다.

실행: python3 test_tab_navigation.py
"""
import sys

import pandas as pd
from streamlit.testing.v1 import AppTest

FAILS = []

TAB_CHART = "📈 종목·지수 차트"
TAB_BUY = "✅ 매수 구간 종목 스캐너"
TAB_SCAN = "🔍 무릎 아래 종목 스캐너"
TAB_DEEKELLY = "📝 댕기왕자 무릎 아래 종목"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def tab_radio(at):
    return next((r for r in at.radio if r.key == "active_tab"), None)


def exc_msgs(at):
    return [getattr(e, "message", None) or getattr(e, "value", None) for e in at.exception]


def chart_screen_open(at):
    """차트 화면 요소(조회 기간 라디오)와 선택 종목 조회 오류가 보이는지."""
    return any(r.label == "조회 기간" for r in at.radio)


# ── 1. 첫 화면과 화면 전환 ──────────────────────────────────────────────
at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 실행 예외 없음", not at.exception, exc_msgs(at))
r0 = tab_radio(at)
check("화면 선택 라디오(key=active_tab) 존재", r0 is not None, [r.label for r in at.radio])
labels = list(r0.options) if r0 else []
check("탭 4개(차트·매수 구간·무릎 아래 스캐너·댕기왕자)",
      labels == [TAB_CHART, TAB_BUY, TAB_SCAN, TAB_DEEKELLY], str(labels))
check("기본 활성 탭 = 차트", r0 is not None and r0.value == TAB_CHART, r0.value if r0 else "none")
check("첫 화면에 차트 조회 기간 라디오 표시", chart_screen_open(at), [r.label for r in at.radio])

# 매수 구간 스캐너 탭
tab_radio(at).set_value(TAB_BUY).run()
check("매수 구간 스캐너 전환 예외 없음", not at.exception, exc_msgs(at))
check("매수 구간 스캐너 화면",
      at.session_state["active_tab"] == TAB_BUY and any(b.key == "buy_run" for b in at.button),
      str(at.session_state["active_tab"]))

# 무릎 아래 스캐너 탭
tab_radio(at).set_value(TAB_SCAN).run()
check("무릎 아래 스캐너 전환 예외 없음", not at.exception, exc_msgs(at))
check("무릎 아래 스캐너 화면",
      at.session_state["active_tab"] == TAB_SCAN
      and any("무릎(파랑) 종목 스캐너" in s.value for s in at.subheader),
      [s.value for s in at.subheader])

# 댕기왕자 탭
tab_radio(at).set_value(TAB_DEEKELLY).run()
check("댕기왕자 탭 전환 예외 없음", not at.exception, exc_msgs(at))
check("댕기왕자 화면",
      at.session_state["active_tab"] == TAB_DEEKELLY
      and any("무릎 아래" in s.value for s in at.subheader),
      [s.value for s in at.subheader])

# ── 2. 매수 구간 스캐너: 선택 종목 차트 열기 → 차트 탭 이동 ──────────────
BUY_COLS = [
    "종목명", "코드", "시장", "현재가", "무릎 대비(%)", "허벅지까지 여력(%)",
    "1년 고점 위치", "고점 대비(%)", "5봉 지지", "어깨 이력",
    "영업이익(억)", "PER", "ROE(%)", "실적연도", "_support_ok", "_shoulder_history",
]


def buy_row(name, gap, op):
    r = {
        "종목명": name, "코드": "00000" + name[-1], "시장": "KOSPI", "현재가": 10000,
        "무릎 대비(%)": gap, "허벅지까지 여력(%)": round(30.0 - gap, 1),
        "1년 고점 위치": "무릎 이상", "고점 대비(%)": -10.0,
        "5봉 지지": "충족 (5/5봉)", "어깨 이력": "없음",
        "영업이익(억)": op, "PER": 10.0, "ROE(%)": 8.0, "실적연도": "2025",
        "_support_ok": True, "_shoulder_history": False,
    }
    return {c: r[c] for c in BUY_COLS}


at.session_state["buy_scan_results"] = pd.DataFrame([buy_row("테스트A", 5.0, 100), buy_row("테스트B", 1.0, 80)])
at.session_state["buy_scan_total"] = 100
tab_radio(at).set_value(TAB_BUY).run()
check("매수 구간 스캔 결과 주입 후 예외 없음", not at.exception, exc_msgs(at))
buy_btn = [b for b in at.button if b.label == "선택 종목 차트 열기"]
check("매수 구간 탭 '선택 종목 차트 열기' 버튼 1개", len(buy_btn) == 1, [b.label for b in at.button])
buy_pick = [s for s in at.selectbox if s.key == "buy_pick"]
check("매수 구간 스캐너 종목 선택 상자", len(buy_pick) == 1
      and list(buy_pick[0].options) == ["테스트B", "테스트A"],
      [list(s.options) for s in buy_pick])
if buy_pick:
    buy_pick[0].select("테스트A")
    at.run()
    buy_btn = [b for b in at.button if b.label == "선택 종목 차트 열기"]
if buy_btn:
    buy_btn[0].click()
    at.run()
    check("매수 구간 탭 → 차트 열기 클릭 후 예외 없음", not at.exception, exc_msgs(at))
    check("매수 구간 탭 → active_tab == 차트",
          at.session_state["active_tab"] == TAB_CHART
          and tab_radio(at) is not None and tab_radio(at).value == TAB_CHART,
          str(at.session_state["active_tab"]))
    check("매수 구간 탭 → selected_query == 테스트A", at.session_state["selected_query"] == "테스트A",
          str(at.session_state["selected_query"]))
    check("매수 구간 탭 → 차트 화면 표시", chart_screen_open(at), [r.label for r in at.radio])

# ── 3. 무릎 아래 스캐너: 선택 종목 차트 열기 → 차트 탭 이동 ───────────────
at.session_state["scan_results"] = pd.DataFrame([
    {"종목명": "스캔A", "코드": "000101", "시장": "KOSPI", "현재가": 10000, "등락률(%)": 1.0,
     "무릎(파랑)": 11000, "무릎 대비(%)": -9.1, "영업이익(억)": 100, "PER": 10.0, "ROE(%)": 8.0,
     "실적연도": "2025", "현재 구간": "발목", "1년 고점 위치": "무릎 이상", "고점 대비(%)": -20.0},
    {"종목명": "스캔B", "코드": "000102", "시장": "KOSDAQ", "현재가": 20000, "등락률(%)": -1.0,
     "무릎(파랑)": 22000, "무릎 대비(%)": -9.1, "영업이익(억)": 50, "PER": 12.0, "ROE(%)": 7.0,
     "실적연도": "2025", "현재 구간": "발목", "1년 고점 위치": "무릎 이상", "고점 대비(%)": -25.0},
])
tab_radio(at).set_value(TAB_SCAN).run()
check("무릎 아래 스캔 결과 주입 후 예외 없음", not at.exception, exc_msgs(at))
scan_pick = [s for s in at.selectbox if s.label == "바로 차트로 볼 종목 선택"]
check("무릎 아래 스캐너 종목 선택 상자", len(scan_pick) == 1
      and list(scan_pick[0].options) == ["스캔A", "스캔B"],
      [list(s.options) for s in scan_pick])
if scan_pick:
    scan_pick[0].select("스캔B")
    at.run()
scan_btn = [b for b in at.button if b.label == "선택 종목 차트 열기"]
check("무릎 아래 스캐너 탭 '선택 종목 차트 열기' 버튼 1개", len(scan_btn) == 1, [b.label for b in at.button])
if scan_btn:
    scan_btn[0].click()
    at.run()
    check("무릎 아래 스캐너 → 차트 열기 클릭 후 예외 없음", not at.exception, exc_msgs(at))
    check("무릎 아래 스캐너 → active_tab == 차트",
          at.session_state["active_tab"] == TAB_CHART
          and tab_radio(at) is not None and tab_radio(at).value == TAB_CHART,
          str(at.session_state["active_tab"]))
    check("무릎 아래 스캐너 → selected_query == 스캔B", at.session_state["selected_query"] == "스캔B",
          str(at.session_state["selected_query"]))
    check("무릎 아래 스캐너 → 차트 화면 표시", chart_screen_open(at), [r.label for r in at.radio])

# ── 4. 댕기왕자 무릎 아래 종목: 선택 종목 차트 열기 → 차트 탭 이동 ────────
tab_radio(at).set_value(TAB_DEEKELLY).run()
check("댕기왕자 탭 재진입 예외 없음", not at.exception, exc_msgs(at))
deek_pick = [s for s in at.selectbox if s.key == "deek_pick"]
check("댕기왕자 종목 선택 상자 존재", len(deek_pick) == 1, [s.key for s in at.selectbox])
if deek_pick:
    deek_pick[0].select("현대차")
    at.run()
deek_btn = [b for b in at.button if b.label == "선택 종목 차트 열기"]
check("댕기왕자 탭 '선택 종목 차트 열기' 버튼 1개", len(deek_btn) == 1, [b.label for b in at.button])
if deek_btn:
    deek_btn[0].click()
    at.run()
    check("댕기왕자 → 차트 열기 클릭 후 예외 없음", not at.exception, exc_msgs(at))
    check("댕기왕자 → active_tab == 차트",
          at.session_state["active_tab"] == TAB_CHART
          and tab_radio(at) is not None and tab_radio(at).value == TAB_CHART,
          str(at.session_state["active_tab"]))
    check("댕기왕자 → selected_query == 현대차", at.session_state["selected_query"] == "현대차",
          str(at.session_state["selected_query"]))
    check("댕기왕자 → 차트 화면 표시", chart_screen_open(at), [r.label for r in at.radio])

# ── 5. 탭을 오가도 스캔 결과 유지 ───────────────────────────────────────
tab_radio(at).set_value(TAB_BUY).run()
buy_tables = [d.value for d in at.dataframe
              if "무릎 대비(%)" in list(d.value.columns) and "허벅지까지 여력(%)" in list(d.value.columns)]
check("탭 전환 후 매수 구간 스캔 결과 유지",
      "buy_scan_results" in at.session_state and len(buy_tables) == 1
      and buy_tables[0]["종목명"].tolist() == ["테스트B", "테스트A"],
      [t["종목명"].tolist() for t in buy_tables] if buy_tables else None)

tab_radio(at).set_value(TAB_SCAN).run()
scan_tables = [d.value for d in at.dataframe
               if "무릎 대비(%)" in list(d.value.columns) and "등락률(%)" in list(d.value.columns)]
check("탭 전환 후 무릎 아래 스캔 결과 유지",
      "scan_results" in at.session_state and len(scan_tables) == 1
      and scan_tables[0]["종목명"].tolist() == ["스캔A", "스캔B"],
      [t["종목명"].tolist() for t in scan_tables] if scan_tables else None)

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
