"""바닥이 발목보다 아래인지 확인하는 테스트 (Streamlit AppTest + 함수 단위).

실행: python3 test_band_order.py
"""
import math
import sys

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# ── 1. Streamlit 앱 실행 ────────────────────────────────────────────────
at = AppTest.from_file("app.py", default_timeout=180)
at.run()
check("앱 실행 예외 없음", not at.exception, [e.message for e in at.exception])

metrics = {m.label: m.value for m in at.metric}
print("metrics:", metrics)
zone_txt = metrics.get("현재 추정 위치", "")

# ── 2. 단계별 가격표 ────────────────────────────────────────────────────
tables = [d for d in at.dataframe if "구간" in list(d.value.columns)]
check("단계별 가격표 존재", len(tables) == 1, f"tables={len(tables)}")
if tables:
    tbl = tables[0].value
    print(tbl.to_string())
    order = tbl["구간"].tolist()
    check(
        "가격표 위→아래 순서: 상투·어깨·허리·허벅지·무릎·발목·바닥",
        order
        == [
            "상투(빨강)",
            "어깨(초록)",
            "허리(검정)",
            "허벅지(주황)",
            "무릎(파랑)",
            "발목(보라)",
            "바닥(빨강)",
        ],
        order,
    )
    prices = [int(p.replace("원", "").replace(",", "").replace("p", "")) for p in tbl["가격"]]
    check("가격이 아래로 갈수록 낮아짐", all(a > b for a, b in zip(prices, prices[1:])), prices)
    p = dict(zip(order, prices))
    check(
        "바닥 가격 < 발목 가격",
        p["바닥(빨강)"] < p["발목(보라)"],
        f"바닥={p['바닥(빨강)']}, 발목={p['발목(보라)']}",
    )

# ── 3. 범례(차트 trace 이름) 순서 ───────────────────────────────────────
legend = []
for ch in at.get("plotly_chart") if hasattr(at, "get") else []:
    pass
# plotly 차트는 AppTest에서 직접 읽기 어려우므로 BAND_Z 정의를 소스에서 확인
src = open("app.py", encoding="utf-8").read()
import re

m = re.search(r"BAND_Z = \[(.*?)\]", src, re.S)
z_lines = re.findall(r'\("([^"]+)",\s*(-?[\d.]+)', m.group(1))
print("BAND_Z:", z_lines)
names = [n for n, _ in z_lines]
zs = [float(z) for _, z in z_lines]
check("BAND_Z 순서: 바닥 → 발목 → 무릎 → 허벅지 → 허리 → 어깨 → 상투",
      names == ["바닥(빨강)", "발목(보라)", "무릎(파랑)", "허벅지(주황)", "허리(검정)", "어깨(초록)", "상투(빨강)"], names)
check("BAND_Z z값 오름차순", all(a < b for a, b in zip(zs, zs[1:])), zs)
check("바닥 z = -1.62", zs[names.index("바닥(빨강)")] == -1.62, zs)
check("발목 z = -1.10", zs[names.index("발목(보라)")] == -1.10, zs)
check("발목 z > 바닥 z", zs[names.index("발목(보라)")] > zs[names.index("바닥(빨강)")], zs)

# ── 4. describe_price_zone 구간 판정 ────────────────────────────────────
sys.modules.pop("app_module", None)
import importlib.util

spec = importlib.util.spec_from_file_location("app_module", "app.py")
# import 하면 페이지가 실행되므로, 함수 정의만 잘라 실행
fn_src = src[src.index("def describe_price_zone"):src.index("def enrich_scan_with_finance")]
ns = {"np": np, "pd": pd, "BAND_Z": [(n, z, "", 0, "") for n, z in z_lines]}
exec(fn_src, ns)
describe_price_zone = ns["describe_price_zone"]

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
    (90, "바닥 이하"),
    (110, "바닥 ~ 발목 사이"),
    (150, "발목 ~ 무릎 사이"),
    (230, "무릎 ~ 허벅지 사이"),
    (300, "허벅지 ~ 허리 사이"),
    (350, "허리 ~ 어깨 사이"),
    (400, "어깨 ~ 상투 사이"),
    (500, "상투 이상"),
]
for price, want in cases:
    got = describe_price_zone(price, row)
    check(f"describe_price_zone({price}) == {want}", got == want, got)

# ── 5. 스캐너 단계 문구 ─────────────────────────────────────────────────
check(
    "차트 기본 구간 문구가 '바닥(빨강) 이하'",
    'zone = "바닥(빨강) 이하"' in src,
)
check("Y축 최저값 기준이 바닥(빨강)", 'view["바닥(빨강)"].min()' in src)
check("남은 '발목(보라) 이하' 문구 없음", "발목(보라) 이하" not in src)

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
