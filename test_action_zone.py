"""매수·매도 행동 구간 판정 테스트 (댕기왕자 투자 메뉴얼 기준).

실행: python3 test_action_zone.py
"""
import sys

import numpy as np
import pandas as pd

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


src = open("app.py", encoding="utf-8").read()
import re

m = re.search(r"BAND_Z = \[(.*?)\]", src, re.S)
z_lines = re.findall(r'\("([^"]+)",\s*(-?[\d.]+)', m.group(1))
fn_src = src[src.index("def describe_price_zone"):src.index("def enrich_scan_with_finance")]
ns = {"np": np, "pd": pd, "BAND_Z": [(n, float(z), "", 0, "") for n, z in z_lines]}
exec(fn_src, ns)
classify_action = ns["classify_action"]
knee_confirmed_cross = ns["knee_confirmed_cross"]
support_break_markers = ns["support_break_markers"]
is_faded_knee = ns["is_faded_knee"]

row = pd.Series(
    {
        "바닥(빨강)": 100.0,
        "발목(보라)": 120.0,
        "무릎(파랑)": 200.0,
        "허벅지(주황)": 260.0,
        "허리(검정)": 330.0,
        "어깨(초록)": 380.0,
        "상투(빨강)": 450.0,
    }
)
cases = [
    (90, "투자 제외"),
    (110, "투자 제외"),
    (150, "관찰 · 무릎 통과 대기"),
    (230, "매수 구간"),
    (300, "보유 · 신규 매수 마감"),
    (350, "보유 · 비중 축소 준비"),
    (400, "분할 매도 구간"),
    (500, "전량 매도 구간"),
]
for price, want in cases:
    zone, action, _ = classify_action(price, row)
    check(f"classify_action({price}) == {want}", action == want, f"{zone} / {action}")

# 무릎 통과 확인: 통과 후 5봉 연속 유지해야 마커, 중간에 꺾이면 없음
view = pd.DataFrame(
    {
        "close": [180.0, 190.0, 205.0, 210.0, 208.0, 215.0, 220.0, 230.0],
        "무릎(파랑)": [200.0] * 8,
    }
)
marks = knee_confirmed_cross(view, 5)
check("무릎 통과 5봉 확인 마커 1개", int(marks.sum()) == 1, marks.tolist())
check("마커는 확인 완료 봉(6번째)에 찍힘", bool(marks.iloc[6]), marks.tolist())

view_fail = pd.DataFrame(
    {
        "close": [180.0, 205.0, 210.0, 195.0, 215.0, 220.0, 230.0, 240.0],
        "무릎(파랑)": [200.0] * 8,
    }
)
marks_fail = knee_confirmed_cross(view_fail, 5)
check("통과 후 꺾이면 확인 마커 없음(재통과분만)", int(marks_fail.sum()) == 0, marks_fail.tolist())


# 지지선 이탈: 어깨 도달 후 허벅지 이탈 지점 표시
view2 = pd.DataFrame({
    "date_str": [f"2026-01-{d:02d}" for d in range(1, 9)],
    "close": [300.0, 390.0, 370.0, 340.0, 300.0, 250.0, 240.0, 230.0],
    "low": [295.0, 385.0, 365.0, 335.0, 295.0, 245.0, 235.0, 225.0],
    "무릎(파랑)": [200.0] * 8,
    "허벅지(주황)": [260.0] * 8,
    "허리(검정)": [330.0] * 8,
    "어깨(초록)": [380.0] * 8,
    "상투(빨강)": [450.0] * 8,
})
br = support_break_markers(view2)
check("어깨 후 허벅지 이탈 마커 1개", len(br) == 1, br.to_dict("records"))
check("이탈일은 허벅지 아래로 처음 내려간 날", len(br) == 1 and br.iloc[0]["date_str"] == "2026-01-06",
      br.to_dict("records"))

# 가짜 무릎: 어깨 찍고 무릎 아래로 하락
view3 = view2.copy()
view3.loc[7, "close"] = 180.0
check("어깨 후 무릎 아래 = 가짜 무릎 경고", is_faded_knee(view3) is True)
view4 = view2.copy()
view4["close"] = [150.0, 160.0, 170.0, 165.0, 175.0, 180.0, 185.0, 190.0]
check("바닥 횡보 후 무릎 아래 = 경고 없음", is_faded_knee(view4) is False)

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
