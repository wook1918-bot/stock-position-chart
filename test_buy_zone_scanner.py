"""'✅ 매수 구간 종목 스캐너' 탭·판정 로직 테스트.

1) 순수 판정 함수 단위 테스트 (메뉴얼 정석 필터)
   - 무릎~허벅지 + 최근 5봉 연속 무릎 이상 + 어깨 이력 없음 + 흑자 → 통과
   - 최근 5봉 중 하루라도 무릎 아래 마감 → 5봉 지지 미충족으로 제외
   - 최근 1년 안 어깨(초록) 이상 도달 이력 → 가짜 무릎 제외
   - 발목~무릎(무릎 미만) → 제외 / 허벅지~허리(허벅지 이상) → 제외
   - 흑자 필터: 영업이익 <= 0 또는 None → 제외
   - 화면 필터(5봉 지지·어깨 이력·흑자)와 정렬, analyze_buy_zone_stock 행 변환
2) Streamlit AppTest: 탭 4개(매수 구간 탭이 두 번째), 기본 체크박스·안내 문구,
   세션 상태에 결과 표를 넣었을 때 표·필터·정렬·차트 열기 버튼 동작

실행: python3 test_buy_zone_scanner.py
"""
import sys

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# ── app.py의 순수 함수 구간만 실행 ──────────────────────────────────────
src = open("app.py", encoding="utf-8").read()
fn_src = src[src.index("BUY_CONFIRM_BARS = "):src.index("def analyze_single_stock")]
ns = {"np": np, "pd": pd}
exec(fn_src, ns)

evaluate_buy_zone = ns["evaluate_buy_zone"]
buy_zone_metrics = ns["buy_zone_metrics"]
shoulder_history = ns["shoulder_history"]
knee_support_count = ns["knee_support_count"]
filter_buy_zone_rows = ns["filter_buy_zone_rows"]
analyze_buy_zone_stock = ns["analyze_buy_zone_stock"]

BANDS = {
    "바닥(빨강)": 60.0, "발목(보라)": 75.0, "무릎(파랑)": 100.0, "허벅지(주황)": 130.0,
    "허리(검정)": 160.0, "어깨(초록)": 200.0, "상투(빨강)": 260.0,
}


def make_view(closes, highs=None):
    """단계선이 상수로 붙은 합성 일봉 DataFrame. closes[-1]이 최신 봉."""
    closes = [float(c) for c in closes]
    n = len(closes)
    highs = highs if highs is not None else [c * 1.01 for c in closes]
    df = pd.DataFrame({
        "date_str": [f"2026-{(i // 28) % 12 + 1:02d}-{(i % 28) + 1:02d}" for i in range(n)],
        "open": closes,
        "high": [float(h) for h in highs],
        "low": [c * 0.99 for c in closes],
        "close": closes,
        "volume": [1000.0] * n,
    })
    for k, v in BANDS.items():
        df[k] = float(v)
    return df


BASE = [70.0] * 245

# ── 1. 정석 통과 케이스 ─────────────────────────────────────────────────
pass_view = make_view(BASE + [110.0, 112.0, 116.0, 118.0, 120.0])
res = evaluate_buy_zone(pass_view, op=100.0)
check("통과: 무릎~허벅지·5봉 지지·어깨 이력 없음·흑자 → 통과", res["통과"] is True, res["제외사유"])
check("통과: in_zone True", res["in_zone"] is True)
check("통과: 5봉 지지 봉수 5/5", res["5봉_지지_봉수"] == 5 and res["support_ok"] is True,
      f"{res['5봉_지지_봉수']}")
check("통과: 어깨 이력 없음", res["shoulder_history"] is False)
check("통과: 무릎 대비 +20.0%", res["무릎 대비(%)"] == 20.0, res["무릎 대비(%)"])
check("통과: 허벅지까지 여력 8.3%", res["허벅지까지 여력(%)"] == 8.3, res["허벅지까지 여력(%)"])
check("통과: 영업이익(억) 100", res["영업이익(억)"] == 100, res["영업이익(억)"])
check("통과: 1년 고점 위치는 '무릎 이상'", res["1년 고점 위치"] == "무릎 이상", res["1년 고점 위치"])
check("통과: 제외사유 없음", res["제외사유"] == [], res["제외사유"])

# 정확히 무릎선에 걸친 종가는 매수 구간(무릎 이상)으로 본다
edge_knee = evaluate_buy_zone(make_view(BASE + [110.0, 112.0, 116.0, 118.0, 100.0]), op=100.0)
check("경계: 현재가 == 무릎 → 구간 안(>=)", edge_knee["in_zone"] is True and edge_knee["통과"] is True,
      edge_knee["제외사유"])
# 정확히 허벅지선에 걸친 종가는 구간 밖(< 허벅지)
edge_thigh = make_view(BASE + [120.0, 125.0, 128.0, 129.0, 130.0])
edge_thigh_res = evaluate_buy_zone(edge_thigh, op=100.0)
check("경계: 현재가 == 허벅지 → 구간 밖(<)", edge_thigh_res["in_zone"] is False and edge_thigh_res["통과"] is False)

# ── 2. 5봉 지지 미충족 ─────────────────────────────────────────────────
weak_view = make_view(BASE + [110.0, 95.0, 112.0, 115.0, 120.0])
res2 = evaluate_buy_zone(weak_view, op=100.0)
check("5봉 지지: 하루라도 무릎 아래 마감(4/5) → 미충족", res2["support_ok"] is False, res2["5봉_지지_봉수"])
check("5봉 지지: 최종 판정 제외", res2["통과"] is False)
check("5봉 지지: 구간·어깨 조건은 충족", res2["in_zone"] is True and res2["shoulder_history"] is False)
check("5봉 지지: 사유에 지지 미충족 표시", any("지지 미충족" in r for r in res2["제외사유"]), res2["제외사유"])
check("5봉 지지: knee_support_count 4", knee_support_count(weak_view, 5) == 4, knee_support_count(weak_view, 5))

# 5봉 중 처음 4봉은 위, 마지막 봉이 무릎 아래면 구간 자체를 벗어난다(발목~무릎 케이스와 별개 확인)
weak_last = evaluate_buy_zone(make_view(BASE + [110.0, 115.0, 116.0, 118.0, 98.0]), op=100.0)
check("5봉 지지: 마지막 봉 무릎 아래 → 지지 미충족", weak_last["support_ok"] is False and weak_last["5봉_지지_봉수"] == 4)

# ── 3. 가짜 무릎(어깨 이상 이력) 제외 ────────────────────────────────
fake_closes = [70.0] * 244 + [210.0] + [110.0, 112.0, 116.0, 118.0, 120.0]
fake_view = make_view(fake_closes)
res3 = evaluate_buy_zone(fake_view, op=100.0)
check("가짜 무릎: 어깨 이상 이력 있음 → shoulder_history True", res3["shoulder_history"] is True)
check("가짜 무릎: 최종 판정 제외", res3["통과"] is False)
check("가짜 무릎: 5봉 지지·구간은 충족", res3["support_ok"] is True and res3["in_zone"] is True)
check("가짜 무릎: 사유에 가짜 무릎 표시", any("가짜 무릎" in r for r in res3["제외사유"]), res3["제외사유"])
check("가짜 무릎: 1년 고점 위치 '어깨 이상'", res3["1년 고점 위치"] == "어깨 이상", res3["1년 고점 위치"])

# 어깨 이력은 최근 1년(250봉)만 본다: 251봉 전의 어깨 도달은 무시
old_shoulder_view = make_view([210.0] + [70.0] * 250)
check("어깨 이력: 250봉 밖(251봉 전)은 False", shoulder_history(old_shoulder_view, 250) is False)
check("어깨 이력: lookback 251이면 True", shoulder_history(old_shoulder_view, 251) is True)

# 어깨에 닿지 않았지만 허리(160) 이상은 찍은 종목은 가짜 무릎으로 보지 않는다
waist_view = make_view(BASE + [110.0, 112.0, 116.0, 118.0, 120.0], highs=[70.0 * 1.01] * 245 + [165.0, 112.0 * 1.01, 116.0 * 1.01, 118.0 * 1.01, 120.0 * 1.01])
res_waist = evaluate_buy_zone(waist_view, op=100.0)
check("어깨 미만(허리) 고점은 가짜 무릎 아님 → 통과", res_waist["shoulder_history"] is False and res_waist["통과"] is True,
      res_waist["제외사유"])
check("어깨 미만 고점: 1년 고점 위치 '허리 이상'", res_waist["1년 고점 위치"] == "허리 이상", res_waist["1년 고점 위치"])

# ── 4. 구간 밖(발목~무릎, 허벅지~허리) 제외 ───────────────────────────
below_view = make_view(BASE + [70.0, 80.0, 85.0, 88.0, 90.0])
res4 = evaluate_buy_zone(below_view, op=100.0)
check("발목~무릎(무릎 미만): in_zone False", res4["in_zone"] is False)
check("발목~무릎: 최종 판정 제외", res4["통과"] is False)
check("발목~무릎: 사유에 무릎 미만 표시", any("무릎 미만" in r for r in res4["제외사유"]), res4["제외사유"])

above_view = make_view(BASE + [135.0, 138.0, 140.0, 138.0, 140.0])
res5 = evaluate_buy_zone(above_view, op=100.0)
check("허벅지~허리(허벅지 이상): in_zone False", res5["in_zone"] is False)
check("허벅지~허리: 최종 판정 제외", res5["통과"] is False)
check("허벅지~허리: 사유에 허벅지 이상 표시", any("허벅지 이상" in r for r in res5["제외사유"]), res5["제외사유"])
check("허벅지~허리: 5봉 지지는 충족하지만 탈락", res5["support_ok"] is True and res5["shoulder_history"] is False)

# ── 5. 흑자 필터 ───────────────────────────────────────────────────────
for bad_op, tag in [(0.0, "0"), (-123.0, "음수"), (None, "None"), (float("nan"), "NaN")]:
    r = evaluate_buy_zone(pass_view, op=bad_op)
    check(f"흑자 필터: 영업이익 {tag} → 제외", r["통과"] is False and r["profitable"] is False, str(r["제외사유"]))
check("흑자 필터: None이면 영업이익(억) None", evaluate_buy_zone(pass_view, op=None)["영업이익(억)"] is None)
check("흑자 필터: 음수면 영업이익(억) 음수 그대로", evaluate_buy_zone(pass_view, op=-123.0)["영업이익(억)"] == -123)

# ── 6. 화면 필터·정렬 함수 ─────────────────────────────────────────────
def row(name, gap, sup, sh, op):
    return {
        "종목명": name, "코드": "00000" + name[-1], "시장": "KOSPI", "현재가": 10000,
        "무릎 대비(%)": gap, "허벅지까지 여력(%)": round(30.0 - gap, 1),
        "1년 고점 위치": "무릎 이상", "고점 대비(%)": -10.0,
        "5봉 지지": "충족 (5/5봉)" if sup else "미충족 (3/5봉)",
        "어깨 이력": "있음" if sh else "없음",
        "영업이익(억)": op, "PER": 10.0, "ROE(%)": 8.0, "실적연도": "2025",
        "_support_ok": sup, "_shoulder_history": sh,
    }


cand = pd.DataFrame([
    row("테스트A", 5.0, True, False, 100),
    row("테스트B", 1.0, True, False, -20),
    row("테스트C", 2.0, False, False, 100),
    row("테스트D", 4.0, True, True, 100),
    row("테스트E", 3.0, True, False, None),
])

default = filter_buy_zone_rows(cand)
check("화면 필터 기본: 정석 조건 통과 1개(테스트A)", default["종목명"].tolist() == ["테스트A"],
      default["종목명"].tolist())

no_profit = filter_buy_zone_rows(cand, require_profit=False)
check("흑자 필터 해제: 적자·None 포함 3개, 무릎 대비 오름차순", no_profit["종목명"].tolist() == ["테스트B", "테스트E", "테스트A"],
      no_profit["종목명"].tolist())

no_support = filter_buy_zone_rows(cand, require_support=False, require_profit=False)
check("5봉 지지 필터 해제: 테스트C 포함 4개", no_support["종목명"].tolist() == ["테스트B", "테스트C", "테스트E", "테스트A"],
      no_support["종목명"].tolist())

all_off = filter_buy_zone_rows(cand, require_support=False, exclude_shoulder=False, require_profit=False)
check("모든 필터 해제: 5개 전부", len(all_off) == 5 and set(all_off["종목명"]) == {"테스트A", "테스트B", "테스트C", "테스트D", "테스트E"})

no_sh = filter_buy_zone_rows(cand, require_support=False, require_profit=False)
check("어깨 이력 제외 필터: 테스트D 빠지고 4개(A·B·C·E)",
      "테스트D" not in no_sh["종목명"].tolist() and no_sh["종목명"].tolist() == ["테스트B", "테스트C", "테스트E", "테스트A"],
      no_sh["종목명"].tolist())

by_profit = filter_buy_zone_rows(cand, require_support=False, exclude_shoulder=False, require_profit=False,
                                 sort_col="영업이익(억)", ascending=False)
check("정렬: 영업이익 내림차순 첫 행 테스트A(100)", by_profit.iloc[0]["종목명"] == "테스트A", by_profit["종목명"].tolist())
check("빈 DataFrame 필터 → 빈 DataFrame", filter_buy_zone_rows(pd.DataFrame()).empty)

# ── 7. analyze_buy_zone_stock 행 변환 (네트워크·지표 계산은 스텁) ──────
full_pass = pd.concat([make_view([70.0] * 150), pass_view], ignore_index=True)
ns["fetch_ohlcv"] = lambda code, tf="day", years=8: full_pass[["open", "high", "low", "close", "volume"]].copy()
ns["compute_indicators"] = lambda df, tf, light=False: full_pass.copy()
row_pass = analyze_buy_zone_stock(("000001", "통과종목", "KOSPI"))
check("analyze: 무릎~허벅지 종목은 행 반환", row_pass is not None)
if row_pass:
    check("analyze: 종목명·코드·시장", (row_pass["종목명"], row_pass["코드"], row_pass["시장"]) == ("통과종목", "000001", "KOSPI"))
    check("analyze: 5봉 지지 컬럼 '충족 (5/5봉)'", row_pass["5봉 지지"] == "충족 (5/5봉)", row_pass["5봉 지지"])
    check("analyze: 어깨 이력 '없음'", row_pass["어깨 이력"] == "없음", row_pass["어깨 이력"])
    check("analyze: 내부 플래그", row_pass["_support_ok"] is True and row_pass["_shoulder_history"] is False)
    check("analyze: 현재가·무릎", row_pass["현재가"] == 120 and row_pass["무릎(파랑)"] == 100)

full_below = pd.concat([make_view([70.0] * 150), below_view], ignore_index=True)
ns["compute_indicators"] = lambda df, tf, light=False: full_below.copy()
check("analyze: 무릎 미만 종목은 None", analyze_buy_zone_stock(("000002", "미달종목", "KOSPI")) is None)

full_weak = pd.concat([make_view([70.0] * 150), weak_view], ignore_index=True)
ns["compute_indicators"] = lambda df, tf, light=False: full_weak.copy()
row_weak = analyze_buy_zone_stock(("000003", "지지약함", "KOSPI"))
check("analyze: 구간 안이면 5봉 미충족도 행으로 남김(화면 필터용)",
      row_weak is not None and row_weak["_support_ok"] is False and row_weak["5봉 지지"] == "미충족 (4/5봉)",
      None if row_weak is None else row_weak["5봉 지지"])

ns["fetch_ohlcv"] = lambda code, tf="day", years=8: (_ for _ in ()).throw(RuntimeError("network down"))
check("analyze: 시세 조회 실패 종목은 None(예외 없음)", analyze_buy_zone_stock(("000004", "실패종목", "KOSPI")) is None)

# ── 8. Streamlit AppTest ───────────────────────────────────────────────
at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 실행 예외 없음", not at.exception, [e.message for e in at.exception])
# 상단 탭 바는 st.radio(key="active_tab")이고 선택한 화면만 그린다
tab_radios = [r for r in at.radio if r.key == "active_tab"]
labels = list(tab_radios[0].options) if tab_radios else []
check("탭 4개", len(labels) == 4, str(labels))
check("두 번째 탭 = ✅ 매수 구간 종목 스캐너", len(labels) > 1 and labels[1] == "✅ 매수 구간 종목 스캐너", str(labels))
check("기존 탭 이름 유지(차트·무릎 아래 스캐너·블로그)",
      len(labels) == 4 and labels[0] == "📈 종목·지수 차트" and "🔍 무릎 아래 종목 스캐너" in labels and "📝 댕기왕자 무릎 아래 종목" in labels,
      str(labels))
check("기본 활성 탭 = 차트", len(tab_radios) == 1 and tab_radios[0].value == "📈 종목·지수 차트",
      str(tab_radios[0].value) if tab_radios else "none")
if tab_radios:
    tab_radios[0].set_value("✅ 매수 구간 종목 스캐너").run()
check("매수 구간 탭 전환 예외 없음", not at.exception, [e.message for e in at.exception])
check("매수 구간 탭 활성화", at.session_state["active_tab"] == "✅ 매수 구간 종목 스캐너", str(at.session_state["active_tab"]))

caps = " ".join(c.value for c in at.caption)
check("면책·기준 안내 문구", "투자 권유가 아니라 댕기왕자 투자 메뉴얼 기준 기계적 1차 필터 결과입니다" in caps
      and "체크리스트 1~13" in caps and "증분 영업이익률" in caps)
check("메뉴얼 정석 4조건 캡션", all(k in caps for k in ["무릎(파랑) 이상·허벅지(주황) 미만", "5봉 연속 종가가 무릎선 이상",
                                                    "어깨(초록) 이상을 찍은 적 없음", "최근 연간 영업이익 > 0"]))

subs = [s.value for s in at.subheader]
check("매수 구간 스캐너 소제목", any("매수 구간 종목 스캐너" in s for s in subs), subs[:3])

buy_market = [s for s in at.selectbox if s.key == "buy_market"]
check("대상 시장 선택 상자", len(buy_market) == 1 and list(buy_market[0].options) == ["ALL (코스피+코스닥)", "KOSPI", "KOSDAQ"],
      [list(s.options) for s in buy_market])
buy_pages = [s for s in at.selectbox if s.key == "buy_pages"]
check("스캔 범위 선택 상자 기본 시장별 상위 100종목", len(buy_pages) == 1
      and list(buy_pages[0].options) == ["시장별 상위 50종목", "시장별 상위 100종목", "시장별 상위 150종목"]
      and buy_pages[0].value == 2,
      f"{list(buy_pages[0].options) if buy_pages else None} / {buy_pages[0].value if buy_pages else None}")

cbs = {c.key: c for c in at.checkbox if c.key in ("buy_req_support", "buy_excl_shoulder", "buy_req_profit")}
check("정석 조건 체크박스 3개 존재", set(cbs) == {"buy_req_support", "buy_excl_shoulder", "buy_req_profit"}, str(list(cbs)))
check("체크박스 기본 모두 켜짐(메뉴얼 정석)", all(c.value is True for c in cbs.values()), str({k: c.value for k, c in cbs.items()}))
check("스캔 시작 버튼 존재", any(b.key == "buy_run" for b in at.button))

# 세션 상태에 스캔 결과를 넣고 화면(표·필터·정렬·차트 열기)만 검증한다
demo_cols = ns["BUY_ZONE_COLUMNS"] + ["_support_ok", "_shoulder_history"]


def demo_row(name, gap, sup, sh, op):
    r = row(name, gap, sup, sh, op)
    return {c: r.get(c) for c in demo_cols}


demo_df = pd.DataFrame([
    demo_row("테스트A", 5.0, True, False, 100),
    demo_row("테스트B", 1.0, True, False, -20),
    demo_row("테스트C", 2.0, False, False, 100),
    demo_row("테스트D", 4.0, True, True, 100),
    demo_row("테스트E", 3.0, True, False, None),
])

at2 = AppTest.from_file("app.py", default_timeout=300)
at2.session_state["buy_scan_results"] = demo_df
at2.session_state["buy_scan_total"] = 100
at2.session_state["active_tab"] = "✅ 매수 구간 종목 스캐너"
at2.run()
check("결과 주입 실행 예외 없음", not at2.exception, [e.message for e in at2.exception])

buy_tables = [d.value for d in at2.dataframe if "무릎 대비(%)" in list(d.value.columns) and "허벅지까지 여력(%)" in list(d.value.columns)]
check("매수 구간 표 1개", len(buy_tables) == 1, str(len(buy_tables)))
if buy_tables:
    tbl = buy_tables[0]
    check("기본 필터: 표 1행 테스트A", len(tbl) == 1 and tbl.iloc[0]["종목명"] == "테스트A", tbl["종목명"].tolist())
    need_cols = ["종목명", "코드", "시장", "현재가", "무릎 대비(%)", "허벅지까지 여력(%)", "1년 고점 위치",
                 "고점 대비(%)", "5봉 지지", "어깨 이력", "영업이익(억)", "PER", "ROE(%)", "실적연도"]
    check("표 컬럼 구성", all(c in tbl.columns for c in need_cols) and "_support_ok" not in tbl.columns and "_shoulder_history" not in tbl.columns,
          list(tbl.columns))

succ = " ".join(str(s.value) for s in at2.success)
check("요약 문구: 100개 중 1개", "매수 구간 조건에 맞는 **1개**" in succ or "맞는 1개" in succ or "**1개**" in succ, succ[:120])

chart_btn = [b for b in at2.button if b.key == "buy_open_chart"]
check("선택 종목 차트 열기 버튼 존재", len(chart_btn) == 1)
pick_sel = [s for s in at2.selectbox if s.key == "buy_pick"]
check("차트로 볼 종목 선택 상자", len(pick_sel) == 1 and list(pick_sel[0].options) == ["테스트A"], [list(s.options) for s in pick_sel])

# 흑자 필터를 끄면 적자·재무 미확인 종목도 보이고, 무릎 대비 오름차순으로 정렬된다
at2.checkbox(key="buy_req_profit").uncheck()
at2.run()
check("흑자 필터 해제 실행 예외 없음", not at2.exception, [e.message for e in at2.exception])
tbl2 = [d.value for d in at2.dataframe if "무릎 대비(%)" in list(d.value.columns) and "허벅지까지 여력(%)" in list(d.value.columns)]
check("흑자 필터 해제: 3행 (B→E→A 정렬)", len(tbl2) == 1 and tbl2[0]["종목명"].tolist() == ["테스트B", "테스트E", "테스트A"],
      tbl2[0]["종목명"].tolist() if tbl2 else "none")

# 정렬 옵션을 영업이익 내림차순으로 바꾸면 첫 행이 흑자 최대(테스트A)
at2.selectbox(key="buy_sort").select("영업이익(억) 큰 순")
at2.run()
tbl3 = [d.value for d in at2.dataframe if "무릎 대비(%)" in list(d.value.columns) and "허벅지까지 여력(%)" in list(d.value.columns)]
check("정렬 변경: 영업이익 큰 순 첫 행 테스트A", len(tbl3) == 1 and tbl3[0].iloc[0]["종목명"] == "테스트A",
      tbl3[0]["종목명"].tolist() if tbl3 else "none")

# 차트 열기 버튼: 세션의 검색 종목이 바뀌고 활성 탭도 차트 탭으로 이동한다
at2.button(key="buy_open_chart").click()
at2.run()
check("차트 열기 클릭 후 예외 없음", not at2.exception, [e.message for e in at2.exception])
check("차트 열기: selected_query가 선택 종목으로 바뀜", at2.session_state["selected_query"] == "테스트A",
      str(at2.session_state["selected_query"]))
check("차트 열기: active_tab이 차트 탭으로 이동", at2.session_state["active_tab"] == "📈 종목·지수 차트"
      and next((r.value for r in at2.radio if r.key == "active_tab"), None) == "📈 종목·지수 차트",
      str(at2.session_state["active_tab"]))
check("차트 열기: 차트 화면(조회 기간 라디오) 표시", any(r.label == "조회 기간" for r in at2.radio),
      [r.label for r in at2.radio])

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
