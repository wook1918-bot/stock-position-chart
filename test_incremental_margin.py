"""증분 영업이익률(Δ영업이익 ÷ Δ매출)과 정성 체크리스트 12·13 검증.

1) 순수 함수 incremental_op_margin 단위 테스트
   — 매출 증가/감소, 영업이익 증가/감소(음수 증분), 0 나누기, NaN·None, 적자
2) fetch_finance_summary의 최근 2개 연속 확정 실적 선택(컨센서스(E) 제외·연속 연도·데이터 부족)
   — 네이버 응답을 흉내 낸 가짜 JSON으로 확인
3) app.py 정성 체크리스트에 12·13번 항목과 최근 사례(푸드웰, 에이피알·실리콘투)가 들어갔는지
4) Streamlit AppTest: 화면에 증분 영업이익률 카드·캡션이 뜨는지

실행: python3 test_incremental_margin.py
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


def close(a, b, tol=0.01):
    return abs(a - b) <= tol * max(1.0, abs(b))


# ── 1. 순수 함수 ────────────────────────────────────────────────────────
src = open("app.py", encoding="utf-8").read()
fn_src = src[src.index("def annual_cagr"):src.index("def describe_price_zone")]
ns = {"np": np, "pd": pd}
exec(fn_src, ns)
inc_fn = ns["incremental_op_margin"]

# 매출 증가 + 영업이익 증가: Δ매출 200 → Δ영업이익 40 = 20%
r = inc_fn(1000, 100, 1200, 140, "2024", "2025")
check("증가 계산 존재", r is not None)
check("증가 증분 영업이익률 20.0%", close(r["pct"], 20.0), r["pct"])
check("증가 매출 100원당 영업이익 +20.0원", close(r["per_100"], 20.0), r["per_100"])
check("증가 방향 up", r["direction"] == "up", r["direction"])
check("증가 문장 표기", r["text"] == "매출 +100원당 영업이익 +20.0원 (증분 영업이익률 +20.0%)", r["text"])
check("증가 연도 라벨", r["prev_label"] == "2024" and r["label"] == "2025")
check("증가 증감액", close(r["rev_delta"], 200) and close(r["op_delta"], 40), r)

# 매출 증가 + 영업이익 감소(음수 증분): 매출 +100원당 영업이익 -3.2원
r = inc_fn(1000, 100, 1100, 96.8)
check("음수 증분 -3.2%", close(r["pct"], -3.2), r["pct"])
check("음수 증분 per_100 -3.2원", close(r["per_100"], -3.2), r["per_100"])
check("음수 증분 문장", r["text"] == "매출 +100원당 영업이익 -3.2원 (증분 영업이익률 -3.2%)", r["text"])

# 매출 감소 + 영업이익 감소: Δ매출 -100 → Δ영업이익 -30. 한계이익률은 +30%
r = inc_fn(1000, 100, 900, 70)
check("감소 계산 존재", r is not None)
check("감소 방향 down", r["direction"] == "down", r["direction"])
check("감소 증분 영업이익률 +30.0%", close(r["pct"], 30.0), r["pct"])
check("감소 매출 -100원당 영업이익 -30.0원", close(r["per_100"], -30.0), r["per_100"])
check("감소 문장 표기", r["text"] == "매출 감소 100원당 영업이익 -30.0원 (증분 영업이익률 +30.0%)", r["text"])

# 매출 감소 + 영업이익 증가(비용 절감): Δ매출 -100 → Δ영업이익 +20. 한계이익률 -20%
r = inc_fn(1000, 100, 900, 120)
check("감소·이익증가 증분 -20.0%", close(r["pct"], -20.0), r["pct"])
check("감소·이익증가 per_100 +20.0원", close(r["per_100"], 20.0), r["per_100"])

# 적자에서 적자 축소도 계산된다: Δ매출 100 → Δ영업이익 +30 = 30%
r = inc_fn(1000, -50, 1100, -20)
check("적자 축소 증분 +30.0%", r is not None and close(r["pct"], 30.0), r)

# 실제 사례 값: 에이피알 3분기 Δ매출 3,872억·Δ영업이익 655억 → 16.9%
r = inc_fn(0, 0, 3872, 655)
check("에이피알 사례 16.9%", close(r["pct"], 16.9, 0.01), r["pct"])
r = inc_fn(0, 0, 1250, 65)
check("실리콘투 사례 5.2%", close(r["pct"], 5.2, 0.01), r["pct"])

# 0 나누기·데이터 부족
check("Δ매출 0이면 None", inc_fn(1000, 100, 1000, 150) is None)
check("NaN이면 None", inc_fn(np.nan, 100, 1200, 140) is None and inc_fn(1000, np.nan, 1200, 140) is None)
check("None이면 None", inc_fn(None, 100, 1200, 140) is None)
check("문자열이면 None", inc_fn("abc", 100, 1200, 140) is None)

# ── 2. fetch_finance_summary 연도 선택 ─────────────────────────────────
fs_src = src[src.index("@st.cache_data(ttl=3600)\ndef fetch_finance_summary"):
             src.index("@st.cache_data(ttl=3600)\ndef fetch_market_snapshot")]


class _FakeSt:
    def cache_data(self, *args, **kwargs):
        return lambda f: f


def make_payload(years, rev, op, eps, consensus):
    """네이버 finance/annual 응답과 같은 모양의 가짜 JSON."""
    tr = [
        {"key": f"{y}12", "title": f"{y}.12.", "isConsensus": "Y" if c else "N"}
        for y, c in zip(years, consensus)
    ]
    def cell(v):
        return {"value": "-" if v is None else f"{v:,.0f}", "cx": "minus" if (v is not None and v < 0) else None}
    cols = lambda vals: {f"{y}12": cell(v) for y, v in zip(years, vals)}
    rows = [
        {"title": "매출액", "columns": cols(rev)},
        {"title": "영업이익", "columns": cols(op)},
        {"title": "EPS", "columns": cols(eps)},
        {"title": "지배주주순이익", "columns": cols([e * 1 for e in eps])},
    ]
    return {"financeInfo": {"trTitleList": tr, "rowList": rows}}


class _FakeResp:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


def run_summary(payload, code="000000"):
    fake_requests = type("R", (), {"get": staticmethod(lambda *a, **k: _FakeResp(payload))})
    fns = {
        "st": _FakeSt(), "np": np, "pd": pd, "requests": fake_requests,
        "HEADERS": {}, "is_index": lambda c: False,
        "_FIN_ROWS": [
            ("매출액", "매출액(억원)", "{:,.0f}"), ("영업이익", "영업이익(억원)", "{:,.0f}"),
            ("영업이익률", "영업이익률(%)", "{:.2f}"), ("당기순이익", "당기순이익(억원)", "{:,.0f}"),
            ("지배주주순이익", "지배주주순이익(억원)", "{:,.0f}"), ("비지배주주순이익", "비지배주주순이익(억원)", "{:,.0f}"),
            ("순이익률", "순이익률(%)", "{:.2f}"), ("ROE", "ROE(%)", "{:.2f}"),
            ("부채비율", "부채비율(%)", "{:.2f}"), ("당좌비율", "당좌비율(%)", "{:.2f}"),
            ("유보율", "유보율(%)", "{:,.0f}"), ("EPS", "EPS(원)", "{:,.0f}"),
            ("PER", "PER(배)", "{:.2f}"), ("BPS", "BPS(원)", "{:,.0f}"),
            ("PBR", "PBR(배)", "{:.2f}"), ("주당배당금", "주당배당금(원)", "{:,.0f}"),
        ],
    }
    to_num_src = src[src.index("def _to_num"):src.index("@st.cache_data(ttl=3600)\ndef fetch_finance_summary")]
    exec(to_num_src, fns)
    exec(fn_src, fns)  # annual_cagr, incremental_op_margin, estimate_share_count
    exec(fs_src, fns)
    return fns["fetch_finance_summary"](code)


# 2022·2023·2024 실적 + 2025(E) 컨센서스: (E)를 빼고 2024 vs 2023을 쓴다
fin = run_summary(make_payload(
    [2022, 2023, 2024, 2025], [1000, 1100, 1300, 9999], [100, 120, 160, 9000], [100, 110, 130, 999],
    [False, False, False, True],
))
inc = fin["incremental"]
check("연도 선택: 2025(E) 제외하고 2024 vs 2023", inc is not None and inc["label"] == "2024" and inc["prev_label"] == "2023", inc)
check("연도 선택: Δ매출 200·Δ영업이익 40 → 20%", inc is not None and close(inc["pct"], 20.0), inc)

# 매출 증감 0이면 None
fin = run_summary(make_payload(
    [2022, 2023, 2024], [1000, 1200, 1200], [100, 150, 170], [100, 110, 120], [False, False, False],
))
check("Δ매출 0이면 incremental None", fin["incremental"] is None, fin["incremental"])

# 확정 실적 1개뿐이면 None
fin = run_summary(make_payload(
    [2024, 2025], [1300, 9999], [160, 9000], [130, 999], [False, True],
))
check("확정 실적 1개뿐이면 None", fin["incremental"] is None, fin["incremental"])

# 최근 확정 연도에 영업이익이 없으면 그 직전 연속 쌍(2023 vs 2022)을 쓴다
fin = run_summary(make_payload(
    [2022, 2023, 2024], [1000, 1200, 1400], [100, 150, None], [100, 110, 120], [False, False, False],
))
inc = fin["incremental"]
check("영업이익 결측 연도는 건너뛰고 직전 연속 쌍", inc is not None and inc["label"] == "2023" and inc["prev_label"] == "2022", inc)
check("건너뛴 쌍 계산: Δ매출 200·Δ영업이익 50 → 25%", inc is not None and close(inc["pct"], 25.0), inc)

# 연도가 떨어져 있으면(불연속) 계산하지 않는다
fin = run_summary({
    "financeInfo": {
        "trTitleList": [
            {"key": "202212", "title": "2022.12.", "isConsensus": "N"},
            {"key": "202412", "title": "2024.12.", "isConsensus": "N"},
        ],
        "rowList": [
            {"title": "매출액", "columns": {"202212": {"value": "1,000"}, "202412": {"value": "1,400"}}},
            {"title": "영업이익", "columns": {"202212": {"value": "100"}, "202412": {"value": "170"}}},
            {"title": "EPS", "columns": {"202212": {"value": "100"}, "202412": {"value": "120"}}},
        ],
    }
})
check("불연속 연도면 None", fin["incremental"] is None, fin["incremental"])

# ── 3. 정성 체크리스트 문구 ─────────────────────────────────────────────
for needle in [
    "**12. 성장 기여도와 핵심 비용률**",
    "매출 *증가분*이 어느 지역·제품·사업부에서 나오는지",
    "광고선전비율(매출 대비 %) 추이와 유입 고객의 재구매 여부",
    "운반비율(운반비 증가액 vs 영업이익 증가액)과 매출총이익률(GPM)",
    "증분 영업이익률(Δ영업이익 ÷ Δ매출)이 기존 영업이익률보다 낮아지고 있다면",
    "**13. 영업현금흐름 착시·FCF·감가상각비**",
    "기말 출고·결제 타이밍",
    "**잉여현금흐름(FCF)**이 전년 대비 실제로 늘었는가?",
    "감가상각비 증가를 감당하고도 영업이익이 늘어나는 구조인가?",
    "푸드웰(2026-12-21): 해외 매출 비중은 약 31%지만 3분기 매출 증가분의 약 89%가 해외에서 발생",
    "FCF는 36억 원 감소(122.2억→86.3억 원)",
    "에이피알·실리콘투(2026-12-21): 3분기 전년비 매출 100원 증가당 영업이익 증가는 에이피알 16.9원",
    "실리콘투 5.2원(매출 +1,250억·영익 +65억)",
    "광고선전비율 17.46%→20.95%(674억→1,619억 원, 환율 영향 병존)",
    "운반비 +71억 원(60억→132억 원)·매출총이익률 31.56%→28.70%",
]:
    check(f"체크리스트 문구: {needle[:34]}", needle in src)

# 기존 1~11번 유지, 안랩 어깨 마커 관련 변경 없음
for n in range(1, 12):
    check(f"기존 체크리스트 {n}번 유지", f"**{n}. " in src)
check("12번은 11번 뒤·사례 앞", src.index("**11. 반복 매출") < src.index("**12. 성장 기여도") < src.index("**13. 영업현금흐름") < src.index("> 최근 글에서 실제로 적용된 예"))
check("안랩 어깨 마커 문구 추가 없음", "어깨 터치" not in src and "어깨 상투" not in src)

# ── 4. Streamlit AppTest ────────────────────────────────────────────────
at = AppTest.from_file("app.py", default_timeout=300).run()
next(t for t in at.text_input if t.label == "종목명·종목코드·지수").set_value("삼성전자").run()
check("앱 실행 예외 없음", not at.exception, [e.value for e in at.exception])
cards = {m.label: m.value for m in at.metric}
inc_label = next((k for k in cards if k.startswith("증분 영업이익률 (")), None)
check("증분 영업이익률 카드 존재", inc_label is not None, list(cards))
if inc_label:
    print(f"  {inc_label}: {cards[inc_label]}")
    val = cards[inc_label]
    check("증분 영업이익률 값 형식(+/- %)", isinstance(val, str) and val.endswith("%") and val[0] in "+-", val)
    per_label = next((k for k in cards if "100원당 영업이익" in k), None)
    check("100원당 영업이익 카드 존재", per_label is not None, list(cards))
    if per_label:
        print(f"  {per_label}: {cards[per_label]}")
        check("100원당 영업이익 값 형식(원)", cards[per_label].endswith("원"), cards[per_label])
    check("매출 증감 카드 존재", "매출 증감" in cards and "억원" in cards["매출 증감"], cards.get("매출 증감"))
    check("영업이익 증감 카드 존재", "영업이익 증감" in cards and "억원" in cards["영업이익 증감"], cards.get("영업이익 증감"))
caps = " ".join(c.value for c in at.caption)
check("증분 영업이익률 캡션 안내", "증분 영업이익률 = Δ영업이익 ÷ Δ매출 × 100" in caps)
check("체크리스트 12·13번 화면 표시", "12. 성장 기여도와 핵심 비용률" in caps or any("13. 영업현금흐름" in m.value for m in at.markdown))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
