"""'📝 댕기왕자 무릎 아래 종목' 탭·데이터 정합성 테스트.

1) data/deekelly_below_knee.json 검증: 기간(2026-09-03~2026-12-03)·필수 필드·
   종목코드 6자리·블로그 URL 형식·위치 구분 값·중복 종목·history 형식
2) app.py의 순수 함수(filter_deekelly_items / deekelly_rows) 단위 테스트
3) Streamlit AppTest: 마지막 탭 생성, 메인 표 15종목·참고 표 8종목,
   위치 구분 필터('무릎 아래' → 10종목), 검색, 현재가·무릎 대비 캡션

실행: python3 test_deekelly_list.py
"""
import json
import re
import sys

import pandas as pd
from streamlit.testing.v1 import AppTest

FAILS = []
DATA_PATH = "data/deekelly_below_knee.json"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" :: {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# ── 1. 데이터 파일 검증 ─────────────────────────────────────────────────
data = json.load(open(DATA_PATH, encoding="utf-8"))
items = data["items"]
boundary = data["boundary_items"]
indices = data["index_items"]

check("기간 시작 2026-09-03", data["window_start"] == "2026-09-03", data["window_start"])
check("기간 끝 2026-12-03", data["window_end"] == "2026-12-03", data["window_end"])
check("무릎 아래 종목 15개", len(items) == 15, str(len(items)))
check("참고(무릎 위) 종목 8개", len(boundary) == 8, str(len(boundary)))
check("지수 항목 2개", len(indices) == 2, str(len(indices)))

URL_RE = re.compile(r"^https://blog\.naver\.com/deekelly/\d+$")
REQ = ["date", "name", "code", "market", "zone_group", "zone", "quote", "upside", "summary", "title", "url", "history"]
ZONES = {"바닥", "발목", "무릎 아래"}

for r in items:
    tag = r.get("name", "?")
    missing = [k for k in REQ if k not in r]
    check(f"{tag} 필수 필드", not missing, str(missing))
    check(f"{tag} 작성일 범위", data["window_start"] <= r["date"] <= data["window_end"], r["date"])
    check(f"{tag} 종목코드 6자리", re.fullmatch(r"\d{6}", r["code"]) is not None, r["code"])
    check(f"{tag} URL 형식", URL_RE.match(r["url"]) is not None, r["url"])
    check(f"{tag} 위치 구분 값", r["zone_group"] in ZONES, r["zone_group"])
    check(f"{tag} 원문 인용 존재", len(r["quote"]) >= 10, r["quote"][:20])
    check(f"{tag} 요약·상승여력 채움", bool(r["summary"].strip()) and bool(r["upside"].strip()))
    check(f"{tag} history 날짜/URL", all(URL_RE.match(h["url"]) and h["date"] for h in r["history"]))

names = [r["name"] for r in items]
check("종목 중복 없음(최신 글 대표)", len(names) == len(set(names)), str([n for n in names if names.count(n) > 1]))
check("참고 종목과 본 목록 중복 없음", not (set(names) & {r["name"] for r in boundary}))
check(
    "위치 구분별 개수(바닥1·발목4·무릎아래10)",
    [sum(1 for r in items if r["zone_group"] == z) for z in ["바닥", "발목", "무릎 아래"]] == [1, 4, 10],
    str([sum(1 for r in items if r["zone_group"] == z) for z in ["바닥", "발목", "무릎 아래"]]),
)
check(
    "참고 종목 zone에 무릎 위 취지 표기",
    all(any(k in r["zone"] for k in ("무릎 위", "무릎 통과", "허벅지", "상투")) for r in boundary),
    str([r["zone"] for r in boundary]),
)

# ── 2. app.py 순수 함수 단위 테스트 ─────────────────────────────────────
from pathlib import Path


class _FakeSt:
    def cache_data(self, *args, **kwargs):
        return lambda f: f


src = open("app.py", encoding="utf-8").read()
fn_src = src[src.index("DEEK_DATA_PATH = "):src.index("@st.cache_data(ttl=600, show_spinner=False)\ndef deekelly_current_position")]
ns = {"json": json, "Path": Path, "st": _FakeSt(), "__file__": str(Path("app.py").resolve())}
exec(fn_src, ns)
filter_fn = ns["filter_deekelly_items"]
rows_fn = ns["deekelly_rows"]

check("필터 전체 15", len(filter_fn(items)) == 15)
check("필터 바닥·발목 5", len(filter_fn(items, "바닥·발목")) == 5, str(len(filter_fn(items, "바닥·발목"))))
check("필터 무릎 아래 10", len(filter_fn(items, "무릎 아래")) == 10)
check("필터 바닥 1", [r["name"] for r in filter_fn(items, "바닥")] == ["하나기술"])
check("검색 '현대' 3", [r["name"] for r in filter_fn(items, "", "현대")] == ["현대차", "현대무벡스", "현대오토에버"])
check("검색 코드 '005380'", [r["name"] for r in filter_fn(items, "", "005380")] == ["현대차"])
check("검색 + 위치 구분 조합", len(filter_fn(items, "무릎 아래", "현대")) == 2)

rows = rows_fn(items)
cols = list(rows[0].keys())
check(
    "표 컬럼 10개(작성일·종목명·코드·시장·위치·구분·상승여력·요약·제목·원문)",
    cols == ns["DEEK_COLUMNS"],
    str(cols),
)
check("history는 요약에 병기", "이전 글" in rows_fn([r for r in items if r["name"] == "현대차"])[0]["핵심 요약"])

# ── 3. Streamlit AppTest ────────────────────────────────────────────────
at = AppTest.from_file("app.py", default_timeout=300).run()
check("앱 실행 예외 없음", not at.exception, [e.message for e in at.exception])
# 상단 탭 바는 st.radio(key="active_tab")이고 선택한 화면만 그린다
tab_radio = [r for r in at.radio if r.key == "active_tab"]
labels = list(tab_radio[0].options) if tab_radio else []
check("탭 4개(매수 구간 스캐너 탭 추가)", len(labels) == 4, str(labels))
check(
    "마지막 탭 이름",
    labels and labels[-1] == "📝 댕기왕자 무릎 아래 종목",
    labels[-1] if labels else "none",
)
if tab_radio:
    tab_radio[0].set_value("📝 댕기왕자 무릎 아래 종목").run()
check("댕기왕자 탭 전환 예외 없음", not at.exception, [e.message for e in at.exception])

main_tables = [d.value for d in at.dataframe if "블로그 위치" in list(d.value.columns) and "위치 구분" in list(d.value.columns)]
check("블로그 종목 표 1개", len(main_tables) == 1, str(len(main_tables)))
if main_tables:
    tbl = main_tables[0]
    check("표 15행", len(tbl) == 15, str(len(tbl)))
    check("표 URL 열 링크 형식", all(URL_RE.match(u) for u in tbl["원문"]))
    check("표 첫 행 = 최신(에스엠)", tbl.iloc[0]["종목명"] == "에스엠", str(tbl.iloc[0].to_dict()))

ref_tables = [d.value for d in at.dataframe if "블로그 위치" in list(d.value.columns) and "위치 구분" not in list(d.value.columns)]
check("참고(무릎 위) 표 1개·8행", len(ref_tables) == 1 and len(ref_tables[0]) == 8, str([len(t) for t in ref_tables]))

caps = " ".join(c.value for c in at.caption)
check("기준 기간 안내", "2026-09-03" in caps and "2026-12-03" in caps)
check("현재가·무릎 대비 캡션", "무릎 대비" in caps and "현재가" in caps)

picks = [s for s in at.selectbox if s.label == "위치 구분"]
check("위치 구분 필터 존재", len(picks) == 1)
if picks:
    picks[0].select("무릎 아래")
    at.run()
    check("무릎 아래 필터 실행 예외 없음", not at.exception, [e.message for e in at.exception])
    filtered = [d.value for d in at.dataframe if "블로그 위치" in list(d.value.columns) and "위치 구분" in list(d.value.columns)]
    check("무릎 아래 필터 10행", len(filtered) == 1 and len(filtered[0]) == 10, str([len(t) for t in filtered]))

print()
print("실패:", FAILS if FAILS else "없음")
sys.exit(1 if FAILS else 0)
