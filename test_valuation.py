"""3시나리오 적정주가 계산기·보조 지표 검증.

1) 순수 함수 단위 테스트 (annual_cagr, estimate_share_count, parse_krw_amount,
   scenario_valuation, scenario_defaults) — app.py에서 함수 정의만 잘라 실행
2) Streamlit AppTest로 실제 앱을 띄워 비관/기본/낙관 표가 계산식대로 나오는지 확인

실행: python3 test_valuation.py
"""
import re
import sys

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def close(a, b, tol=0.01):
    return abs(a - b) <= tol * max(1.0, abs(b))


# ── 1. 순수 함수 ────────────────────────────────────────────────────────
src = open("app.py", encoding="utf-8").read()
fn_src = src[src.index("def annual_cagr"):src.index("def describe_price_zone")]
ns = {"np": np, "pd": pd, "re": re}
exec(fn_src, ns)

cagr = ns["annual_cagr"]
shares_of = ns["estimate_share_count"]
parse_krw = ns["parse_krw_amount"]
valuate = ns["scenario_valuation"]
defaults_of = ns["scenario_defaults"]

check("annual_cagr 100→121 (2년) = 10%", close(cagr(100, 121, 2), 10.0), cagr(100, 121, 2))
check("annual_cagr 100→81 (2년) = -10%", close(cagr(100, 81, 2), -10.0), cagr(100, 81, 2))
check("annual_cagr 0 이하는 NaN", np.isnan(cagr(0, 100, 1)) and np.isnan(cagr(100, 0, 1)))
check("annual_cagr 연수 0이면 NaN", np.isnan(cagr(100, 121, 0)))

check("estimate_share_count 1,000억·EPS 5,000원 = 2,000만주",
      close(shares_of(1000, 5000), 2e7), shares_of(1000, 5000))
check("estimate_share_count 적자면 NaN", np.isnan(shares_of(-100, 5000)) and np.isnan(shares_of(100, -5)))

check("parse_krw_amount '2조 2,162억' = 22,162억", close(parse_krw("2조 2,162억"), 22162), parse_krw("2조 2,162억"))
check("parse_krw_amount '1,178조 251억' = 11,780,251억",
      close(parse_krw("1,178조 251억"), 11780251), parse_krw("1,178조 251억"))
check("parse_krw_amount '5,000억' = 5,000억", close(parse_krw("5,000억"), 5000), parse_krw("5,000억"))
check("parse_krw_amount 빈 문자열 = NaN", np.isnan(parse_krw("")))

# 매출 기준: 1,000억 × 1.1² = 1,210억, 영업이익률 20% → 242억, 전환율 70% → 169.4억
r = valuate(1000, 10, 20, 15, 0.7, 1e7, 1000)
check("매출 기준 매출액 1,210억", close(r["매출액"], 1210), r["매출액"])
check("매출 기준 영업이익 242억", close(r["영업이익"], 242), r["영업이익"])
check("매출 기준 EPS 1,694원", close(r["EPS"], 1694), r["EPS"])
check("매출 기준 목표주가 25,410원", close(r["목표주가"], 25410), r["목표주가"])
check("매출 기준 상승여력 +2,441%", close(r["상승여력"], 2441.0), r["상승여력"])
check("매출 기준 2년 뒤 시총 2,541억", close(r["시가총액"], 2541), r["시가총액"])

# TTM 기준: EPS 1,000 × 1.1² = 1,210 → ×15 = 18,150원
t = valuate(np.nan, 10, np.nan, 15, np.nan, 1e7, 10000, base_eps=1000)
check("TTM 기준 매출·영업이익은 NaN", np.isnan(t["매출액"]) and np.isnan(t["영업이익"]))
check("TTM 기준 EPS 1,210원", close(t["EPS"], 1210), t["EPS"])
check("TTM 기준 목표주가 18,150원", close(t["목표주가"], 18150), t["목표주가"])
check("TTM 기준 상승여력 +81.5%", close(t["상승여력"], 81.5), t["상승여력"])

# 적자·결측 방어
bad = valuate(np.nan, 10, np.nan, 15, 0.7, 1e7, 1000, base_eps=-100)
check("적자 TTM은 목표주가 NaN", np.isnan(bad["목표주가"]))
miss = valuate(1000, 10, 20, 15, np.nan, 1e7, 1000)
check("전환율 결측이면 EPS NaN", np.isnan(miss["EPS"]))

d = defaults_of(10, 5, 20, 15)
check("기본 성장률 = 컨센서스 10%", d["기본"]["성장률"] == 10.0, d)
check("비관 성장률 2%", d["비관"]["성장률"] == 2.0, d)
check("낙관 성장률 22%", d["낙관"]["성장률"] == 22.0, d)
check("기본 목표 PER 15", d["기본"]["목표PER"] == 15.0, d)
check("비관 PER < 기본 PER < 낙관 PER",
      d["비관"]["목표PER"] < d["기본"]["목표PER"] < d["낙관"]["목표PER"], d)
d2 = defaults_of(np.nan, np.nan, np.nan, np.nan)
check("값이 모두 없어도 기본치 생성", d2["기본"]["목표PER"] > 0, d2)

# ── 2. 앱 화면 ──────────────────────────────────────────────────────────
def scenario_table(at):
    for df in at.dataframe:
        if "구분" in list(df.value.columns):
            return df.value
    return None


def to_num(s):
    return float(str(s).replace(",", "").replace("%", "").replace("+", "").replace("억원", "").replace("원", ""))


for query in ["삼성전자", "신세계"]:
    at = AppTest.from_file("app.py", default_timeout=300).run()
    next(t for t in at.text_input if t.label == "종목명·종목코드·지수").set_value(query).run()
    check(f"[{query}] 앱 실행 예외 없음", not at.exception, [e.value for e in at.exception])
    tbl = scenario_table(at)
    check(f"[{query}] 3시나리오 표 존재", tbl is not None and len(tbl) == 3)
    if tbl is None or len(tbl) != 3:
        continue
    print(tbl.to_string(index=False))
    check(f"[{query}] 행 순서 비관·기본·낙관", tbl["구분"].tolist() == ["비관", "기본", "낙관"], tbl["구분"].tolist())
    targets = [to_num(v) for v in tbl["목표주가(원)"]]
    check(f"[{query}] 목표주가 비관 < 기본 < 낙관", targets[0] < targets[1] < targets[2], targets)
    for _, row in tbl.iterrows():
        eps, per, target = to_num(row["예상 EPS(원)"]), to_num(row["목표 PER(배)"]), to_num(row["목표주가(원)"])
        check(f"[{query}/{row['구분']}] 목표주가 = EPS × PER",
              close(target, eps * per, 0.005), f"{eps} × {per} = {eps * per}, 표 {target}")
        check(f"[{query}/{row['구분']}] 차트 위치 표시", str(row["차트 위치"]).strip() != "")
    # 기본 시나리오 카드 = 표의 기본 행
    cards = {m.label: m.value for m in at.metric}
    base_target = to_num(tbl.loc[tbl["구분"] == "기본", "목표주가(원)"].iloc[0])
    card_target = to_num(cards.get("기본 시나리오 목표주가", "nan"))
    check(f"[{query}] 기본 카드 목표주가 = 표 값", close(card_target, base_target, 0.001),
          f"카드 {card_target}, 표 {base_target}")
    check(f"[{query}] 2년 뒤 시가총액 카드 존재", "2년 뒤 예상 시가총액" in cards, list(cards))
    # 재무 안정성 지표 카드
    for label in ["부채비율", "당좌비율", "유보율", "지배주주순이익 비중", "영업이익→지배순이익"]:
        check(f"[{query}] '{label}' 지표 카드", label in cards, list(cards))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
