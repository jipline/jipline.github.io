#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""양천·강서·은평·서대문·마포·영등포·구로·금천·관악·동작·서초·강남·송파·강동·도봉·강북·성북·노원·중랑·광진·동대문·성동·용산·종로·중구·부천·광명 통합 경매지도 — 법원경매정보(courtauction.go.kr) 매일 자동 갱신.

순수 Python 표준 라이브러리만 사용 (pip/Playwright 의존성 0, API 키 평문 없음).

  python3 scripts/update_auction_data.py                 # 실제 갱신 (data/*.json + manifest.json)
  python3 scripts/update_auction_data.py --dry-run       # 조회·재판정·비교만 하고 저장소 파일은 쓰지 않음
  python3 scripts/update_auction_data.py --dry-run --only bucheon --out-dir /tmp/auction_out
  python3 scripts/update_auction_data.py --self-check    # 네트워크 없이 기존 데이터로 판정 로직만 검증
  python3 scripts/update_auction_data.py --rejudge       # (네트워크 수집 없이) 지번 좌표 캐시 기준으로 기존 데이터 좌표·판정·집계 재계산

좌표·판정 원칙 (2026-12-26 확정 — 신규 지역에도 예외 없이 적용)
  * 좌표는 지번 주소 기반(카카오 지번 조회)을 무조건 1순위로 쓴다. 조회 결과는 로컬 캐시(scripts/geocode_cache.json · .gitignore, 저장소 비공개)에만 쌓고,
    주소검색응답이 REGION_ADDR(지번) + 같은 동 + 본번·부번·산 일치일 때만 채택한다.
  * 지번 좌표를 확정하지 못하면 법원 좌표를 임시 표시용으로만 쓰고 coordNeedsCheck=true 로 남긴다(확정 판정 금지).
  * 지번 좌표가 공개 경계에서 5m 이내(안쪽 깊이 또는 인접 거리)면 checkKind='boundary' 로 '경계 확인 필요'.
  * 확인 필요(check=true) 물건은 inside/near/outside 집계·필터에서 별도(check)로 세고 total = inside+near+outside+check.
  * 매일 갱신 때 새 지번은 KAKAO_REST_API_KEY 가 있으면 카카오 주소검색으로 조회해 캐시에 추가한다.

동작 요약
  1) 매각예정물건(PGJ157M01)   오늘+15일 ~ 오늘+60일  → 양천·강서·부천
  2) 물건상세검색(PGJ151F01)   오늘 ~ 오늘+14일        → 양천·강서·부천 (서울은 보통 0건, 부천은 첫 기일 물건)
     * 기존 build_bucheon_items.py / build_gangseo_full13.py 와 같은 두 구간을 그대로 사용한다.
  3) 정비구역 zones 는 100% 보존하고 경매 items 만 교체한 뒤, 기존 판정 로직 그대로 재계산
     (구역 안 / 경계 60m 이내 인접 / 일반 + 참고 원 안·인접 + 교차(양천↔강서↔부천) 표시)
  4) 좌표: 기존 (saNo, mokmulSer) 캐시의 lat/lon 재사용(좌표 유실 0).
     신규 물건은 법원 좌표(xCordi·yCordi, EPSG:5186 중부원점 2010)를 순수 파이썬 TM 역변환으로 WGS84 변환.
     법원 좌표가 비어 있으면: 환경변수 KAKAO_REST_API_KEY(선택, GitHub Secrets)가 있으면 카카오 주소검색으로 보강,
     없으면 그 동의 기존 물건 중심점에 임시 배치하고 item["needsGeocode"]=True 로 표시 + 보고서에 기록.
  5) 안전 가드: 응답 실패(재시도 1회 후) · 구 전체 건수 50% 이상 급감 · 기존 8건 이상인 동의 건수 50% 이상 급감 ·
     물건상세검색 건수 50% 이상 급감 → 기존 파일을 덮어쓰지 않고 안전 중단(exit 1).
  6) 실전 낙찰용 키워드 자동 태깅: 목록 응답의 물건비고(mulBigo)에서 HUG(허그·주택도시보증공사), 대위변제, SGI(서울보증),
     HF(주택금융공사), LH(한국토지주택공사), 대항력포기(대항력 포기·임차권등기…포기·인수…없음·배당으로…소멸)를 찾아
     매칭된 물건에만 item["specialTags"](예: ["HUG", "대항력포기"]) · item["bigoSnippet"](비고 앞 120자)를 붙인다.
     — 매칭이 없으면 두 필드를 생략하므로 기존 스키마와 100% 호환된다.
"""
import copy
import http.cookiejar
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------------------ 경로 / 공통 상수
HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(REPO_ROOT, "data")
MANIFEST_PATH = os.path.join(DATA_DIR, "manifest.json")
GEOCODE_CACHE_PATH = os.path.join(HERE, "geocode_cache.json")   # 지번주소 → 좌표 캐시(카카오 지번 조회 결과 · 공개 저장소에 커밋하지 않음 / 없으면 기존 데이터 좌표 유지)
BOUNDARY_CHECK_M = 5.0   # 지번 좌표가 공개 경계(또는 인접 판정 거리)에서 이 거리(m) 이내면 '경계 확인 필요'로 표시(확정 판정 제외)

KST = timezone(timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HOME_URL = "https://www.courtauction.go.kr/"
WARM_SCHED_URL = "https://www.courtauction.go.kr/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ157M00.xml&pgjId=157M00"
WARM_DETAIL_URL = "https://www.courtauction.go.kr/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml&pgjId=151F00"
POST_URL = "https://www.courtauction.go.kr/pgj/pgjsearch/searchControllerMain.on"

TIMEOUT = 20           # 요청 타임아웃(초)
SLEEP_SECONDS = 1.3    # 요청 간 대기(초) — 1~2초
PAGE_SIZE = 40         # 법원 API 최대 페이지 크기 (100 으로 보내면 HTTP 400)

NEAR_METERS = 60.0     # 경계 60m 이내 = 인접
REF_NEAR_METERS = 60.0
SAFETY_DROP_RATIO = 0.5   # 기존 대비 50% 이상 급감 → 중단
SAFETY_DONG_MIN_OLD = 8   # 동별 가드는 기존 건수가 이 값 이상인 동에만 적용

SRC_NOTE = "대법원 법원경매정보 courtauction.go.kr"

# ------------------------------------------------------------------ 실전 낙찰용 키워드 자동 태깅 (HUG 대항력 포기 등)
# 법원 목록 API 응답의 물건비고(mulBigo) 한 필드에만 이런 문구가 내려온다(2026-12-25 실측: 다른 문자열 필드 0건).
# 그래서 상세조회(PGJ151F01 등) 없이 목록 응답만으로 태깅한다 — 추가 요청 0건.
#  1) 대항력포기 : 대항력 포기 / 임차권등기…포기 / 인수…없음 / 배당으로…소멸
#  2) HUG        : HUG / 허그 / 주택도시보증공사
#  3) 대위변제   : 대위변제
#  4) SGI        : SGI / 서울보증
#  5) HF         : HF / 주택금융공사
#  6) LH         : LH / 한국토지주택공사
TAG_RULES = [
    ("HUG", re.compile(r"HUG|허그|주택도시보증공사", re.I)),
    ("대위변제", re.compile(r"대위변제", re.I)),
    ("SGI", re.compile(r"SGI|서울보증", re.I)),
    ("HF", re.compile(r"\bHF\b|주택금융공사", re.I)),
    ("LH", re.compile(r"\bLH\b|한국토지주택공사", re.I)),
    ("대항력포기", re.compile(r"대항력\s*포기|임차권등기.*포기|인수.*없음|배당으로.*소멸")),
]
BIGO_SNIPPET_LEN = 120


def tag_special(bigo):
    """물건비고 문자열 → (specialTags, bigoSnippet). 매칭이 없으면 (None, None)."""
    if not bigo:
        return None, None
    tags = [name for name, rx in TAG_RULES if rx.search(bigo)]
    if not tags:
        return None, None
    return tags, bigo.strip()[:BIGO_SNIPPET_LEN]

# ------------------------------------------------------------------ 대상 3개 구 설정
# dongs: (dongKey, 법정동명, 짧은이름[, 부천 구])
GUS = [
    dict(
        key="yangcheon", name="양천구", short="양천", file="yangcheon.json",
        sido="서울특별시", sd="11", sggs=["470"], court="서울남부지방법원", courtCode="B000212",
        title="양천구 정비구역 · 경매물건 지도 (통합)",
        manifest_title="양천구 정비구역 · 경매물건 지도",
        judge="yangcheon",
        dongs=[("sinjeong", "신정동", "신정"), ("sinwol", "신월동", "신월"), ("mokdong", "목동", "목동")],
        aliases={},
    ),
    dict(
        key="gangseo", name="강서구", short="강서", file="gangseo.json",
        sido="서울특별시", sd="11", sggs=["500"], court="서울남부지방법원", courtCode="B000212",
        title="강서구 정비구역 · 경매물건 지도 (전체 · 13개 법정동)",
        manifest_title="강서구 정비구역 · 경매물건 지도",
        judge="gangseo",
        dongs=[("hwagok", "화곡동", "화곡"), ("deungchon", "등촌동", "등촌"), ("yeomchang", "염창동", "염창"),
               ("gonghang", "공항동", "공항"), ("balsan", "발산동", "발산"), ("banghwa", "방화동", "방화"),
               ("magok", "마곡동", "마곡"), ("gayang", "가양동", "가양"), ("gaehwa", "개화동", "개화"),
               ("gwahae", "과해동", "과해"), ("ogok", "오곡동", "오곡"), ("osoe", "오쇠동", "오쇠")],
        # 강서구 법정동 13개 중 내발산동·외발산동은 기존 데이터처럼 '발산동'(balsan) 하나로 묶는다.
        aliases={"내발산동": "balsan", "외발산동": "balsan"},
    ),
    dict(
        key="bucheon", name="부천시", short="부천", region="경기도", file="bucheon.json",
        sido="경기도", sd="41", sggs=["192", "194", "196"],   # 원미구 · 소사구 · 오정구
        court="인천지방법원 부천지원", courtCode="B000241",
        title="부천시 정비구역 · 경매물건 지도 (전체 · 24개 법정동)",
        manifest_title="부천시 정비구역 · 경매물건 지도",
        judge="bucheon",
        dongs=[("wonmi", "원미동", "원미", "원미구"), ("simgok", "심곡동", "심곡", "원미구"),
               ("chunui", "춘의동", "춘의", "원미구"), ("dodang", "도당동", "도당", "원미구"),
               ("yakdae", "약대동", "약대", "원미구"), ("sosa", "소사동", "소사", "원미구"),
               ("yeokgok", "역곡동", "역곡", "원미구"), ("jungdong", "중동", "중동", "원미구"),
               ("sangdong", "상동", "상동", "원미구"), ("sosabon", "소사본동", "소사본", "소사구"),
               ("simgokbon", "심곡본동", "심곡본", "소사구"), ("beombak", "범박동", "범박", "소사구"),
               ("goean", "괴안동", "괴안", "소사구"), ("songnae", "송내동", "송내", "소사구"),
               ("okgil", "옥길동", "옥길", "소사구"), ("gyesu", "계수동", "계수", "소사구"),
               ("ojeong", "오정동", "오정", "오정구"), ("yeowol", "여월동", "여월", "오정구"),
               ("jakdong", "작동", "작동", "오정구"), ("wonjong", "원종동", "원종", "오정구"),
               ("gogang", "고강동", "고강", "오정구"), ("daejang", "대장동", "대장", "오정구"),
               ("samjeong", "삼정동", "삼정", "오정구"), ("naedong", "내동", "내동", "오정구")],
        aliases={},
        zoneSource="부천시 정비사업 통합 홈페이지 표로보기(2026-12-25 조회, 197건) · 부천시 정비사업 추진현황(2026.6.30) · 2035 부천 노후계획도시 정비기본계획",
    ),
    dict(
        key="gwangmyeong", name="광명시", short="광명", region="경기도", file="gwangmyeong.json",
        sido="경기도", sd="41", sggs=["210"],   # 광명시 시군구코드 41210 (2026-12-26 응답 검증: 관할 수원지방법원 안산지원 B250826)
        court="수원지방법원 안산지원", courtCode="B250826",
        title="광명시 정비구역 · 경매물건 지도 (전체 · 8개 법정동)",
        manifest_title="광명시 정비구역 · 경매물건 지도",
        judge="gwangmyeong",
        dongs=[("gm_gwangmyeong", "광명동", "광명"), ("gm_cheolsan", "철산동", "철산"),
               ("gm_haan", "하안동", "하안"), ("gm_soha", "소하동", "소하"),
               ("gm_noonsa", "노온사동", "노온사"), ("gm_iljik", "일직동", "일직"),
               ("gm_gahak", "가학동", "가학"), ("gm_okgil", "옥길동", "옥길")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 광명시 41210 28개 폴리곤) · 광명시 정비사업 추진현황(2026.4.29) · 경기도 도시정비사업 추진현황(2026 2Q) · 경기도 가로주택정비사업 추진현황 · 광명시 고시공고·언론 보도",
    ),
    dict(
        key="siheung", name="시흥시", short="시흥", region="경기도", file="siheung.json",
        sido="경기도", sd="41", sggs=["390"],   # 시흥시 41390 (2026-12-26 응답 검증: 관할 수원지방법원 안산지원 B250826)
        court="수원지방법원 안산지원", courtCode="B250826",
        title="시흥시 정비구역 · 경매물건 지도 (전체 · 31개 법정동)",
        manifest_title="시흥시 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("sj_daeya", "대야동", "대야"), ("sj_sincheon", "신천동", "신천"), ("sj_bangsan", "방산동", "방산"),
               ("sj_po", "포동", "포"), ("sj_misan", "미산동", "미산"), ("sj_eunhaeng", "은행동", "은행"),
               ("sj_anhyun", "안현동", "안현"), ("sj_maehwa", "매화동", "매화"), ("sj_dochang", "도창동", "도창"),
               ("sj_geumi", "금이동", "금이"), ("sj_gwarim", "과림동", "과림"), ("sj_gyesu", "계수동", "계수"),
               ("sj_hwajeong", "화정동", "화정"), ("sj_neunggok", "능곡동", "능곡"), ("sj_hajung", "하중동", "하중"),
               ("sj_hasang", "하상동", "하상"), ("sj_gwangseok", "광석동", "광석"), ("sj_mulwang", "물왕동", "물왕"),
               ("sj_sanhyeon", "산현동", "산현"), ("sj_jonam", "조남동", "조남"), ("sj_nongok", "논곡동", "논곡"),
               ("sj_mokgam", "목감동", "목감"), ("sj_geomo", "거모동", "거모"), ("sj_gunja", "군자동", "군자"),
               ("sj_janghyeon", "장현동", "장현"), ("sj_janggok", "장곡동", "장곡"), ("sj_wolgot", "월곶동", "월곶"),
               ("sj_jeongwang", "정왕동", "정왕"), ("sj_jugyul", "죽율동", "죽율"), ("sj_mujinae", "무지내동", "무지내"),
               ("sj_baegot", "배곧동", "배곧")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 시흥시 41390 8개 폴리곤) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30) · 경기도 가로주택정비사업 추진현황(2026.8) · 시흥시 고시·공고",
    ),
    dict(
        key="anyang_manan", name="안양시 만안구", short="안양만안", region="경기도", file="anyang_manan.json",
        sido="경기도", sd="41", sggs=["171"],   # 안양시 만안구 41171 (2026-12-26 응답 검증: 관할 수원지방법원 안양지원 B000254)
        court="수원지방법원 안양지원", courtCode="B000254",
        title="안양시 만안구 정비구역 · 경매물건 지도 (전체 · 3개 법정동)",
        manifest_title="안양시 만안구 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("am_anyang", "안양동", "안양"), ("am_seoksu", "석수동", "석수"), ("am_pakdal", "박달동", "박달")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 안양시 41170 49개 피처 중 공개 경계 38곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30) · 경기도 가로주택정비사업 추진현황(2026.8) · 안양시 도시정비 누리집·고시공고",
    ),
    dict(
        key="anyang_dongan", name="안양시 동안구", short="안양동안", region="경기도", file="anyang_dongan.json",
        sido="경기도", sd="41", sggs=["173"],   # 안양시 동안구 41173 (관할 수원지방법원 안양지원 B000254)
        court="수원지방법원 안양지원", courtCode="B000254",
        title="안양시 동안구 정비구역 · 경매물건 지도 (전체 · 4개 법정동)",
        manifest_title="안양시 동안구 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("ad_bisan", "비산동", "비산"), ("ad_gwanyang", "관양동", "관양"), ("ad_pyeongchon", "평촌동", "평촌"), ("ad_hogye", "호계동", "호계")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 안양시 41170 49개 피처 중 공개 경계 38곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30) · 경기도 가로주택정비사업 추진현황(2026.8) · 안양시 도시정비 누리집·고시공고",
    ),
    dict(
        key="gunpo", name="군포시", short="군포", region="경기도", file="gunpo.json",
        sido="경기도", sd="41", sggs=["410"],   # 군포시 41410 (관할 수원지방법원 안양지원 B000254)
        court="수원지방법원 안양지원", courtCode="B000254",
        title="군포시 정비구역 · 경매물건 지도 (전체 · 9개 법정동)",
        manifest_title="군포시 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("gp_dang", "당동", "당"), ("gp_dangjeong", "당정동", "당정"), ("gp_bugok", "부곡동", "부곡"),
               ("gp_sanbon", "산본동", "산본"), ("gp_geumjeong", "금정동", "금정"), ("gp_dundae", "둔대동", "둔대"),
               ("gp_sokdal", "속달동", "속달"), ("gp_daeyami", "대야미동", "대야미"), ("gp_domagyo", "도마교동", "도마교")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 군포시 41410 19개 폴리곤 — 일반 재개발 14 · 산본 특별정비구역 2 · 정비계획 수립 중 가칭 3) · 경기도 도시정비사업 추진현황(2026 3분기) · 경기도 가로주택정비사업 추진현황(2026.8) · 군포시 고시공고",
    ),
    dict(
        key="uiwang", name="의왕시", short="의왕", region="경기도", file="uiwang.json",
        sido="경기도", sd="41", sggs=["430"],   # 의왕시 41430 (관할 수원지방법원 안양지원 B000254)
        court="수원지방법원 안양지원", courtCode="B000254",
        title="의왕시 정비구역 · 경매물건 지도 (전체 · 11개 법정동)",
        manifest_title="의왕시 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("uw_gocheon", "고천동", "고천"), ("uw_idong", "이동", "이동"), ("uw_sam", "삼동", "삼"), ("uw_wanggok", "왕곡동", "왕곡"),
               ("uw_ojeon", "오전동", "오전"), ("uw_hagui", "학의동", "학의"), ("uw_naeson", "내손동", "내손"),
               ("uw_cheonggye", "청계동", "청계"), ("uw_poil", "포일동", "포일"), ("uw_wolam", "월암동", "월암"),
               ("uw_chopyeong", "초평동", "초평")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 의왕시 41430 10개 폴리곤) · 경기도 도시정비사업 추진현황(2026 3분기) · 경기도 가로주택정비사업 추진현황(2026.8) · 의왕시 고시공고",
    ),
    dict(
        key="ansan_sangnok", name="안산시 상록구", short="안산상록", region="경기도", file="ansan_sangnok.json",
        sido="경기도", sd="41", sggs=["271"],   # 안산시 상록구 41271 (관할 수원지방법원 안산지원 B250826)
        court="수원지방법원 안산지원", courtCode="B250826",
        title="안산시 상록구 정비구역 · 경매물건 지도 (전체 · 15개 법정동)",
        manifest_title="안산시 상록구 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("as_il", "일동", "일"), ("as_idong", "이동", "이동"), ("as_sa", "사동", "사"), ("as_bono", "본오동", "본오"),
               ("as_palgok2", "팔곡이동", "팔곡이"), ("as_yangsang", "양상동", "양상"), ("as_bugok", "부곡동", "부곡"),
               ("as_seongpo", "성포동", "성포"), ("as_wolpi", "월피동", "월피"), ("as_palgok1", "팔곡일동", "팔곡일"),
               ("as_geongon", "건건동", "건건"), ("as_sasa", "사사동", "사사"), ("as_suam", "수암동", "수암"),
               ("as_jangsang", "장상동", "장상"), ("as_jangha", "장하동", "장하")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 안산시 41270 24개 폴리곤) · 경기도 도시정비사업 추진현황(2026 3분기) · 경기도 가로주택정비사업 추진현황(2026.8) · 안산시 고시공고",
    ),
    dict(
        key="ansan_danwon", name="안산시 단원구", short="안산단원", region="경기도", file="ansan_danwon.json",
        sido="경기도", sd="41", sggs=["273"],   # 안산시 단원구 41273 (관할 수원지방법원 안산지원 B250826)
        court="수원지방법원 안산지원", courtCode="B250826",
        title="안산시 단원구 정비구역 · 경매물건 지도 (전체 · 15개 법정동)",
        manifest_title="안산시 단원구 정비구역 · 경매물건 지도",
        judge="sw5",
        dongs=[("aw_gojan", "고잔동", "고잔"), ("aw_wa", "와동", "와"), ("aw_singil", "신길동", "신길"), ("aw_seonggok", "성곡동", "성곡"),
               ("aw_wonsi", "원시동", "원시"), ("aw_mongnae", "목내동", "목내"), ("aw_choji", "초지동", "초지"),
               ("aw_wongok", "원곡동", "원곡"), ("aw_seonbu", "선부동", "선부"), ("aw_daebudong", "대부동동", "대부동"),
               ("aw_daebubuk", "대부북동", "대부북"), ("aw_daebunam", "대부남동", "대부남"), ("aw_seongam", "선감동", "선감"),
               ("aw_pungdo", "풍도동", "풍도"), ("aw_hwajeong", "화정동", "화정")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 안산시 41270 24개 폴리곤) · 경기도 도시정비사업 추진현황(2026 3분기) · 경기도 가로주택정비사업 추진현황(2026.8) · 안산시 고시공고",
    ),
    dict(
        key="gwacheon", name="과천시", short="과천", region="경기도", file="gwacheon.json",
        sido="경기도", sd="41", sggs=["290"],   # 과천시 41290 (2026-12-26 응답 검증: 관할 수원지방법원 안양지원 B000254)
        court="수원지방법원 안양지원", courtCode="B000254",
        title="과천시 정비구역 · 경매물건 지도 (전체 · 10개 법정동)",
        manifest_title="과천시 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("gc_jungang", "중앙동", "중앙"), ("gc_gwanmun", "관문동", "관문"), ("gc_galhyeon", "갈현동", "갈현"), ("gc_wonmun", "원문동", "원문"), ("gc_byeolyang", "별양동", "별양"), ("gc_burim", "부림동", "부림"), ("gc_gwacheon", "과천동", "과천"), ("gc_juam", "주암동", "주암"), ("gc_munwon", "문원동", "문원"), ("gc_makgye", "막계동", "막계")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 과천시 41290 8개 피처 중 공개 경계 6곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 과천시 고시·공고",
    ),
    dict(
        key="seongnam_sujeong", name="성남시 수정구", short="성남수정", region="경기도", file="seongnam_sujeong.json",
        sido="경기도", sd="41", sggs=["131"],   # 성남시 수정구 41131 (2026-12-26 응답 검증: 관할 수원지방법원 성남지원 B000251)
        court="수원지방법원 성남지원", courtCode="B000251",
        title="성남시 수정구 정비구역 · 경매물건 지도 (전체 · 17개 법정동)",
        manifest_title="성남시 수정구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("sns_sinheung", "신흥동", "신흥"), ("sns_taepyeong", "태평동", "태평"), ("sns_sujin", "수진동", "수진"), ("sns_dandae", "단대동", "단대"), ("sns_sanseong", "산성동", "산성"), ("sns_yangji", "양지동", "양지"), ("sns_bokjeong", "복정동", "복정"), ("sns_changgok", "창곡동", "창곡"), ("sns_sinchon", "신촌동", "신촌"), ("sns_oya", "오야동", "오야"), ("sns_simgok", "심곡동", "심곡"), ("sns_godeung", "고등동", "고등"), ("sns_sangjeok", "상적동", "상적"), ("sns_dunjeon", "둔전동", "둔전"), ("sns_siheung", "시흥동", "시흥"), ("sns_geumto", "금토동", "금토"), ("sns_sasong", "사송동", "사송")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 성남시 41130 18개 피처 중 공개 경계 — 수정구 10곳·중원구 14곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 성남시 고시·공고",
    ),
    dict(
        key="seongnam_jungwon", name="성남시 중원구", short="성남중원", region="경기도", file="seongnam_jungwon.json",
        sido="경기도", sd="41", sggs=["133"],   # 성남시 중원구 41133 (관할 수원지방법원 성남지원 B000251)
        court="수원지방법원 성남지원", courtCode="B000251",
        title="성남시 중원구 정비구역 · 경매물건 지도 (전체 · 9개 법정동)",
        manifest_title="성남시 중원구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("snj_seongnam", "성남동", "성남"), ("snj_jungang", "중앙동", "중앙"), ("snj_geumgwang", "금광동", "금광"), ("snj_eunhaeng", "은행동", "은행"), ("snj_sangdaewon", "상대원동", "상대원"), ("snj_hadaewon", "하대원동", "하대원"), ("snj_dochon", "도촌동", "도촌"), ("snj_yeosu", "여수동", "여수"), ("snj_galhyeon", "갈현동", "갈현")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 성남시 41130 18개 피처 중 공개 경계 — 수정구 10곳·중원구 14곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 성남시 고시·공고",
    ),
    dict(
        key="seongnam_bundang", name="성남시 분당구", short="성남분당", region="경기도", file="seongnam_bundang.json",
        sido="경기도", sd="41", sggs=["135"],   # 성남시 분당구 41135 (관할 수원지방법원 성남지원 B000251)
        court="수원지방법원 성남지원", courtCode="B000251",
        title="성남시 분당구 정비구역 · 경매물건 지도 (전체 · 18개 법정동)",
        manifest_title="성남시 분당구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("snb_bundang", "분당동", "분당"), ("snb_sunae", "수내동", "수내"), ("snb_jeongja", "정자동", "정자"), ("snb_seohyeon", "서현동", "서현"), ("snb_yul", "율동", "율"), ("snb_imae", "이매동", "이매"), ("snb_yatap", "야탑동", "야탑"), ("snb_geumgok", "금곡동", "금곡"), ("snb_gungnae", "궁내동", "궁내"), ("snb_gumi", "구미동", "구미"), ("snb_dongwon", "동원동", "동원"), ("snb_pangyo", "판교동", "판교"), ("snb_baekhyeon", "백현동", "백현"), ("snb_sampyeong", "삼평동", "삼평"), ("snb_unjung", "운중동", "운중"), ("snb_daejang", "대장동", "대장"), ("snb_seokun", "석운동", "석운"), ("snb_hasanun", "하산운동", "하산운")],
        aliases={},
        zoneSource="성남시 분당 노후계획도시 선도지구 특별정비구역 지정 고시(2026.01.19·2026.01.27·결합 2026.05.05) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 분당구 공개 경계 없음",
    ),
    dict(
        key="suwon_jangan", name="수원시 장안구", short="수원장안", region="경기도", file="suwon_jangan.json",
        sido="경기도", sd="41", sggs=["111"],   # 수원시 장안구 41111 (2026-12-26 응답 검증: 관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="수원시 장안구 정비구역 · 경매물건 지도 (전체 · 11개 법정동)",
        manifest_title="수원시 장안구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("swj_pajang", "파장동", "파장"), ("swj_imok", "이목동", "이목"), ("swj_yuljeon", "율전동", "율전"), ("swj_cheoncheon", "천천동", "천천"), ("swj_jeongja", "정자동", "정자"), ("swj_yeonghwa", "영화동", "영화"), ("swj_songjuk", "송죽동", "송죽"), ("swj_jowon", "조원동", "조원"), ("swj_yeonmu", "연무동", "연무"), ("swj_sanggwanggyo", "상광교동", "상광교"), ("swj_hagwanggyo", "하광교동", "하광교")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 수원시 41110 64개 피처 중 공개 경계 — 장안 17·권선 13·팔달 18·영통 12) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 수원시 고시·공고(2025~2026) · 경기도 가로주택정비사업 추진현황(2026.8)",
    ),
    dict(
        key="suwon_gwonseon", name="수원시 권선구", short="수원권선", region="경기도", file="suwon_gwonseon.json",
        sido="경기도", sd="41", sggs=["113"],   # 수원시 권선구 41113 (관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="수원시 권선구 정비구역 · 경매물건 지도 (전체 · 16개 법정동)",
        manifest_title="수원시 권선구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("swg_seryu", "세류동", "세류"), ("swg_pyeong", "평동", "평"), ("swg_gosaek", "고색동", "고색"), ("swg_omokcheon", "오목천동", "오목천"), ("swg_pyeongri", "평리동", "평리"), ("swg_seodun", "서둔동", "서둔"), ("swg_guun", "구운동", "구운"), ("swg_tap", "탑동", "탑"), ("swg_geumgok", "금곡동", "금곡"), ("swg_homaesil", "호매실동", "호매실"), ("swg_gokbanjeong", "곡반정동", "곡반정"), ("swg_gwonseon", "권선동", "권선"), ("swg_jangji", "장지동", "장지"), ("swg_daehwanggyo", "대황교동", "대황교"), ("swg_ipbuk", "입북동", "입북"), ("swg_dangsu", "당수동", "당수")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 수원시 41110 64개 피처 중 공개 경계 — 장안 17·권선 13·팔달 18·영통 12) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 수원시 고시·공고(2025~2026) · 경기도 가로주택정비사업 추진현황(2026.8)",
    ),
    dict(
        key="suwon_paldal", name="수원시 팔달구", short="수원팔달", region="경기도", file="suwon_paldal.json",
        sido="경기도", sd="41", sggs=["115"],   # 수원시 팔달구 41115 (관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="수원시 팔달구 정비구역 · 경매물건 지도 (전체 · 22개 법정동)",
        manifest_title="수원시 팔달구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("swp_gucheon", "구천동", "구천"), ("swp_namsu", "남수동", "남수"), ("swp_namchang", "남창동", "남창"), ("swp_maehyang", "매향동", "매향"), ("swp_buksu", "북수동", "북수"), ("swp_sinpung", "신풍동", "신풍"), ("swp_yeong", "영동", "영"), ("swp_jangan", "장안동", "장안"), ("swp_jung", "중동", "중"), ("swp_paldal1", "팔달로1가", "팔달로1가"), ("swp_paldal2", "팔달로2가", "팔달로2가"), ("swp_paldal3", "팔달로3가", "팔달로3가"), ("swp_maegyo", "매교동", "매교"), ("swp_gyo", "교동", "교"), ("swp_maesan1", "매산로1가", "매산로1가"), ("swp_maesan2", "매산로2가", "매산로2가"), ("swp_maesan3", "매산로3가", "매산로3가"), ("swp_godeung", "고등동", "고등"), ("swp_hwaseo", "화서동", "화서"), ("swp_ji", "지동", "지"), ("swp_uman", "우만동", "우만"), ("swp_ingye", "인계동", "인계")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 수원시 41110 64개 피처 중 공개 경계 — 장안 17·권선 13·팔달 18·영통 12) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 수원시 고시·공고(2025~2026) · 경기도 가로주택정비사업 추진현황(2026.8)",
    ),
    dict(
        key="suwon_yeongtong", name="수원시 영통구", short="수원영통", region="경기도", file="suwon_yeongtong.json",
        sido="경기도", sd="41", sggs=["117"],   # 수원시 영통구 41117 (관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="수원시 영통구 정비구역 · 경매물건 지도 (전체 · 7개 법정동)",
        manifest_title="수원시 영통구 정비구역 · 경매물건 지도",
        judge="gg3",
        dongs=[("swy_maetan", "매탄동", "매탄"), ("swy_woncheon", "원천동", "원천"), ("swy_yeongtong", "영통동", "영통"), ("swy_sin", "신동", "신"), ("swy_mangpo", "망포동", "망포"), ("swy_ui", "이의동", "이의"), ("swy_ha", "하동", "하")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 수원시 41110 64개 피처 중 공개 경계 — 장안 17·권선 13·팔달 18·영통 12) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 수원시 고시·공고(2025~2026) · 경기도 가로주택정비사업 추진현황(2026.8)",
    ),
    dict(
        key="goyang_deogyang", name="고양시 덕양구", short="고양덕양", region="경기도", file="goyang_deogyang.json",
        sido="경기도", sd="41", sggs=["471"],   # 고양시 덕양구 41281 (법원경매 검색 시군구 코드 471 · 관할 의정부지방법원 고양지원 B214807)
        court="의정부지방법원 고양지원", courtCode="B214807",
        title="고양시 덕양구 정비구역 · 경매물건 지도 (전체 · 32개 법정동)",
        manifest_title="고양시 덕양구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gyd_jugyo", "주교동", "주교"), ("gyd_seongsa", "성사동", "성사"), ("gyd_wondang", "원당동", "원당"), ("gyd_sinwon", "신원동", "신원"), ("gyd_wonheung", "원흥동", "원흥"), ("gyd_donae", "도내동", "도내"), ("gyd_bukhan", "북한동", "북한"), ("gyd_hyoja", "효자동", "효자"), ("gyd_jichuk", "지축동", "지축"), ("gyd_ogeum", "오금동", "오금"), ("gyd_samsong", "삼송동", "삼송"), ("gyd_dongsan", "동산동", "동산"), ("gyd_yongdu", "용두동", "용두"), ("gyd_goyang", "고양동", "고양"), ("gyd_byeokje", "벽제동", "벽제"), ("gyd_seonyu", "선유동", "선유"), ("gyd_daeja", "대자동", "대자"), ("gyd_gwansan", "관산동", "관산"), ("gyd_naeyu", "내유동", "내유"), ("gyd_todang", "토당동", "토당"), ("gyd_daejang", "대장동", "대장"), ("gyd_naegok", "내곡동", "내곡"), ("gyd_sinpyeong", "신평동", "신평"), ("gyd_haengjunae", "행주내동", "행주내"), ("gyd_haengjuoe", "행주외동", "행주외"), ("gyd_hwajeong", "화정동", "화정"), ("gyd_haengsin", "행신동", "행신"), ("gyd_gangmae", "강매동", "강매"), ("gyd_hwajeon", "화전동", "화전"), ("gyd_deokeun", "덕은동", "덕은"), ("gyd_hyangdong", "향동동", "향동"), ("gyd_hyeoncheon", "현천동", "현천")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 고양시 41280 15개 피처 중 덕양구 공개 경계 13곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 고양시 재정비촉진지구 추진현황(2026-11-30 기준) · 고양시 소규모주택정비사업 추진현황(2026-11-30 기준) · 고양시 고시·공고",
    ),
    dict(
        key="goyang_ilsandong", name="고양시 일산동구", short="고양일산동", region="경기도", file="goyang_ilsandong.json",
        sido="경기도", sd="41", sggs=["285"],   # 고양시 일산동구 (관할 의정부지방법원 고양지원 B214807)
        court="의정부지방법원 고양지원", courtCode="B214807",
        title="고양시 일산동구 정비구역 · 경매물건 지도 (전체 · 13개 법정동)",
        manifest_title="고양시 일산동구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gid_sarihyeon", "사리현동", "사리현"), ("gid_jiyeong", "지영동", "지영"), ("gid_munbong", "문봉동", "문봉"), ("gid_seolmun", "설문동", "설문"), ("gid_seongseok", "성석동", "성석"), ("gid_madu", "마두동", "마두"), ("gid_baekseok", "백석동", "백석"), ("gid_siksa", "식사동", "식사"), ("gid_janghang", "장항동", "장항"), ("gid_jeongbalsan", "정발산동", "정발산"), ("gid_jungsan", "중산동", "중산"), ("gid_pungdong", "풍동", "풍동"), ("gid_sanhwang", "산황동", "산황")],
        aliases={},
        zoneSource="일산 노후계획도시 아파트21구역(백송마을 1·2·3·5단지) 특별정비계획 결정·특별정비구역(선도지구) 지정 및 지형도면 고시(고양시 고시 제2026-352호, 2026.12.18) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 일산동구 공개 경계 없음",
    ),
    dict(
        key="goyang_ilsanseo", name="고양시 일산서구", short="고양일산서", region="경기도", file="goyang_ilsanseo.json",
        sido="경기도", sd="41", sggs=["287"],   # 고양시 일산서구 (관할 의정부지방법원 고양지원 B214807)
        court="의정부지방법원 고양지원", courtCode="B214807",
        title="고양시 일산서구 정비구역 · 경매물건 지도 (전체 · 8개 법정동)",
        manifest_title="고양시 일산서구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gis_daehwa", "대화동", "대화"), ("gis_deogi", "덕이동", "덕이"), ("gis_gajwa", "가좌동", "가좌"), ("gis_gusan", "구산동", "구산"), ("gis_beopgot", "법곳동", "법곳"), ("gis_ilsan", "일산동", "일산"), ("gis_juyeop", "주엽동", "주엽"), ("gis_tanhyeon", "탄현동", "탄현")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 고양시 41280 15개 피처 중 일산서구 공개 경계 2곳) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 고양시 소규모주택정비사업 추진현황(2026-11-30 기준) · 고양시 고시·공고",
    ),
    dict(
        key="paju", name="파주시", short="파주", region="경기도", file="paju.json",
        sido="경기도", sd="41", sggs=["480"],   # 파주시 41480 (법원경매 검색 시군구 코드 480 · 관할 의정부지방법원 고양지원 B214807)
        court="의정부지방법원 고양지원", courtCode="B214807",
        title="파주시 정비구역 · 경매물건 지도 (전체 · 35개 동·읍면)",
        manifest_title="파주시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("pj_geumchon", "금촌동", "금촌"), ("pj_adong", "아동동", "아동"), ("pj_yadong", "야동동", "야동"), ("pj_geomsan", "검산동", "검산"), ("pj_maekgeum", "맥금동", "맥금"), ("pj_gyoha", "교하동", "교하"), ("pj_yadang", "야당동", "야당"), ("pj_dayul", "다율동", "다율"), ("pj_odo", "오도동", "오도"), ("pj_sangjiseok", "상지석동", "상지석"), ("pj_sannam", "산남동", "산남"), ("pj_dongpae", "동패동", "동패"), ("pj_dangha", "당하동", "당하"), ("pj_munbal", "문발동", "문발"), ("pj_songchon", "송촌동", "송촌"), ("pj_mokdong", "목동동", "목동"), ("pj_hajiseok", "하지석동", "하지석"), ("pj_seopae", "서패동", "서패"), ("pj_sinchon", "신촌동", "신촌"), ("pj_yeondasan", "연다산동", "연다산"), ("pj_wadong", "와동동", "와동"), ("pj_geumneungdong", "금릉동", "금릉"), ("pj_munsan", "문산읍", "문산"), ("pj_paju", "파주읍", "파주"), ("pj_beobwon", "법원읍", "법원"), ("pj_jori", "조리읍", "조리"), ("pj_wollong", "월롱면", "월롱"), ("pj_tanhyeon", "탄현면", "탄현"), ("pj_gwangtan", "광탄면", "광탄"), ("pj_papyeong", "파평면", "파평"), ("pj_jeokseong", "적성면", "적성"), ("pj_gunnae", "군내면", "군내"), ("pj_jangdan", "장단면", "장단"), ("pj_jindong", "진동면", "진동"), ("pj_jinseo", "진서면", "진서")],
        aliases={"문산리": "pj_munsan", "선유리": "pj_munsan", "이천리": "pj_munsan", "당동리": "pj_munsan", "사목리": "pj_munsan", "마정리": "pj_munsan", "운천리": "pj_munsan", "장산리": "pj_munsan", "임진리": "pj_munsan", "내포리": "pj_munsan", "파주리": "pj_paju", "연풍리": "pj_paju", "부곡리": "pj_paju", "백석리": "pj_paju", "봉암리": "pj_paju", "봉서리": "pj_paju", "향양리": "pj_paju", "법원리": "pj_beobwon", "갈곡리": "pj_beobwon", "오현리": "pj_beobwon", "직천리": "pj_beobwon", "웅담리": "pj_beobwon", "금곡리": "pj_beobwon", "동문리": "pj_beobwon", "가야리": "pj_beobwon", "대능리": "pj_beobwon", "삼방리": "pj_beobwon", "대원리": "pj_jori", "봉일천리": "pj_jori", "뇌조리": "pj_jori", "오산리": "pj_jori", "장곡리": "pj_jori", "등원리": "pj_jori", "능안리": "pj_jori", "위전리": "pj_wollong", "덕은리": "pj_wollong", "영태리": "pj_wollong", "도내리": "pj_wollong", "능산리": "pj_wollong", "축현리": "pj_tanhyeon", "금승리": "pj_tanhyeon", "낙하리": "pj_tanhyeon", "문지리": "pj_tanhyeon", "오금리": "pj_tanhyeon", "금산리": "pj_tanhyeon", "만우리": "pj_tanhyeon", "대동리": "pj_tanhyeon", "성동리": "pj_tanhyeon", "법흥리": "pj_tanhyeon", "갈현리": "pj_tanhyeon", "용미리": "pj_gwangtan", "분수리": "pj_gwangtan", "신산리": "pj_gwangtan", "창만리": "pj_gwangtan", "마장리": "pj_gwangtan", "영장리": "pj_gwangtan", "기산리": "pj_gwangtan", "발랑리": "pj_gwangtan", "방축리": "pj_gwangtan", "두포리": "pj_papyeong", "율곡리": "pj_papyeong", "마산리": "pj_papyeong", "금파리": "pj_papyeong", "눌노리": "pj_papyeong", "덕천리": "pj_papyeong", "장파리": "pj_papyeong", "마지리": "pj_jeokseong", "식현리": "pj_jeokseong", "무건리": "pj_jeokseong", "설마리": "pj_jeokseong", "적암리": "pj_jeokseong", "어유지리": "pj_jeokseong", "장현리": "pj_jeokseong", "율포리": "pj_jeokseong", "객현리": "pj_jeokseong", "구읍리": "pj_jeokseong", "가월리": "pj_jeokseong", "주월리": "pj_jeokseong", "두지리": "pj_jeokseong", "자장리": "pj_jeokseong", "답곡리": "pj_jeokseong", "장좌리": "pj_jeokseong", "조산리": "pj_gunnae", "백연리": "pj_gunnae", "읍내리": "pj_gunnae", "송산리": "pj_gunnae", "점원리": "pj_gunnae", "방목리": "pj_gunnae", "정자리": "pj_gunnae", "노상리": "pj_jangdan", "노하리": "pj_jangdan", "거곡리": "pj_jangdan", "도라산리": "pj_jangdan", "석곶리": "pj_jangdan", "강정리": "pj_jangdan", "동장리": "pj_jangdan", "정동리": "pj_jangdan", "덕산리": "pj_jangdan", "동파리": "pj_jindong", "용산리": "pj_jindong", "하포리": "pj_jindong", "서곡리": "pj_jindong", "초리": "pj_jindong", "금릉리": "pj_jinseo", "선적리": "pj_jinseo", "어룡리": "pj_jinseo", "금능동": "pj_geumneungdong", "야당리": "pj_yadang"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 파주시 41480 5개 피처 중 공개 경계 5곳 — 문산3리지구·문산1-5·금촌2동제2지구·금촌율목지구·새말지구) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 파주시 고시(2026)",
    ),
    dict(
        key="yongin_suji", name="용인시 수지구", short="용인수지", region="경기도", file="yongin_suji.json",
        sido="경기도", sd="41", sggs=["465"],   # 용인시 수지구 41465 (법원경매 검색 시군구 코드 465 · 관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="용인시 수지구 정비구역 · 경매물건 지도 (전체 · 7개 법정동)",
        manifest_title="용인시 수지구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("ysj_pungdeokcheon", "풍덕천동", "풍덕천"), ("ysj_jukjeon", "죽전동", "죽전"), ("ysj_dongcheon", "동천동", "동천"), ("ysj_gogi", "고기동", "고기"), ("ysj_sinbong", "신봉동", "신봉"), ("ysj_seongbok", "성복동", "성복"), ("ysj_sanghyeon", "상현동", "상현")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 용인시 41460 13개 피처 중 수지구 공개 경계 3곳 — 수지1·수지2·수지3) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 용인시 고시·공고(2025~2026)",
    ),
    dict(
        key="yongin_giheung", name="용인시 기흥구", short="용인기흥", region="경기도", file="yongin_giheung.json",
        sido="경기도", sd="41", sggs=["463"],   # 용인시 기흥구 41463 (법원경매 검색 시군구 코드 463 · 관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="용인시 기흥구 정비구역 · 경매물건 지도 (전체 · 18개 법정동)",
        manifest_title="용인시 기흥구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("ygh_singal", "신갈동", "신갈"), ("ygh_gugal", "구갈동", "구갈"), ("ygh_sanggal", "상갈동", "상갈"), ("ygh_hagal", "하갈동", "하갈"), ("ygh_bora", "보라동", "보라"), ("ygh_jigok", "지곡동", "지곡"), ("ygh_gongse", "공세동", "공세"), ("ygh_gomae", "고매동", "고매"), ("ygh_nongseo", "농서동", "농서"), ("ygh_seocheon", "서천동", "서천"), ("ygh_yeongdeok", "영덕동", "영덕"), ("ygh_eonnam", "언남동", "언남"), ("ygh_mabuk", "마북동", "마북"), ("ygh_cheongdeok", "청덕동", "청덕"), ("ygh_dongbaek", "동백동", "동백"), ("ygh_jung", "중동", "중동"), ("ygh_sangha", "상하동", "상하"), ("ygh_bojeong", "보정동", "보정")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 용인시 41460 13개 피처 중 기흥구 공개 경계 4곳 — 기흥1·기흥2·신갈주공아파트(기흥2구역)·구갈신명아파트(소규모재건축)) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 용인시 고시·공고(2025~2026)",
    ),
    dict(
        key="yongin_cheoin", name="용인시 처인구", short="용인처인", region="경기도", file="yongin_cheoin.json",
        sido="경기도", sd="41", sggs=["461"],   # 용인시 처인구 41461 (법원경매 검색 시군구 코드 461 · 관할 수원지방법원 B000250)
        court="수원지방법원", courtCode="B000250",
        title="용인시 처인구 정비구역 · 경매물건 지도 (전체 · 17개 동·읍·면)",
        manifest_title="용인시 처인구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("yci_gimnyangjang", "김량장동", "김량장"), ("yci_yeokbuk", "역북동", "역북"), ("yci_samga", "삼가동", "삼가"), ("yci_nam", "남동", "남동"), ("yci_yubang", "유방동", "유방"), ("yci_gorim", "고림동", "고림"), ("yci_mapyeong", "마평동", "마평"), ("yci_unhak", "운학동", "운학"), ("yci_ho", "호동", "호동"), ("yci_haegok", "해곡동", "해곡"), ("yci_pogok", "포곡읍", "포곡"), ("yci_mohyeon", "모현읍", "모현"), ("yci_idong", "이동읍", "이동"), ("yci_namsa", "남사읍", "남사"), ("yci_yangji", "양지읍", "양지"), ("yci_wonsam", "원삼면", "원삼"), ("yci_baegam", "백암면", "백암")],
        aliases={"삼계리": "yci_pogok", "금어리": "yci_pogok", "둔전리": "yci_pogok", "영문리": "yci_pogok", "마성리": "yci_pogok", "가실리": "yci_pogok", "전대리": "yci_pogok", "유운리": "yci_pogok", "신원리": "yci_pogok", "왕산리": "yci_mohyeon", "갈담리": "yci_mohyeon", "초부리": "yci_mohyeon", "일산리": "yci_mohyeon", "매산리": "yci_mohyeon", "동림리": "yci_mohyeon", "능원리": "yci_mohyeon", "오산리": "yci_mohyeon", "송전리": "yci_idong", "어비리": "yci_idong", "묘봉리": "yci_idong", "화산리": "yci_idong", "시미리": "yci_idong", "덕성리": "yci_idong", "묵리": "yci_idong", "천리": "yci_idong", "서리": "yci_idong", "봉무리": "yci_namsa", "북리": "yci_namsa", "통삼리": "yci_namsa", "봉명리": "yci_namsa", "진목리": "yci_namsa", "원암리": "yci_namsa", "전궁리": "yci_namsa", "방아리": "yci_namsa", "창리": "yci_namsa", "아곡리": "yci_namsa", "완장리": "yci_namsa", "양지리": "yci_yangji", "남곡리": "yci_yangji", "평창리": "yci_yangji", "제일리": "yci_yangji", "추계리": "yci_yangji", "식금리": "yci_yangji", "정수리": "yci_yangji", "대대리": "yci_yangji", "주북리": "yci_yangji", "송문리": "yci_yangji", "고당리": "yci_wonsam", "사암리": "yci_wonsam", "좌항리": "yci_wonsam", "맹리": "yci_wonsam", "미평리": "yci_wonsam", "가재월리": "yci_wonsam", "두창리": "yci_wonsam", "독성리": "yci_wonsam", "죽능리": "yci_wonsam", "목신리": "yci_wonsam", "학일리": "yci_wonsam", "문촌리": "yci_wonsam", "백암리": "yci_baegam", "박곡리": "yci_baegam", "백봉리": "yci_baegam", "고안리": "yci_baegam", "옥산리": "yci_baegam", "장평리": "yci_baegam", "석천리": "yci_baegam", "용천리": "yci_baegam", "근삼리": "yci_baegam", "근창리": "yci_baegam", "근곡리": "yci_baegam", "가창리": "yci_baegam", "가좌리": "yci_baegam", "양지면": "yci_yangji", "모현면": "yci_mohyeon", "이동면": "yci_idong", "남사면": "yci_namsa"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 용인시 41460 13개 피처 중 처인구 공개 경계 6곳 — 처인1·모현1·용인7·용인2·이동2·김량주공아파트(용인1구역)) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 용인시 고시·공고(2025~2026)",
    ),
    dict(
        key="hanam", name="하남시", short="하남", region="경기도", file="hanam.json",
        sido="경기도", sd="41", sggs=["450"],   # 하남시 41450 (법원경매 검색 시군구 코드 450 · 관할 수원지방법원 성남지원 B000251)
        court="수원지방법원 성남지원", courtCode="B000251",
        title="하남시 정비구역 · 경매물건 지도 (전체 · 24개 법정동)",
        manifest_title="하남시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("hn_cheonhyeon", "천현동", "천현"), ("hn_hasangok", "하산곡동", "하산곡"), ("hn_changwoo", "창우동", "창우"), ("hn_baealmi", "배알미동", "배알미"), ("hn_sangsangok", "상산곡동", "상산곡"), ("hn_sinjang", "신장동", "신장"), ("hn_dangjeong", "당정동", "당정"), ("hn_deokpung", "덕풍동", "덕풍"), ("hn_mangwol", "망월동", "망월"), ("hn_pungsan", "풍산동", "풍산"), ("hn_misa", "미사동", "미사"), ("hn_seondong", "선동", "선동"), ("hn_gambuk", "감북동", "감북"), ("hn_gamil", "감일동", "감일"), ("hn_gami", "감이동", "감이"), ("hn_hakam", "학암동", "학암"), ("hn_gyosan", "교산동", "교산"), ("hn_chungung", "춘궁동", "춘궁"), ("hn_hasachang", "하사창동", "하사창"), ("hn_sangsachang", "상사창동", "상사창"), ("hn_hang", "항동", "항"), ("hn_choil", "초일동", "초일"), ("hn_choi", "초이동", "초이"), ("hn_gwangam", "광암동", "광암")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 하남시 41450 1개 피처 — 하남시청역일원) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 하남시 고시·공고(2025~2026)",
    ),
    dict(
        key="namyangju", name="남양주시", short="남양주", region="경기도", file="namyangju.json",
        sido="경기도", sd="41", sggs=["360"],   # 남양주시 41360 (법원경매 검색 시군구 코드 360 · 관할 의정부지방법원 남양주지원 B214804)
        court="의정부지방법원 남양주지원", courtCode="B214804",
        title="남양주시 정비구역 · 경매물건 지도 (전체 · 20개 동·읍·면)",
        manifest_title="남양주시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("nj_hopyeong", "호평동", "호평"), ("nj_pyeongnae", "평내동", "평내"), ("nj_geumgok", "금곡동", "금곡"), ("nj_ilpae", "일패동", "일패"), ("nj_ipae", "이패동", "이패"), ("nj_sampae", "삼패동", "삼패"), ("nj_suseok", "수석동", "수석"), ("nj_jigeum", "지금동", "지금"), ("nj_donong", "도농동", "도농"), ("nj_byeollae", "별내동", "별내"), ("nj_dasan", "다산동", "다산"), ("nj_wabu", "와부읍", "와부"), ("nj_jinjeop", "진접읍", "진접"), ("nj_hwado", "화도읍", "화도"), ("nj_jingeon", "진건읍", "진건"), ("nj_onam", "오남읍", "오남"), ("nj_toegyewon", "퇴계원읍", "퇴계원"), ("nj_byeollaemyeon", "별내면", "별내면"), ("nj_sudong", "수동면", "수동"), ("nj_joan", "조안면", "조안")],
        aliases={"덕소리": "nj_wabu", "도곡리": "nj_wabu", "월문리": "nj_wabu", "율석리": "nj_wabu", "팔당리": "nj_wabu", "금곡리": "nj_jinjeop", "내각리": "nj_jinjeop", "내곡리": "nj_jinjeop", "부평리": "nj_jinjeop", "연평리": "nj_jinjeop", "장현리": "nj_jinjeop", "진벌리": "nj_jinjeop", "팔야리": "nj_jinjeop", "마석우리": "nj_hwado", "묵현리": "nj_hwado", "창현리": "nj_hwado", "녹촌리": "nj_hwado", "차산리": "nj_hwado", "가곡리": "nj_hwado", "월산리": "nj_hwado", "답내리": "nj_hwado", "구암리": "nj_hwado", "금남리": "nj_hwado", "배양리": "nj_jingeon", "사능리": "nj_jingeon", "송능리": "nj_jingeon", "신월리": "nj_jingeon", "용정리": "nj_jingeon", "진관리": "nj_jingeon", "양지리": "nj_onam", "오남리": "nj_onam", "팔현리": "nj_onam", "퇴계원리": "nj_toegyewon", "광전리": "nj_byeollaemyeon", "용암리": "nj_byeollaemyeon", "청학리": "nj_byeollaemyeon", "내방리": "nj_sudong", "송천리": "nj_sudong", "수산리": "nj_sudong", "외방리": "nj_sudong", "운수리": "nj_sudong", "입석리": "nj_sudong", "지둔리": "nj_sudong", "능내리": "nj_joan", "조안리": "nj_joan", "진중리": "nj_joan", "송촌리": "nj_joan", "삼봉리": "nj_joan", "시우리": "nj_joan", "덕송리": "nj_byeollae", "화접리": "nj_byeollae", "와부면": "nj_wabu", "진접면": "nj_jinjeop", "화도면": "nj_hwado", "진건면": "nj_jingeon", "오남면": "nj_onam", "퇴계원면": "nj_toegyewon"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 남양주시 41360 28개 피처 중 공개 경계 27곳 — 덕소·지금도농 재정비촉진구역 15곳 + 일반정비구역 12곳) · 남양주시 재정비촉진사업 현황(2026 3분기) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 남양주시 고시·공고(2026)",
    ),
    dict(
        key="guri", name="구리시", short="구리", region="경기도", file="guri.json",
        sido="경기도", sd="41", sggs=["310"],   # 구리시 41310 (법원경매 검색 시군구 코드 310 · 관할 의정부지방법원 남양주지원 B214804)
        court="의정부지방법원 남양주지원", courtCode="B214804",
        title="구리시 정비구역 · 경매물건 지도 (전체 · 7개 법정동)",
        manifest_title="구리시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gr_galmae", "갈매동", "갈매"), ("gr_sano", "사노동", "사노"), ("gr_inchang", "인창동", "인창"), ("gr_gyomun", "교문동", "교문"), ("gr_sutaek", "수택동", "수택"), ("gr_acheon", "아천동", "아천"), ("gr_topyeong", "토평동", "토평")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 구리시 41310 4개 피처 — 수택E구역·딸기원2지구·수택동 재개발·인창C구역) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 구리시 도시재정비센터·구리시 고시·공고(2025~2026)",
    ),
    dict(
        key="uijeongbu", name="의정부시", short="의정부", region="경기도", file="uijeongbu.json",
        sido="경기도", sd="41", sggs=["150"],   # 의정부시 41150 (법원경매 검색 시군구 코드 150 · 관할 의정부지방법원 B000214)
        court="의정부지방법원", courtCode="B000214",
        title="의정부시 정비구역 · 경매물건 지도 (전체 · 13개 법정동)",
        manifest_title="의정부시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("ujb_jeongbu", "의정부동", "의정부"), ("ujb_howon", "호원동", "호원"), ("ujb_jangam", "장암동", "장암"), ("ujb_singok", "신곡동", "신곡"), ("ujb_yonghyeon", "용현동", "용현"), ("ujb_millak", "민락동", "민락"), ("ujb_nakyang", "낙양동", "낙양"), ("ujb_jail", "자일동", "자일"), ("ujb_geumo", "금오동", "금오"), ("ujb_ganeung", "가능동", "가능"), ("ujb_nogyang", "녹양동", "녹양"), ("ujb_gosan", "고산동", "고산"), ("ujb_sangok", "산곡동", "산곡")],
        aliases={},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 의정부시 41150 18개 피처 — 가능3·4·6·8·11·가능중앙·가재울·금오1·의정부9·의정부역2·중앙1·중앙3·장암1·2·3·5·6·호원2) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 경기도 가로주택정비사업 추진현황(2026.8) · 의정부시 고시·공고(2022~2026)",
    ),
    dict(
        key="gimpo", name="김포시", short="김포", region="경기도", file="gimpo.json",
        sido="경기도", sd="41", sggs=["570"],   # 김포시 41570 (법원경매 검색 시군구 코드 570 · 관할 인천지방법원 부천지원 B000241)
        court="인천지방법원 부천지원", courtCode="B000241",
        title="김포시 정비구역 · 경매물건 지도 (전체 · 15개 동·읍·면)",
        manifest_title="김포시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gp_bukbyeon", "북변동", "북변"), ("gp_geolpo", "걸포동", "걸포"), ("gp_unyang", "운양동", "운양"), ("gp_janggi", "장기동", "장기"), ("gp_gamjeong", "감정동", "감정"), ("gp_sau", "사우동", "사우"), ("gp_pungmu", "풍무동", "풍무"), ("gp_masan", "마산동", "마산"), ("gp_gurae", "구래동", "구래"), ("gp_tongjin", "통진읍", "통진"), ("gp_gochon", "고촌읍", "고촌"), ("gp_yangchon", "양촌읍", "양촌"), ("gp_daegot", "대곶면", "대곶"), ("gp_wolgot", "월곶면", "월곶"), ("gp_haseong", "하성면", "하성")],
        aliases={"도사리": "gp_tongjin", "마송리": "gp_tongjin", "서암리": "gp_tongjin", "수참리": "gp_tongjin", "가현리": "gp_tongjin", "동을산리": "gp_tongjin", "귀전리": "gp_tongjin", "고정리": "gp_tongjin", "옹정리": "gp_tongjin", "향산리": "gp_gochon", "풍곡리": "gp_gochon", "태리": "gp_gochon", "신곡리": "gp_gochon", "전호리": "gp_gochon", "양곡리": "gp_yangchon", "누산리": "gp_yangchon", "석모리": "gp_yangchon", "대포리": "gp_yangchon", "학운리": "gp_yangchon", "유현리": "gp_yangchon", "흥신리": "gp_yangchon", "대능리": "gp_daegot", "대벽리": "gp_daegot", "약암리": "gp_daegot", "상마리": "gp_daegot", "율생리": "gp_daegot", "초원지리": "gp_daegot", "거물대리": "gp_daegot", "오니산리": "gp_daegot", "송마리": "gp_daegot", "석정리": "gp_daegot", "쇄암리": "gp_daegot", "신안리": "gp_daegot", "대명리": "gp_daegot", "군하리": "gp_wolgot", "고막리": "gp_wolgot", "갈산리": "gp_wolgot", "고양리": "gp_wolgot", "포내리": "gp_wolgot", "성동리": "gp_wolgot", "보구곶리": "gp_wolgot", "용강리": "gp_wolgot", "조강리": "gp_wolgot", "개곡리": "gp_wolgot", "석탄리": "gp_haseong", "마곡리": "gp_haseong", "후평리": "gp_haseong", "마조리": "gp_haseong", "시암리": "gp_haseong", "마근포리": "gp_haseong", "가금리": "gp_haseong", "양택리": "gp_haseong", "원산리": "gp_haseong", "하사리": "gp_haseong", "봉성리": "gp_haseong", "전류리": "gp_haseong", "고촌면": "gp_gochon", "양촌면": "gp_yangchon", "통진면": "gp_tongjin", "구래리": "gp_gurae", "마산리": "gp_masan"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 김포시 41570 6개 피처 중 정비사업 5곳 — 재정비촉진구역 북변3·4·5구역 · 주거환경개선 서암·양곡마을 / 도시계획시설사업 북변6 제외) · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) · 김포시 고시·공고(2019~2026)",
    ),
    dict(
        key="gwangju", name="광주시", short="광주", region="경기도", file="gwangju.json",
        sido="경기도", sd="41", sggs=["610"],   # 광주시 41610 (법원경매 검색 시군구 코드 610 — site 응답 검증 · 관할 수원지방법원 성남지원 B000251, 일부 1건 수원지방법원 B000250)
        court="수원지방법원 성남지원", courtCode="B000251", courtByCode={"B000250": "수원지방법원", "B000251": "수원지방법원 성남지원"},
        title="광주시 정비구역 · 경매물건 지도 (전체 · 26개 동·읍·면)",
        manifest_title="광주시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gj_gyongan", "경안동", "경안"), ("gj_ssangnyeong", "쌍령동", "쌍령"), ("gj_songjeong", "송정동", "송정"), ("gj_hoedeok", "회덕동", "회덕"), ("gj_tanbeol", "탄벌동", "탄벌"), ("gj_mokhyeon", "목현동", "목현"), ("gj_sam", "삼동", "삼"), ("gj_jungdae", "중대동", "중대"), ("gj_jik", "직동", "직"), ("gj_taejeon", "태전동", "태전"), ("gj_jangji", "장지동", "장지"), ("gj_yeok", "역동", "역"), ("gj_mok", "목동", "목"), ("gj_gosan", "고산동", "고산"), ("gj_sinhyeon", "신현동", "신현"), ("gj_neungpyeong", "능평동", "능평"), ("gj_munhyeong", "문형동", "문형"), ("gj_chuja", "추자동", "추자"), ("gj_maesan", "매산동", "매산"), ("gj_yangbeol", "양벌동", "양벌"), ("gj_chowol", "초월읍", "초월"), ("gj_gonjiam", "곤지암읍", "곤지암"), ("gj_docheok", "도척면", "도척"), ("gj_toechon", "퇴촌면", "퇴촌"), ("gj_namjong", "남종면", "남종"), ("gj_namhansanseong", "남한산성면", "남한산성")],
        aliases={"대쌍령리": "gj_chowol", "쌍동리": "gj_chowol", "산이리": "gj_chowol", "늑현리": "gj_chowol", "학동리": "gj_chowol", "선동리": "gj_chowol", "용수리": "gj_chowol", "신월리": "gj_chowol", "지월리": "gj_chowol", "무갑리": "gj_chowol", "서하리": "gj_chowol", "도평리": "gj_chowol", "곤지암리": "gj_gonjiam", "수양리": "gj_gonjiam", "신촌리": "gj_gonjiam", "봉현리": "gj_gonjiam", "부항리": "gj_gonjiam", "이선리": "gj_gonjiam", "만선리": "gj_gonjiam", "유사리": "gj_gonjiam", "삼합리": "gj_gonjiam", "건업리": "gj_gonjiam", "장심리": "gj_gonjiam", "연곡리": "gj_gonjiam", "오향리": "gj_gonjiam", "열미리": "gj_gonjiam", "신대리": "gj_gonjiam", "삼리": "gj_gonjiam", "노곡리": "gj_docheok", "유정리": "gj_docheok", "방도리": "gj_docheok", "추곡리": "gj_docheok", "상림리": "gj_docheok", "도웅리": "gj_docheok", "궁평리": "gj_docheok", "진우리": "gj_docheok", "광동리": "gj_toechon", "관음리": "gj_toechon", "우산리": "gj_toechon", "영동리": "gj_toechon", "도수리": "gj_toechon", "오리": "gj_toechon", "도마리": "gj_toechon", "무수리": "gj_toechon", "원당리": "gj_toechon", "정지리": "gj_toechon", "분원리": "gj_namjong", "금사리": "gj_namjong", "이석리": "gj_namjong", "삼성리": "gj_namjong", "귀여리": "gj_namjong", "검천리": "gj_namjong", "수청리": "gj_namjong", "우천리": "gj_namjong", "산성리": "gj_namhansanseong", "엄미리": "gj_namhansanseong", "광지원리": "gj_namhansanseong", "상번천리": "gj_namhansanseong", "하번천리": "gj_namhansanseong", "오전리": "gj_namhansanseong", "불당리": "gj_namhansanseong", "검복리": "gj_namhansanseong", "실촌읍": "gj_gonjiam", "실촌면": "gj_gonjiam", "중부면": "gj_namhansanseong", "초월면": "gj_chowol"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 광주시(41610) 공개 경계 0피처 · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) 24개 시에 광주시 없음(0행) · 국토교통부 전국 도시정비사업 통합 데이터(2026-05-18) 경기도 광주시 0행 · 광주시 고시·공고·GH 확인상 2026-12-27 기준 지정 정비구역 없음 — 공공재개발 역동구역은 후보지·정비계획 입안제안 단계(지정 전, 2027 상반기 예정), 가로주택 경안동 38-20은 조합 미설립·사업취소·사업중단, 광주상설시장 정비사업은 전통시장법 사업으로 제외",
    ),
    dict(
        key="yangju", name="양주시", short="양주", region="경기도", file="yangju.json",
        sido="경기도", sd="41", sggs=["630"],   # 양주시 41630 (법원경매 검색 시군구 코드 630 — site 응답 검증 · 관할 의정부지방법원 B000214)
        court="의정부지방법원", courtCode="B000214",
        title="양주시 정비구역 · 경매물건 지도 (전체 · 22개 동·읍·면)",
        manifest_title="양주시 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("yj_yuyang", "유양동", "유양"), ("yj_eodun", "어둔동", "어둔"), ("yj_nambang", "남방동", "남방"), ("yj_majeon", "마전동", "마전"), ("yj_sanbuk", "산북동", "산북"), ("yj_gwangsa", "광사동", "광사"), ("yj_mansong", "만송동", "만송"), ("yj_samsung", "삼숭동", "삼숭"), ("yj_goeup", "고읍동", "고읍"), ("yj_deokjeong", "덕정동", "덕정"), ("yj_bongyang", "봉양동", "봉양"), ("yj_hoeam", "회암동", "회암"), ("yj_yuljeong", "율정동", "율정"), ("yj_okjeong", "옥정동", "옥정"), ("yj_goam", "고암동", "고암"), ("yj_deokgye", "덕계동", "덕계"), ("yj_hoeyeong", "회정동", "회정"), ("yj_baekseok", "백석읍", "백석"), ("yj_eunhyeon", "은현면", "은현"), ("yj_nam", "남면", "남"), ("yj_gwangjeok", "광적면", "광적"), ("yj_jangheung", "장흥면", "장흥")],
        aliases={"방성리": "yj_baekseok", "오산리": "yj_baekseok", "복지리": "yj_baekseok", "가업리": "yj_baekseok", "홍죽리": "yj_baekseok", "연곡리": "yj_baekseok", "기산리": "yj_baekseok", "용암리": "yj_eunhyeon", "선암리": "yj_eunhyeon", "운암리": "yj_eunhyeon", "봉암리": "yj_eunhyeon", "하패리": "yj_eunhyeon", "도하리": "yj_eunhyeon", "신산리": "yj_nam", "신암리": "yj_nam", "구암리": "yj_nam", "경신리": "yj_nam", "입암리": "yj_nam", "황방리": "yj_nam", "한산리": "yj_nam", "상수리": "yj_nam", "두곡리": "yj_nam", "매곡리": "yj_nam", "가납리": "yj_gwangjeok", "광석리": "yj_gwangjeok", "우고리": "yj_gwangjeok", "비암리": "yj_gwangjeok", "효촌리": "yj_gwangjeok", "덕도리": "yj_gwangjeok", "석우리": "yj_gwangjeok", "교현리": "yj_jangheung", "울대리": "yj_jangheung", "부곡리": "yj_jangheung", "석현리": "yj_jangheung", "일영리": "yj_jangheung", "삼상리": "yj_jangheung", "삼하리": "yj_jangheung", "백석면": "yj_baekseok"},
        zoneSource="국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 양주시(41630) 공개 경계 0피처 · 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) 일반정비구역 576행에 양주시 0행 · 국토교통부 전국 도시정비사업 통합 데이터(2026-05-18) 경기도 양주시 0행 · 경기도 가로주택정비사업 추진현황(2026.8) 양주시 0행 · 양주시 고시·공고 확인상 2026-12-27 기준 지정 정비구역 없음 — 덕계5구역은 정비예정구역 단계(2026-06-08 공개 서비스 확인), 신산Ⅰ·Ⅱ·덕계Ⅰ·Ⅱ·Ⅳ는 2021-11-15 정비예정구역 해제, 회정·용암1지구·백석지구 등은 도시개발사업, 덕계공업지구 특별계획구역은 지구단위계획 특별계획구역으로 제외",
    ),
    dict(
        key="bupyeong", name="부평구", short="부평", region="인천광역시", file="bupyeong.json",
        sido="인천광역시", sd="28", sggs=["240"],   # 인천광역시 부평구 (법정동코드 28237 · 법원경매 시군구코드 240 — site pgjUtil.getAdongSggLst 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="부평구 정비구역 · 경매물건 지도 (전체 · 9개 법정동)",
        manifest_title="부평구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("bp_bupyeong", "부평동", "부평"), ("bp_sipjeong", "십정동", "십정"), ("bp_sangok", "산곡동", "산곡"), ("bp_cheongcheon", "청천동", "청천"), ("bp_samsan", "삼산동", "삼산"), ("bp_galsan", "갈산동", "갈산"), ("bp_bugae", "부개동", "부개"), ("bp_ilsin", "일신동", "일신"), ("bp_gusan", "구산동", "구산")],
        aliases={},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 인천광역시·부평구 고시·공고(2023~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 부평구 28237 32개 피처 중 정비사업 28곳)",
    ),
    dict(
        key="gyeyang", name="계양구", short="계양", region="인천광역시", file="gyeyang.json",
        sido="인천광역시", sd="28", sggs=["250"],   # 인천광역시 계양구 (법정동코드 28245 · 법원경매 시군구코드 250 — site pgjUtil.getAdongSggLst 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="계양구 정비구역 · 경매물건 지도 (전체 · 23개 법정동)",
        manifest_title="계양구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gy_hyoseong", "효성동", "효성"), ("gy_gyesan", "계산동", "계산"), ("gy_jakjeon", "작전동", "작전"), ("gy_seoun", "서운동", "서운"), ("gy_imhak", "임학동", "임학"), ("gy_yongjong", "용종동", "용종"), ("gy_byeongbang", "병방동", "병방"), ("gy_bangchuk", "방축동", "방축"), ("gy_bakchon", "박촌동", "박촌"), ("gy_dongyang", "동양동", "동양"), ("gy_gyulhyeon", "귤현동", "귤현"), ("gy_sangya", "상야동", "상야"), ("gy_haya", "하야동", "하야"), ("gy_pyeong", "평동", "평"), ("gy_nooji", "노오지동", "노오지"), ("gy_seonjuji", "선주지동", "선주지"), ("gy_ihwa", "이화동", "이화"), ("gy_oryu", "오류동", "오류"), ("gy_galhyeon", "갈현동", "갈현"), ("gy_duksil", "둑실동", "둑실"), ("gy_moksang", "목상동", "목상"), ("gy_danam", "다남동", "다남"), ("gy_janggi", "장기동", "장기")],
        aliases={},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 인천광역시·계양구 고시·공고(2025~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 계양구 28245 7개 피처 = 7곳)",
    ),
    dict(
        key="namdong", name="남동구", short="남동", region="인천광역시", file="namdong.json",
        sido="인천광역시", sd="28", sggs=["200"],   # 인천광역시 남동구 (법정동코드 28200 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="남동구 정비구역 · 경매물건 지도 (전체 · 11개 법정동)",
        manifest_title="남동구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("nd_guwol", "구월동", "구월"), ("nd_ganseok", "간석동", "간석"), ("nd_mansu", "만수동", "만수"), ("nd_jangsu", "장수동", "장수"), ("nd_seochang", "서창동", "서창"), ("nd_unyeon", "운연동", "운연"), ("nd_namchon", "남촌동", "남촌"), ("nd_susan", "수산동", "수산"), ("nd_dorim", "도림동", "도림"), ("nd_nonhyeon", "논현동", "논현"), ("nd_gojan", "고잔동", "고잔")],
        aliases={},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 남동구 사업추진현황·남동구 고시(2023~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 남동구 28200 20개 피처 중 정비사업 10곳 — 백운주택1·간석초교주변 다복마을 완료 포함)",
    ),
    dict(
        key="seohae", name="서해구", short="서해", region="인천광역시", file="seohae.json",
        sido="인천광역시", sd="28", sggs=["275", "260"],   # 인천광역시 서해구 (법정동코드 28275 · 옛 서구 260 소속 물건도 260으로 검색되고 hjguDong(가좌·석남 등)으로 서해구 동 매칭 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="서해구 정비구역 · 경매물건 지도 (전체 · 11개 법정동)",
        manifest_title="서해구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("sh_geomam", "검암동", "검암"), ("sh_gyeongseo", "경서동", "경서"), ("sh_gongchon", "공촌동", "공촌"), ("sh_yeonhui", "연희동", "연희"), ("sh_simgok", "심곡동", "심곡"), ("sh_gajeong", "가정동", "가정"), ("sh_sinhyeon", "신현동", "신현"), ("sh_seongnam", "석남동", "석남"), ("sh_wonchang", "원창동", "원창"), ("sh_gajwa", "가좌동", "가좌"), ("sh_cheongna", "청라동", "청라")],
        aliases={}, sigu_aliases=["서구"],
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 인천광역시·서해구 고시·공고(2025~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 서해구 28275 12개 피처 — 신현동287-58·가좌진주1차·태화아파트 + 완료된 재건축 5곳 + 가정동 520-25 재개발(2026-12-03 지정))",
    ),
    dict(
        key="geomdan", name="검단구", short="검단", region="인천광역시", file="geomdan.json",
        sido="인천광역시", sd="28", sggs=["290", "260"],   # 인천광역시 검단구 (법정동코드 28290 · 옛 서구 260 소속 물건도 260으로 검색되고 hjguDong(마전·당하 등)으로 검단구 동 매칭 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="검단구 정비구역 · 경매물건 지도 (전체 · 10개 법정동)",
        manifest_title="검단구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gd_baekseok", "백석동", "백석"), ("gd_sicheon", "시천동", "시천"), ("gd_majeon", "마전동", "마전"), ("gd_dangha", "당하동", "당하"), ("gd_wondang", "원당동", "원당"), ("gd_daegok", "대곡동", "대곡"), ("gd_geumgok", "금곡동", "금곡"), ("gd_oryu", "오류동", "오류"), ("gd_wanggil", "왕길동", "왕길"), ("gd_bullo", "불로동", "불로")],
        aliases={}, sigu_aliases=["서구"],
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 검단구 공개 경계 없음(검단구 정비구역 지정 없음 — 주거환경개선 사업지 선정 1곳 제외)",
    ),
    dict(
        key="michuhol", name="미추홀구", short="미추홀", region="인천광역시", file="michuhol.json",
        sido="인천광역시", sd="28", sggs=["177", "170"],   # 인천광역시 미추홀구 (2026-07-01 행정구역 개편 · 법원경매 시군구코드 177/170 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="미추홀구 정비구역 · 경매물건 지도 (전체 · 7개 법정동)",
        manifest_title="미추홀구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("mh_sungui", "숭의동", "숭의"), ("mh_yonghyeon", "용현동", "용현"), ("mh_hagik", "학익동", "학익"), ("mh_dohwa", "도화동", "도화"), ("mh_juan", "주안동", "주안"), ("mh_gwangyo", "관교동", "관교"), ("mh_munhak", "문학동", "문학")],
        aliases={}, sigu_aliases=["남구"],
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 미추홀구 고시·공고(2022~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 미추홀구 28177 23개 피처 중 정비사업 19곳 — 완료 정비구역 도화2·주안10·학익1·학익2 포함, 시장정비구역 2곳·해제 파편 제외)",
    ),
    dict(
        key="yeonsu", name="연수구", short="연수", region="인천광역시", file="yeonsu.json",
        sido="인천광역시", sd="28", sggs=["180", "185"],   # 인천광역시 연수구 (2026-07-01 행정구역 개편 · 법원경매 시군구코드 180/185 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="연수구 정비구역 · 경매물건 지도 (전체 · 6개 법정동)",
        manifest_title="연수구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("ys_okryeon", "옥련동", "옥련"), ("ys_seonhak", "선학동", "선학"), ("ys_yeonsu", "연수동", "연수"), ("ys_cheonghak", "청학동", "청학"), ("ys_dongchun", "동춘동", "동춘"), ("ys_songdo", "송도동", "송도")],
        aliases={},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 연수구 고시·공고(2019~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 연수구 28185 6개 피처 중 정비사업 5곳 — 비류마을 중복 피처 1개 정리 · 완료 정비구역 옥련대진빌라주변 포함)",
    ),
    dict(
        key="jemulpo", name="제물포구", short="제물포", region="인천광역시", file="jemulpo.json",
        sido="인천광역시", sd="28", sggs=["125", "110", "140"],   # 인천광역시 제물포구 (2026-07-01 행정구역 개편 · 법원경매 시군구코드 125/110/140 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="제물포구 정비구역 · 경매물건 지도 (전체 · 51개 법정동)",
        manifest_title="제물포구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("jp_manseok", "만석동", "만석"), ("jp_hwasu", "화수동", "화수"), ("jp_songhyeon", "송현동", "송현"), ("jp_hwapyeong", "화평동", "화평"), ("jp_changyeong", "창영동", "창영"), ("jp_geumgok", "금곡동", "금곡"), ("jp_songnim", "송림동", "송림"), ("jp_jungang1", "중앙동1가", "중앙1"), ("jp_jungang2", "중앙동2가", "중앙2"), ("jp_jungang3", "중앙동3가", "중앙3"), ("jp_jungang4", "중앙동4가", "중앙4"), ("jp_haean1", "해안동1가", "해안1"), ("jp_haean2", "해안동2가", "해안2"), ("jp_haean3", "해안동3가", "해안3"), ("jp_haean4", "해안동4가", "해안4"), ("jp_gwandong1", "관동1가", "관동1"), ("jp_gwandong2", "관동2가", "관동2"), ("jp_gwandong3", "관동3가", "관동3"), ("jp_hangdong1", "항동1가", "항동1"), ("jp_hangdong2", "항동2가", "항동2"), ("jp_hangdong3", "항동3가", "항동3"), ("jp_hangdong4", "항동4가", "항동4"), ("jp_hangdong5", "항동5가", "항동5"), ("jp_hangdong6", "항동6가", "항동6"), ("jp_hangdong7", "항동7가", "항동7"), ("jp_songhak1", "송학동1가", "송학1"), ("jp_songhak2", "송학동2가", "송학2"), ("jp_songhak3", "송학동3가", "송학3"), ("jp_sa", "사동", "사"), ("jp_sinsaeng", "신생동", "신생"), ("jp_sinpo", "신포동", "신포"), ("jp_dap", "답동", "답"), ("jp_sinheung1", "신흥동1가", "신흥1"), ("jp_sinheung2", "신흥동2가", "신흥2"), ("jp_sinheung3", "신흥동3가", "신흥3"), ("jp_seonhwa", "선화동", "선화"), ("jp_yu", "유동", "유"), ("jp_yulmok", "율목동", "율목"), ("jp_dowon", "도원동", "도원"), ("jp_nae", "내동", "내"), ("jp_gyeong", "경동", "경동"), ("jp_yong", "용동", "용"), ("jp_inhyeon", "인현동", "인현"), ("jp_jeon", "전동", "전"), ("jp_bukseong1", "북성동1가", "북성1"), ("jp_bukseong2", "북성동2가", "북성2"), ("jp_bukseong3", "북성동3가", "북성3"), ("jp_seonrin", "선린동", "선린"), ("jp_songwol1", "송월동1가", "송월1"), ("jp_songwol2", "송월동2가", "송월2"), ("jp_songwol3", "송월동3가", "송월3")],
        aliases={}, sigu_aliases=["중구", "동구"],
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시 소규모주택정비사업 추진현황(2026-09-30) · 인천광역시·제물포구 고시·공고(2006~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 제물포구 28125 18개 피처 중 정비사업 16곳 — 2026-07-01 개편으로 옛 중구(육지)·동구가 제물포구)",
    ),
    dict(
        key="yeongjong", name="영종구", short="영종", region="인천광역시", file="yeongjong.json",
        sido="인천광역시", sd="28", sggs=["155", "110"],   # 인천광역시 영종구 (2026-07-01 행정구역 개편 · 법원경매 시군구코드 155/110 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="영종구 정비구역 · 경매물건 지도 (전체 · 8개 법정동)",
        manifest_title="영종구 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("yj_jungsan", "중산동", "중산"), ("yj_unnam", "운남동", "운남"), ("yj_unseo", "운서동", "운서"), ("yj_unbuk", "운북동", "운북"), ("yj_eulwang", "을왕동", "을왕"), ("yj_nambuk", "남북동", "남북"), ("yj_deokgyo", "덕교동", "덕교"), ("yj_muui", "무의동", "무의")],
        aliases={}, sigu_aliases=["중구"],
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준)에 영종구 지정 정비구역 없음 · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 영종구 공개 경계 없음",
    ),
    dict(
        key="ganghwa", name="강화군", short="강화", region="인천광역시", file="ganghwa.json",
        sido="인천광역시", sd="28", sggs=["710"],   # 인천광역시 강화군 (법원경매 시군구코드 710 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="강화군 정비구역 · 경매물건 지도 (전체 · 13개 읍·면)",
        manifest_title="강화군 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("gh_ganghwa", "강화읍", "강화"), ("gh_seonwon", "선원면", "선원"), ("gh_bureun", "불은면", "불은"), ("gh_gilsang", "길상면", "길상"), ("gh_hwado", "화도면", "화도"), ("gh_yangdo", "양도면", "양도"), ("gh_naega", "내가면", "내가"), ("gh_hajeom", "하점면", "하점"), ("gh_yangsa", "양사면", "양사"), ("gh_songhae", "송해면", "송해"), ("gh_gyodong", "교동면", "교동"), ("gh_samsan", "삼산면", "삼산"), ("gh_seodo", "서도면", "서도")],
        aliases={"신문리": "gh_ganghwa", "관청리": "gh_ganghwa", "국화리": "gh_ganghwa", "남산리": "gh_ganghwa", "갑곳리": "gh_ganghwa", "용정리": "gh_ganghwa", "옥림리": "gh_ganghwa", "월곳리": "gh_ganghwa", "대산리": "gh_ganghwa", "금월리": "gh_seonwon", "연리": "gh_seonwon", "지산리": "gh_seonwon", "신정리": "gh_seonwon", "창리": "gh_seonwon", "선행리": "gh_seonwon", "냉정리": "gh_seonwon", "두운리": "gh_bureun", "고능리": "gh_bureun", "오두리": "gh_bureun", "넙성리": "gh_bureun", "신현리": "gh_bureun", "덕성리": "gh_bureun", "삼동암리": "gh_bureun", "삼성리": "gh_bureun", "온수리": "gh_gilsang", "선두리": "gh_gilsang", "동검리": "gh_gilsang", "초지리": "gh_gilsang", "장흥리": "gh_gilsang", "길직리": "gh_gilsang", "내리": "gh_hwado", "상방리": "gh_hwado", "문산리": "gh_hwado", "덕포리": "gh_hwado", "사기리": "gh_hwado", "동막리": "gh_hwado", "흥왕리": "gh_hwado", "여차리": "gh_hwado", "장화리": "gh_hwado", "길정리": "gh_yangdo", "도장리": "gh_yangdo", "조산리": "gh_yangdo", "능내리": "gh_yangdo", "하일리": "gh_yangdo", "건평리": "gh_yangdo", "삼흥리": "gh_yangdo", "인산리": "gh_yangdo", "고천리": "gh_naega", "외포리": "gh_naega", "황청리": "gh_naega", "구하리": "gh_naega", "오상리": "gh_naega", "신봉리": "gh_hajeom", "장정리": "gh_hajeom", "부근리": "gh_hajeom", "삼거리": "gh_hajeom", "신삼리": "gh_hajeom", "망월리": "gh_hajeom", "창후리": "gh_hajeom", "이강리": "gh_hajeom", "철산리": "gh_yangsa", "덕하리": "gh_yangsa", "북성리": "gh_yangsa", "교산리": "gh_yangsa", "인화리": "gh_yangsa", "솔정리": "gh_songhae", "신당리": "gh_songhae", "하도리": "gh_songhae", "상도리": "gh_songhae", "숭뢰리": "gh_songhae", "당산리": "gh_songhae", "양오리": "gh_songhae", "대룡리": "gh_gyodong", "읍내리": "gh_gyodong", "상룡리": "gh_gyodong", "봉소리": "gh_gyodong", "고구리": "gh_gyodong", "삼선리": "gh_gyodong", "인사리": "gh_gyodong", "지석리": "gh_gyodong", "무학리": "gh_gyodong", "난정리": "gh_gyodong", "서한리": "gh_gyodong", "동산리": "gh_gyodong", "양갑리": "gh_gyodong", "석모리": "gh_samsan", "상리": "gh_samsan", "하리": "gh_samsan", "석포리": "gh_samsan", "매음리": "gh_samsan", "서검리": "gh_samsan", "미법리": "gh_samsan", "주문도리": "gh_seodo", "아차도리": "gh_seodo", "볼음도리": "gh_seodo", "말도리": "gh_seodo"},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준) · 인천광역시·강화군 고시·공고(2025~2026) · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준, 강화군 28710 2개 피처 — 관청1리·관청3리 주거환경개선사업 정비구역)",
    ),
    dict(
        key="ongjin", name="옹진군", short="옹진", region="인천광역시", file="ongjin.json",
        sido="인천광역시", sd="28", sggs=["720"],   # 인천광역시 옹진군 (법원경매 시군구코드 720 — site pgjUtil.getAdongSggLst 응답 확인 · 관할 인천지방법원 B000240)
        court="인천지방법원", courtCode="B000240",
        title="옹진군 정비구역 · 경매물건 지도 (전체 · 7개 읍·면)",
        manifest_title="옹진군 정비구역 · 경매물건 지도",
        judge="gy",
        dongs=[("oj_bukdo", "북도면", "북도"), ("oj_baengnyeong", "백령면", "백령"), ("oj_daecheong", "대청면", "대청"), ("oj_deokjeok", "덕적면", "덕적"), ("oj_yeongheung", "영흥면", "영흥"), ("oj_jawol", "자월면", "자월"), ("oj_yeonpyeong", "연평면", "연평")],
        aliases={"시도리": "oj_bukdo", "신도리": "oj_bukdo", "장봉리": "oj_bukdo", "모도리": "oj_bukdo", "진촌리": "oj_baengnyeong", "북포리": "oj_baengnyeong", "가을리": "oj_baengnyeong", "연화리": "oj_baengnyeong", "남포리": "oj_baengnyeong", "대청리": "oj_daecheong", "소청리": "oj_daecheong", "진리": "oj_deokjeok", "울도리": "oj_deokjeok", "서포리": "oj_deokjeok", "소야리": "oj_deokjeok", "북리": "oj_deokjeok", "문갑리": "oj_deokjeok", "백아리": "oj_deokjeok", "굴업리": "oj_deokjeok", "내리": "oj_yeongheung", "외리": "oj_yeongheung", "선재리": "oj_yeongheung", "자월리": "oj_jawol", "이작리": "oj_jawol", "승봉리": "oj_jawol", "연평리": "oj_yeonpyeong"},
        zoneSource="인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준)에 옹진군 지정 정비구역 없음 · 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 옹진군 공개 경계 없음",
    ),
    dict(
        key="eunpyeong", name="은평구", short="은평", file="eunpyeong.json",
        sido="서울특별시", sd="11", sggs=["380"], court="서울서부지방법원", courtCode="B000215",
        title="은평구 정비구역 · 경매물건 지도 (전체 · 11개 법정동)",
        manifest_title="은평구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("susaek", "수색동", "수색"), ("nokbeon", "녹번동", "녹번"), ("bulgwang", "불광동", "불광"),
               ("galhyeon", "갈현동", "갈현"), ("gusan", "구산동", "구산"), ("daejo", "대조동", "대조"),
               ("eungam", "응암동", "응암"), ("yeokchon", "역촌동", "역촌"), ("sinsa", "신사동", "신사"),
               ("jeungsan", "증산동", "증산"), ("jingwan", "진관동", "진관")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 5곳은 서울시 선정 공고·정보몽땅 기반 참고 원",
    ),
    dict(
        key="seodaemun", name="서대문구", short="서대문", file="seodaemun.json",
        sido="서울특별시", sd="11", sggs=["410"], court="서울서부지방법원", courtCode="B000215",
        title="서대문구 정비구역 · 경매물건 지도 (전체 · 20개 법정동)",
        manifest_title="서대문구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("chungjeong2", "충정로2가", "충정2"), ("chungjeong3", "충정로3가", "충정3"),
               ("hapdong", "합동", "합동"), ("migeun", "미근동", "미근"), ("naengcheon", "냉천동", "냉천"),
               ("cheonyeon", "천연동", "천연"), ("okcheon", "옥천동", "옥천"), ("yeongcheon", "영천동", "영천"),
               ("hyeonjeo", "현저동", "현저"), ("bukahyeon", "북아현동", "북아현"), ("hongje", "홍제동", "홍제"),
               ("daehyeon", "대현동", "대현"), ("daesin", "대신동", "대신"), ("sinchon", "신촌동", "신촌"),
               ("bongwon", "봉원동", "봉원"), ("changcheon", "창천동", "창천"), ("yeonhui", "연희동", "연희"),
               ("hongeun", "홍은동", "홍은"), ("bukgajwa", "북가좌동", "북가좌"), ("namgajwa", "남가좌동", "남가좌")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 3곳은 서울시 선정 공고·정보몽땅 기반 참고 원",
    ),
    dict(
        key="mapo", name="마포구", short="마포", file="mapo.json",
        sido="서울특별시", sd="11", sggs=["440"], court="서울서부지방법원", courtCode="B000215",
        title="마포구 정비구역 · 경매물건 지도 (전체 · 26개 법정동)",
        manifest_title="마포구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("ahyeon", "아현동", "아현"), ("gongdeok", "공덕동", "공덕"), ("singongdeok", "신공덕동", "신공덕"),
               ("dohwa", "도화동", "도화"), ("yonggang", "용강동", "용강"), ("tojeong", "토정동", "토정"),
               ("mapo", "마포동", "마포"), ("daeheung", "대흥동", "대흥"), ("yeomni", "염리동", "염리"),
               ("nogosan", "노고산동", "노고산"), ("sinsu", "신수동", "신수"), ("hyeonseok", "현석동", "현석"),
               ("gusu", "구수동", "구수"), ("changjeon", "창전동", "창전"), ("sangsu", "상수동", "상수"),
               ("hajung", "하중동", "하중"), ("mp_sinjeong", "신정동", "신정"), ("dangin", "당인동", "당인"),
               ("seogyo", "서교동", "서교"), ("donggyo", "동교동", "동교"), ("hapjeong", "합정동", "합정"),
               ("mangwon", "망원동", "망원"), ("yeonnam", "연남동", "연남"), ("seongsan", "성산동", "성산"),
               ("mp_jungdong", "중동", "중동"), ("sangam", "상암동", "상암")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 2곳은 서울시 선정 공고·정보몽땅 기반 참고 원",
    ),
    dict(
        key="yeongdeungpo", name="영등포구", short="영등포", file="yeongdeungpo.json",
        sido="서울특별시", sd="11", sggs=["560"], court="서울남부지방법원", courtCode="B000212",
        title="영등포구 정비구역 · 경매물건 지도 (전체 · 34개 법정동)",
        manifest_title="영등포구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("dangsan", "당산동", "당산"),
               ("dangsan1", "당산동1가", "당산1"), ("dangsan2", "당산동2가", "당산2"), ("dangsan3", "당산동3가", "당산3"),
               ("dangsan4", "당산동4가", "당산4"), ("dangsan5", "당산동5가", "당산5"), ("dangsan6", "당산동6가", "당산6"),
               ("daerim", "대림동", "대림"), ("dorim", "도림동", "도림"),
               ("munrae1", "문래동1가", "문래1"), ("munrae2", "문래동2가", "문래2"), ("munrae3", "문래동3가", "문래3"),
               ("munrae4", "문래동4가", "문래4"), ("munrae5", "문래동5가", "문래5"), ("munrae6", "문래동6가", "문래6"),
               ("singil", "신길동", "신길"),
               ("yangpyeong", "양평동", "양평"),
               ("yangpyeong1", "양평동1가", "양평1"), ("yangpyeong2", "양평동2가", "양평2"), ("yangpyeong3", "양평동3가", "양평3"),
               ("yangpyeong4", "양평동4가", "양평4"), ("yangpyeong5", "양평동5가", "양평5"), ("yangpyeong6", "양평동6가", "양평6"),
               ("yanghwa", "양화동", "양화"), ("yeouido", "여의도동", "여의도"),
               ("yeongdeungpo", "영등포동", "영등포"),
               ("ydp1", "영등포동1가", "영등포1"), ("ydp2", "영등포동2가", "영등포2"), ("ydp3", "영등포동3가", "영등포3"),
               ("ydp4", "영등포동4가", "영등포4"), ("ydp5", "영등포동5가", "영등포5"), ("ydp6", "영등포동6가", "영등포6"),
               ("ydp7", "영등포동7가", "영등포7"), ("ydp8", "영등포동8가", "영등포8")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 3곳(신길동 113-5·신길동 90-31·대림동 680)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="guro", name="구로구", short="구로", file="guro.json",
        sido="서울특별시", sd="11", sggs=["530"], court="서울남부지방법원", courtCode="B000212",
        title="구로구 정비구역 · 경매물건 지도 (전체 · 10개 법정동)",
        manifest_title="구로구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("garibong", "가리봉동", "가리봉"), ("gaebong", "개봉동", "개봉"), ("gocheok", "고척동", "고척"),
               ("guro", "구로동", "구로"), ("gung", "궁동", "궁"), ("sindorim", "신도림동", "신도림"),
               ("oryu", "오류동", "오류"), ("onsu", "온수동", "온수"), ("cheonwang", "천왕동", "천왕"),
               ("hang", "항동", "항")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 5곳(구로동 739-7·개봉동 66-15·구로동 792-33·구로동 400·온수동 62)·공공재개발 후보지 1곳(가리봉동 2-92)·SH참여 모아타운 대상지 2곳(개봉2동 304·305)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="geumcheon", name="금천구", short="금천", file="geumcheon.json",
        sido="서울특별시", sd="11", sggs=["540"], court="서울남부지방법원", courtCode="B000212",
        title="금천구 정비구역 · 경매물건 지도 (전체 · 3개 법정동)",
        manifest_title="금천구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("gasan", "가산동", "가산"), ("doksan", "독산동", "독산"), ("siheung", "시흥동", "시흥")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 신속통합기획 후보지 1곳(독산동 992)·시흥4구역 공공재개발 1곳은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="gwanak", name="관악구", short="관악", file="gwanak.json",
        sido="서울특별시", sd="11", sggs=["620"], court="서울중앙지방법원", courtCode="B000210",
        title="관악구 정비구역 · 경매물건 지도 (전체 · 3개 법정동)",
        manifest_title="관악구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("bongcheon", "봉천동", "봉천"), ("sinlim", "신림동", "신림"), ("namhyeon", "남현동", "남현")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계가 없는 최근 선정 구역 없음(신통기획 후보지·모아타운 모두 공개 경계 수록)",
    ),
    dict(
        key="dongjak", name="동작구", short="동작", file="dongjak.json",
        sido="서울특별시", sd="11", sggs=["590"], court="서울중앙지방법원", courtCode="B000210",
        title="동작구 정비구역 · 경매물건 지도 (전체 · 9개 법정동)",
        manifest_title="동작구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("noryangjin", "노량진동", "노량진"), ("sangdo", "상도동", "상도"), ("sangdo1", "상도1동", "상도1"),
               ("bon", "본동", "본"), ("heukseok", "흑석동", "흑석"), ("dongjak", "동작동", "동작"),
               ("sadang", "사당동", "사당"), ("daebang", "대방동", "대방"), ("sindaebang", "신대방동", "신대방")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 7곳(신통기획 후보지 2·신통기획 재건축 2·SH참여 모아타운 1·모아타운 1·역세권 장기전세 1)은 서울시 선정 공고·정비사업 정보몽땅·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="seocho", name="서초구", short="서초", file="seocho.json",
        sido="서울특별시", sd="11", sggs=["650"], court="서울중앙지방법원", courtCode="B000210",
        title="서초구 정비구역 · 경매물건 지도 (전체 · 10개 법정동)",
        manifest_title="서초구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("bangbae", "방배동", "방배"), ("yangjae", "양재동", "양재"), ("umyeon", "우면동", "우면"),
               ("wonji", "원지동", "원지"), ("jamwon", "잠원동", "잠원"), ("banpo", "반포동", "반포"),
               ("seocho", "서초동", "서초"), ("naegok", "내곡동", "내곡"), ("yeomgok", "염곡동", "염곡"),
               ("sinwon", "신원동", "신원")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 7곳(모아타운 5·도심공공주택복합 1·신통기획 재건축 1)은 서울시 선정 공고·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="gangnam", name="강남구", short="강남", file="gangnam.json",
        sido="서울특별시", sd="11", sggs=["680"], court="서울중앙지방법원", courtCode="B000210",
        title="강남구 정비구역 · 경매물건 지도 (전체 · 14개 법정동)",
        manifest_title="강남구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("yeoksam", "역삼동", "역삼"), ("gaepo", "개포동", "개포"), ("cheongdam", "청담동", "청담"),
               ("samseong", "삼성동", "삼성"), ("daechi", "대치동", "대치"), ("sinsa", "신사동", "신사"),
               ("nonhyeon", "논현동", "논현"), ("apgujeong", "압구정동", "압구정"), ("segok", "세곡동", "세곡"),
               ("jagok", "자곡동", "자곡"), ("yulhyeon", "율현동", "율현"), ("ilwon", "일원동", "일원"),
               ("suseo", "수서동", "수서"), ("dogok", "도곡동", "도곡")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 6곳(모아타운 1·신통기획 재건축 5)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="songpa", name="송파구", short="송파", file="songpa.json",
        sido="서울특별시", sd="11", sggs=["710"], court="서울동부지방법원", courtCode="B000211",
        title="송파구 정비구역 · 경매물건 지도 (전체 · 13개 법정동)",
        manifest_title="송파구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("jamsil", "잠실동", "잠실"), ("sincheon", "신천동", "신천"), ("pungnap", "풍납동", "풍납"),
               ("songpa", "송파동", "송파"), ("seokchon", "석촌동", "석촌"), ("samjeon", "삼전동", "삼전"),
               ("garak", "가락동", "가락"), ("munjeong", "문정동", "문정"), ("jangji", "장지동", "장지"),
               ("bangyi", "방이동", "방이"), ("ogeum", "오금동", "오금"), ("geoyeo", "거여동", "거여"),
               ("macheon", "마천동", "마천")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 4곳(모아타운 2·도심공공주택복합 1·신통기획 재건축 1)은 서울시 선정 공고·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="gangdong", name="강동구", short="강동", file="gangdong.json",
        sido="서울특별시", sd="11", sggs=["740"], court="서울동부지방법원", courtCode="B000211",
        title="강동구 정비구역 · 경매물건 지도 (전체 · 9개 법정동)",
        manifest_title="강동구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("myeongil", "명일동", "명일"), ("godeok", "고덕동", "고덕"), ("sangil", "상일동", "상일"),
               ("gil", "길동", "길"), ("dunchon", "둔촌동", "둔촌"), ("amsa", "암사동", "암사"),
               ("seongnae", "성내동", "성내"), ("cheonho", "천호동", "천호"), ("gangil", "강일동", "강일")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 4곳(신통기획 재개발 2·역세권 장기전세주택 2)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="dobong", name="도봉구", short="도봉", file="dobong.json",
        sido="서울특별시", sd="11", sggs=["320"], court="서울북부지방법원", courtCode="B000213",
        title="도봉구 정비구역 · 경매물건 지도 (전체 · 4개 법정동)",
        manifest_title="도봉구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("ssangmun", "쌍문동", "쌍문"), ("banghak", "방학동", "방학"),
               ("dobong", "도봉동", "도봉"), ("chang", "창동", "창")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 2곳(신통기획 재개발 2)은 서울시 선정 공고 기반 참고 원",
    ),
    dict(
        key="gangbuk", name="강북구", short="강북", file="gangbuk.json",
        sido="서울특별시", sd="11", sggs=["300"], court="서울북부지방법원", courtCode="B000213",
        title="강북구 정비구역 · 경매물건 지도 (전체 · 4개 법정동)",
        manifest_title="강북구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("mia", "미아동", "미아"), ("beon", "번동", "번"),
               ("suyu", "수유동", "수유"), ("ui", "우이동", "우이")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 4곳(신통기획 재개발 2·공공재개발 1·모아타운 1)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="seongbuk", name="성북구", short="성북", file="seongbuk.json",
        sido="서울특별시", sd="11", sggs=["290"], court="서울북부지방법원", courtCode="B000213",
        title="성북구 정비구역 · 경매물건 지도 (전체 · 39개 법정동)",
        manifest_title="성북구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("seongbuk", "성북동", "성북"), ("seongbuk1", "성북동1가", "성북1"),
               ("donam", "돈암동", "돈암"),
               ("dongsomun1", "동소문동1가", "동소문1"), ("dongsomun2", "동소문동2가", "동소문2"),
               ("dongsomun3", "동소문동3가", "동소문3"), ("dongsomun4", "동소문동4가", "동소문4"),
               ("dongsomun5", "동소문동5가", "동소문5"), ("dongsomun6", "동소문동6가", "동소문6"),
               ("dongsomun7", "동소문동7가", "동소문7"),
               ("samseon1", "삼선동1가", "삼선1"), ("samseon2", "삼선동2가", "삼선2"),
               ("samseon3", "삼선동3가", "삼선3"), ("samseon4", "삼선동4가", "삼선4"),
               ("samseon5", "삼선동5가", "삼선5"),
               ("dongseon1", "동선동1가", "동선1"), ("dongseon2", "동선동2가", "동선2"),
               ("dongseon3", "동선동3가", "동선3"), ("dongseon4", "동선동4가", "동선4"),
               ("dongseon5", "동선동5가", "동선5"),
               ("anam1", "안암동1가", "안암1"), ("anam2", "안암동2가", "안암2"),
               ("anam3", "안암동3가", "안암3"), ("anam4", "안암동4가", "안암4"),
               ("anam5", "안암동5가", "안암5"),
               ("bomun1", "보문동1가", "보문1"), ("bomun2", "보문동2가", "보문2"),
               ("bomun3", "보문동3가", "보문3"), ("bomun4", "보문동4가", "보문4"),
               ("bomun5", "보문동5가", "보문5"), ("bomun6", "보문동6가", "보문6"),
               ("bomun7", "보문동7가", "보문7"),
               ("jeongneung", "정릉동", "정릉"), ("gireum", "길음동", "길음"),
               ("jongam", "종암동", "종암"), ("hawolgok", "하월곡동", "하월곡"),
               ("sangwolgok", "상월곡동", "상월곡"), ("jangwi", "장위동", "장위"),
               ("seokgwan", "석관동", "석관")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 9곳(모아타운 7·신통기획 재개발 1·도심공공주택복합 1)은 서울시 선정 공고·정비사업 정보몽땅·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="nowon", name="노원구", short="노원", file="nowon.json",
        sido="서울특별시", sd="11", sggs=["350"], court="서울북부지방법원", courtCode="B000213",
        title="노원구 정비구역 · 경매물건 지도 (전체 · 5개 법정동)",
        manifest_title="노원구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("wolgye", "월계동", "월계"), ("gongneung", "공릉동", "공릉"),
               ("hagye", "하계동", "하계"), ("sanggye", "상계동", "상계"),
               ("junggye", "중계동", "중계")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 1곳(모아타운 1)은 서울시 선정 공고·고시 기반 참고 원",
    ),
    dict(
        key="jungnang", name="중랑구", short="중랑", file="jungnang.json",
        sido="서울특별시", sd="11", sggs=["260"], court="서울북부지방법원", courtCode="B000213",
        title="중랑구 정비구역 · 경매물건 지도 (전체 · 6개 법정동)",
        manifest_title="중랑구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("myeonmok", "면목동", "면목"), ("sangbong", "상봉동", "상봉"),
               ("junghwa", "중화동", "중화"), ("muk", "묵동", "묵"),
               ("mangu", "망우동", "망우"), ("sinnae", "신내동", "신내")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 4곳(모아타운 4)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="gwangjin", name="광진구", short="광진", file="gwangjin.json",
        sido="서울특별시", sd="11", sggs=["210"], court="서울동부지방법원", courtCode="B000211",
        title="광진구 정비구역 · 경매물건 지도 (전체 · 7개 법정동)",
        manifest_title="광진구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[("junggok", "중곡동", "중곡"), ("neung", "능동", "능"),
               ("gui", "구의동", "구의"), ("gwangjang", "광장동", "광장"),
               ("jayang", "자양동", "자양"), ("hwayang", "화양동", "화양"),
               ("gunja", "군자동", "군자")],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 7곳(모아타운 5·도심공공주택복합 2)은 서울시 선정 공고·정비사업 정보몽땅·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="dongdaemun", name="동대문구", short="동대문", file="dongdaemun.json",
        sido="서울특별시", sd="11", sggs=["230"], court="서울북부지방법원", courtCode="B000213",
        title="동대문구 정비구역 · 경매물건 지도 (전체 · 10개 법정동)",
        manifest_title="동대문구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[
               ("sinseol", "신설동", "신설"), ("yongdu", "용두동", "용두"), ("jegi", "제기동", "제기"),
               ("jeonnong", "전농동", "전농"), ("dapsimni", "답십리동", "답십리"), ("jangan", "장안동", "장안"),
               ("cheongnyangni", "청량리동", "청량리"), ("hoegi", "회기동", "회기"), ("hwigyeong", "휘경동", "휘경"),
               ("imun", "이문동", "이문")
        ],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 2곳(신통기획 재개발 1·신통기획 재건축 1)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="seongdong", name="성동구", short="성동", file="seongdong.json",
        sido="서울특별시", sd="11", sggs=["200"], court="서울동부지방법원", courtCode="B000211",
        title="성동구 정비구역 · 경매물건 지도 (전체 · 17개 법정동)",
        manifest_title="성동구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[
               ("sangwangsimni", "상왕십리동", "상왕십리"), ("hawangsimni", "하왕십리동", "하왕십리"), ("hongik", "홍익동", "홍익"),
               ("doseon", "도선동", "도선"), ("majang", "마장동", "마장"), ("sageun", "사근동", "사근"),
               ("haengdang", "행당동", "행당"), ("eungbong", "응봉동", "응봉"), ("geumho1", "금호동1가", "금호1"),
               ("geumho2", "금호동2가", "금호2"), ("geumho3", "금호동3가", "금호3"), ("geumho4", "금호동4가", "금호4"),
               ("oksu", "옥수동", "옥수"), ("seongsu1", "성수동1가", "성수1"), ("seongsu2", "성수동2가", "성수2"),
               ("songjeong", "송정동", "송정"), ("yongdap", "용답동", "용답")
        ],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 3곳(신통기획 재개발 2·신통기획 재건축 1)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="yongsan", name="용산구", short="용산", file="yongsan.json",
        sido="서울특별시", sd="11", sggs=["170"], court="서울서부지방법원", courtCode="B000215",
        title="용산구 정비구역 · 경매물건 지도 (전체 · 36개 법정동)",
        manifest_title="용산구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[
               ("huam", "후암동", "후암"), ("yongsan2", "용산동2가", "용산2"), ("yongsan4", "용산동4가", "용산4"),
               ("galwol", "갈월동", "갈월"), ("namyeong", "남영동", "남영"), ("yongsan1", "용산동1가", "용산1"),
               ("dongja", "동자동", "동자"), ("seogye", "서계동", "서계"), ("cheongpa1", "청파동1가", "청파1"),
               ("cheongpa2", "청파동2가", "청파2"), ("cheongpa3", "청파동3가", "청파3"), ("wonhyo1", "원효로1가", "원효1"),
               ("wonhyo2", "원효로2가", "원효2"), ("sinchang", "신창동", "신창"), ("sancheon", "산천동", "산천"),
               ("cheongam", "청암동", "청암"), ("wonhyo3", "원효로3가", "원효3"), ("wonhyo4", "원효로4가", "원효4"),
               ("hyochang", "효창동", "효창"), ("dowon", "도원동", "도원"), ("yongmun", "용문동", "용문"),
               ("munbae", "문배동", "문배"), ("singye", "신계동", "신계"), ("hangangno1", "한강로1가", "한강로1"),
               ("hangangno2", "한강로2가", "한강로2"), ("yongsan3", "용산동3가", "용산3"), ("yongsan5", "용산동5가", "용산5"),
               ("hangangno3", "한강로3가", "한강로3"), ("ichon", "이촌동", "이촌"), ("itaewon", "이태원동", "이태원"),
               ("hannam", "한남동", "한남"), ("dongbinggo", "동빙고동", "동빙고"), ("seobinggo", "서빙고동", "서빙고"),
               ("juseong", "주성동", "주성"), ("yongsan6", "용산동6가", "용산6"), ("bogwang", "보광동", "보광")
        ],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 10곳(신통기획 재개발 4·도심공공주택복합 1·역세권 장기전세주택 3·신통기획 재건축 2)은 서울시 선정 공고·정비사업 정보몽땅·국토교통부 공고 기반 참고 원",
    ),
    dict(
        key="jongno", name="종로구", short="종로", file="jongno.json",
        sido="서울특별시", sd="11", sggs=["110"], court="서울중앙지방법원", courtCode="B000210",
        title="종로구 정비구역 · 경매물건 지도 (전체 · 87개 법정동)",
        manifest_title="종로구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[
               ("cheongun", "청운동", "청운"), ("singyo", "신교동", "신교"), ("gungjeong", "궁정동", "궁정"),
               ("hyoja", "효자동", "효자"), ("changseong", "창성동", "창성"), ("tongui", "통의동", "통의"),
               ("jeokseon", "적선동", "적선"), ("tongin", "통인동", "통인"), ("nusang", "누상동", "누상"),
               ("nuha", "누하동", "누하"), ("ogin", "옥인동", "옥인"), ("chebu", "체부동", "체부"),
               ("pirun", "필운동", "필운"), ("naeja", "내자동", "내자"), ("sajik", "사직동", "사직"),
               ("doryeom", "도렴동", "도렴"), ("dangju", "당주동", "당주"), ("naesu", "내수동", "내수"),
               ("sejongno", "세종로", "세종로"), ("sinmunno1", "신문로1가", "신문로1"), ("sinmunno2", "신문로2가", "신문로2"),
               ("cheongjin", "청진동", "청진"), ("seorin", "서린동", "서린"), ("susong", "수송동", "수송"),
               ("junghak", "중학동", "중학"), ("jongno1", "종로1가", "종로1"), ("gongpyeong", "공평동", "공평"),
               ("gwanhun", "관훈동", "관훈"), ("gyeonji", "견지동", "견지"), ("waryong", "와룡동", "와룡"),
               ("gwonnong", "권농동", "권농"), ("unni", "운니동", "운니"), ("ikseon", "익선동", "익선"),
               ("gyeongun", "경운동", "경운"), ("gwancheol", "관철동", "관철"), ("insa", "인사동", "인사"),
               ("nagwon", "낙원동", "낙원"), ("jongno2", "종로2가", "종로2"), ("palpan", "팔판동", "팔판"),
               ("samcheong", "삼청동", "삼청"), ("anguk", "안국동", "안국"), ("sogyeok", "소격동", "소격"),
               ("hwa", "화동", "화"), ("sagan", "사간동", "사간"), ("songhyeon", "송현동", "송현"),
               ("gahoe", "가회동", "가회"), ("jae", "재동", "재"), ("gye", "계동", "계"),
               ("wonseo", "원서동", "원서"), ("hunjeong", "훈정동", "훈정"), ("myo", "묘동", "묘"),
               ("bongik", "봉익동", "봉익"), ("donui", "돈의동", "돈의"), ("jangsa", "장사동", "장사"),
               ("gwansu", "관수동", "관수"), ("jongno3", "종로3가", "종로3"), ("inui", "인의동", "인의"),
               ("yeji", "예지동", "예지"), ("wonnam", "원남동", "원남"), ("yeonji", "연지동", "연지"),
               ("jongno4", "종로4가", "종로4"), ("hyoje", "효제동", "효제"), ("jongno5", "종로5가", "종로5"),
               ("jongno6", "종로6가", "종로6"), ("ihwa", "이화동", "이화"), ("yeongeon", "연건동", "연건"),
               ("chungsin", "충신동", "충신"), ("dongsung", "동숭동", "동숭"), ("hyehwa", "혜화동", "혜화"),
               ("myeongnyun1", "명륜1가", "명륜1"), ("myeongnyun2", "명륜2가", "명륜2"), ("myeongnyun4", "명륜4가", "명륜4"),
               ("myeongnyun3", "명륜3가", "명륜3"), ("changsin", "창신동", "창신"), ("sungin", "숭인동", "숭인"),
               ("gyonam", "교남동", "교남"), ("pyeong", "평동", "평"), ("songwol", "송월동", "송월"),
               ("hongpa", "홍파동", "홍파"), ("gyobuk", "교북동", "교북"), ("haengchon", "행촌동", "행촌"),
               ("gugi", "구기동", "구기"), ("pyeongchang", "평창동", "평창"), ("buam", "부암동", "부암"),
               ("hongji", "홍지동", "홍지"), ("sinyeong", "신영동", "신영"), ("muak", "무악동", "무악")
        ],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 1곳(신통기획 재개발 1)은 서울시 선정 공고·정비사업 정보몽땅 기반 참고 원",
    ),
    dict(
        key="junggu", name="중구", short="중구", file="junggu.json",
        sido="서울특별시", sd="11", sggs=["140"], court="서울중앙지방법원", courtCode="B000210",
        title="중구 정비구역 · 경매물건 지도 (전체 · 74개 법정동)",
        manifest_title="중구 정비구역 · 경매물건 지도",
        judge="seoul_new",
        dongs=[
               ("mugyo", "무교동", "무교"), ("da", "다동", "다"), ("taepyeongno1", "태평로1가", "태평1"),
               ("euljiro1", "을지로1가", "을지로1"), ("euljiro2", "을지로2가", "을지로2"), ("namdaemunno1", "남대문로1가", "남대문1"),
               ("samgak", "삼각동", "삼각"), ("suha", "수하동", "수하"), ("janggyo", "장교동", "장교"),
               ("supyo", "수표동", "수표"), ("sogong", "소공동", "소공"), ("namchang", "남창동", "남창"),
               ("bukchang", "북창동", "북창"), ("taepyeongno2", "태평로2가", "태평2"), ("namdaemunno2", "남대문로2가", "남대문2"),
               ("namdaemunno3", "남대문로3가", "남대문3"), ("namdaemunno4", "남대문로4가", "남대문4"), ("namdaemunno5", "남대문로5가", "남대문5"),
               ("bongnae1", "봉래동1가", "봉래1"), ("bongnae2", "봉래동2가", "봉래2"), ("hoehyeon1", "회현동1가", "회현1"),
               ("hoehyeon2", "회현동2가", "회현2"), ("hoehyeon3", "회현동3가", "회현3"), ("chungmuro1", "충무로1가", "충무로1"),
               ("chungmuro2", "충무로2가", "충무로2"), ("myeongdong1", "명동1가", "명동1"), ("myeongdong2", "명동2가", "명동2"),
               ("namsan1", "남산동1가", "남산1"), ("namsan2", "남산동2가", "남산2"), ("namsan3", "남산동3가", "남산3"),
               ("jeo1", "저동1가", "저동1"), ("chungmuro4", "충무로4가", "충무로4"), ("chungmuro5", "충무로5가", "충무로5"),
               ("inhyeon2", "인현동2가", "인현2"), ("yegwan", "예관동", "예관"), ("mukjeong", "묵정동", "묵정"),
               ("pil1", "필동1가", "필1"), ("pil2", "필동2가", "필2"), ("pil3", "필동3가", "필3"),
               ("namhak", "남학동", "남학"), ("juja", "주자동", "주자"), ("yejang", "예장동", "예장"),
               ("jangchung1", "장충동1가", "장충1"), ("jangchung2", "장충동2가", "장충2"), ("gwanghui1", "광희동1가", "광희1"),
               ("gwanghui2", "광희동2가", "광희2"), ("ssangnim", "쌍림동", "쌍림"), ("euljiro6", "을지로6가", "을지로6"),
               ("euljiro7", "을지로7가", "을지로7"), ("euljiro4", "을지로4가", "을지로4"), ("euljiro5", "을지로5가", "을지로5"),
               ("jugyo", "주교동", "주교"), ("bangsan", "방산동", "방산"), ("ojang", "오장동", "오장"),
               ("euljiro3", "을지로3가", "을지로3"), ("ipjeong", "입정동", "입정"), ("sanrim", "산림동", "산림"),
               ("chungmuro3", "충무로3가", "충무로3"), ("cho", "초동", "초"), ("inhyeon1", "인현동1가", "인현1"),
               ("jeo2", "저동2가", "저동2"), ("sindang", "신당동", "신당"), ("heungin", "흥인동", "흥인"),
               ("muhak", "무학동", "무학"), ("hwanghak", "황학동", "황학"), ("seosomun", "서소문동", "서소문"),
               ("jeong", "정동", "정"), ("sunhwa", "순화동", "순화"), ("uiju1", "의주로1가", "의주1"),
               ("chungjeong1", "충정로1가", "충정1"), ("jungnim", "중림동", "중림"), ("uiju2", "의주로2가", "의주2"),
               ("manri1", "만리동1가", "만리1"), ("manri2", "만리동2가", "만리2")
        ],
        aliases={},
        zoneSource="서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP) · 공개 경계 없는 최근 선정 구역 1곳(역세권 장기전세주택 1)은 서울시 중구 고시·정비사업 정보몽땅 기반 참고 원",
    ),
]

# ------------------------------------------------------------------ 기하 유틸 (build_*.py 와 동일)
# 경기 서남권 5개 시(7개 지역 단위) — 2026-12-26 추가
SW5_GUS = ("siheung", "anyang_manan", "anyang_dongan", "gunpo", "uiwang", "ansan_sangnok", "ansan_danwon")
# 경기권 3개 시(과천·성남 수정/중원/분당 · 수원 장안/권선/팔달/영통, 8개 지역 단위) — 2026-12-26 추가
GG3_GUS = ("gwacheon", "seongnam_sujeong", "seongnam_jungwon", "seongnam_bundang", "suwon_jangan", "suwon_gwonseon", "suwon_paldal", "suwon_yeongtong")
# 경기도 고양시 3개 구(덕양·일산동·일산서) — 2026-12-26 추가
GY_GUS = ("goyang_deogyang", "goyang_ilsandong", "goyang_ilsanseo")
# 경기도 파주시 — 2026-12-26 추가
PAJU_GUS = ("paju",)
# 경기도 용인시 3개 구(수지·기흥·처인) — 2026-12-26 추가
YONGIN_GUS = ("yongin_suji", "yongin_giheung", "yongin_cheoin")
# 경기도 하남시·남양주시·구리시 — 2026-12-26 추가
HNG_GUS = ("hanam", "namyangju", "guri")
# 경기도 의정부시 — 2026-12-26 추가
UJB_GUS = ("uijeongbu",)
# 경기도 김포시 — 2026-12-26 추가
GIMPO_GUS = ("gimpo",)
# 경기도 광주시 — 2026-12-27 추가
GWANGJU_GUS = ("gwangju",)
# 경기도 양주시 — 2026-12-27 추가
YANGJU_GUS = ("yangju",)
# 인천광역시 1차 5개 구(부평·계양·남동·서해·검단) — 2026-12-26 추가
IC_GUS = ("bupyeong", "gyeyang", "namdong", "seohae", "geomdan")
# 인천광역시 2차 4개 구(미추홀·연수·제물포·영종) — 2026-12-26 추가
IC2_GUS = ("michuhol", "yeonsu", "jemulpo", "yeongjong")
# 인천광역시 잔여 2개 군(강화군·옹진군) — 2026-12-26 추가
IC3_GUS = ("ganghwa", "ongjin")

def pip_ring(x, y, ring):
    ins = False
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                ins = not ins
    return ins


def ring_dist_m(x, y, ring):
    k = math.cos(math.radians(y))
    best = 1e9
    for i in range(len(ring) - 1):
        ax = (ring[i][0] - x) * k * 111320.0
        ay = (ring[i][1] - y) * 111320.0
        bx = (ring[i + 1][0] - x) * k * 111320.0
        by = (ring[i + 1][1] - y) * 111320.0
        vx, vy = bx - ax, by - ay
        wx, wy = -ax, -ay
        L2 = vx * vx + vy * vy
        t = 0 if L2 == 0 else max(0, min(1, (wx * vx + wy * vy) / L2))
        best = min(best, math.hypot(ax + t * vx, ay + t * vy))
    return best


def dist_point_m(x, y, x2, y2):
    k = math.cos(math.radians((y + y2) / 2))
    return math.hypot((x2 - x) * k * 111320.0, (y2 - y) * 111320.0)


# ------------------------------------------------------------------ 좌표 변환: EPSG:5186(KGD2002 중부원점 2010) → WGS84
# 법원 xCordi/yCordi 는 기존 빌드처럼 (x-111807, y-297) 보정 후 EPSG:5186 로 해석한다.
_TM_A = 6378137.0
_TM_F = 1 / 298.257222101          # GRS80
_TM_E2 = _TM_F * (2 - _TM_F)
_TM_EP2 = _TM_E2 / (1 - _TM_E2)
_TM_K0 = 1.0
_TM_LAT0 = math.radians(38.0)
_TM_LON0 = math.radians(127.0)
_TM_X0 = 200000.0
_TM_Y0 = 600000.0


def _meridional_arc(phi):
    e2 = _TM_E2
    return _TM_A * (
        (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi
        - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
        + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi)
        - (35 * e2 ** 3 / 3072) * math.sin(6 * phi)
    )


_TM_M0 = _meridional_arc(_TM_LAT0)


def epsg5186_to_wgs84(x, y):
    """EPSG:5186 (TM) → (lon, lat) 도 단위. pyproj 결과와 1e-10° 이내 일치, 소수 6자리 반올림 시 완전 동일."""
    M = _TM_M0 + (y - _TM_Y0) / _TM_K0
    mu = M / (_TM_A * (1 - _TM_E2 / 4 - 3 * _TM_E2 ** 2 / 64 - 5 * _TM_E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - _TM_E2)) / (1 + math.sqrt(1 - _TM_E2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
          + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
          + (151 * e1 ** 3 / 96) * math.sin(6 * mu)
          + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    sp, cp, tp = math.sin(p1), math.cos(p1), math.tan(p1)
    C1 = _TM_EP2 * cp * cp
    T1 = tp * tp
    N1 = _TM_A / math.sqrt(1 - _TM_E2 * sp * sp)
    R1 = _TM_A * (1 - _TM_E2) / (1 - _TM_E2 * sp * sp) ** 1.5
    D = (x - _TM_X0) / (N1 * _TM_K0)
    phi = p1 - (N1 * tp / R1) * (
        D ** 2 / 2 - (5 + 3 * T1 + 10 * C1 - 4 * C1 * C1 - 9 * _TM_EP2) * D ** 4 / 24
        + (61 + 90 * T1 + 298 * C1 + 45 * T1 * T1 - 252 * _TM_EP2 - 3 * C1 * C1) * D ** 6 / 720)
    lam = _TM_LON0 + (D - (1 + 2 * T1 + C1) * D ** 3 / 6
                      + (5 - 2 * C1 + 28 * T1 - 3 * C1 * C1 + 8 * _TM_EP2 + 24 * T1 * T1) * D ** 5 / 120) / cp
    return math.degrees(lam), math.degrees(phi)


def court_xy_to_latlon(xc, yc):
    """법원 xCordi/yCordi → (lat, lon) 소수 6자리. 값이 없거나 0 이면 None."""
    try:
        xi = int(float(xc))
        yi = int(float(yc))
    except Exception:
        return None
    if xi == 0 or yi == 0:
        return None
    lon, lat = epsg5186_to_wgs84(xi - 111807, yi - 297)
    return round(lat, 6), round(lon, 6)


# ------------------------------------------------------------------ HTTP (Nexacro POST)
HTML_HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}
POST_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json",
    "Accept-Language": "ko-KR,ko;q=0.9",
    "Content-Type": "application/json;charset=UTF-8",
    "Origin": "https://www.courtauction.go.kr",
    "submissionid": "mf_wfm_mainFrame_sbm_selectGdsDtlSrch",
    "sc-userid": "SYSTEM",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}


class FetchError(Exception):
    pass


class CourtSession:
    """메인 GET → Nexacro 화면 GET(쿠키 발급) 후 searchControllerMain.on 에 JSON POST."""

    def __init__(self, warm_url, label):
        self.warm_url = warm_url
        self.label = label
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.warmed = False
        self.post_count = 0

    def _get(self, url):
        req = urllib.request.Request(url, headers=HTML_HEADERS)
        with self.opener.open(req, timeout=TIMEOUT) as r:
            return r.status, r.read()

    def warm(self):
        self.cj.clear()
        self._get(HOME_URL)
        self._get(self.warm_url)
        self.warmed = True

    def post(self, payload):
        headers = dict(POST_HEADERS)
        headers["Referer"] = self.warm_url
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_err = None
        for attempt in range(3):          # 최대 2회 재시도 (시도마다 타임아웃을 늘려 일시 지연에 대비)
            try:
                if not self.warmed:
                    self.warm()
                    time.sleep(SLEEP_SECONDS)
                req = urllib.request.Request(POST_URL, data=body_bytes, headers=headers, method="POST")
                try:
                    r = self.opener.open(req, timeout=TIMEOUT + 15 * attempt)
                    status, body = r.status, r.read()
                except urllib.error.HTTPError as e:
                    status, body = e.code, e.read()
                self.post_count += 1
                text = body.decode("utf-8", "ignore")
                j = json.loads(text)
                errs = j.get("errors")
                if status != 200 or j.get("status") != 200 or errs:
                    raise FetchError("HTTP %s / api %s / errors %s" % (status, j.get("status"), str(errs)[:200]))
                d = j.get("data") or {}
                pg = d.get("dma_pageInfo") or {}
                if not str(pg.get("totalCnt", "")).isdigit():
                    raise FetchError("totalCnt 없음: %r" % (pg.get("totalCnt"),))
                return pg, d.get("dlt_srchResult") or []
            except Exception as e:      # noqa: BLE001 - 어떤 실패든 재시도 후 중단
                last_err = e
                self.warmed = False
                if attempt < 2:
                    time.sleep(2.0 + 2.0 * attempt)
        raise FetchError("%s 요청 실패(재시도 2회 후): %r" % (self.label, last_err))


def make_sched_payload(sd, sgg, d_from, d_to, page, size=PAGE_SIZE):
    """매각예정물건 목록 (PGJ157M00 화면 → PGJ157M01) — courtauction_probe.py 와 동일 형식."""
    return {
        "dma_srchGdsDtlSrchInfo": {
            "statNum": "1", "cortAuctnMbrsId": "", "pgmId": "PGJ157M01", "lafjOrderBy": "",
            "bidDvsCd": "000331", "cortAuctnSrchCondCd": "0004602", "cortStDvs": "2",
            "cortOfcCd": "", "jdbnCd": "", "csNo": "",
            "rprsAdongSdCd": sd, "rprsAdongSggCd": sgg, "rprsAdongEmdCd": "",
            "rdnmSdCd": "", "rdnmSggCd": "", "rdnmNo": "",
            "lclDspslGdsLstUsgCd": "", "mclDspslGdsLstUsgCd": "", "sclDspslGdsLstUsgCd": "",
            "aeeEvlAmtMin": "", "aeeEvlAmtMax": "", "lwsDspslPrcMin": "", "lwsDspslPrcMax": "",
            "lwsDspslPrcRateMin": "", "lwsDspslPrcRateMax": "", "flbdNcntMin": "", "flbdNcntMax": "",
            "objctArDtsMin": "", "objctArDtsMax": "",
            "bidBgngYmd": d_from, "bidEndYmd": d_to,
        },
        "dma_pageInfo": {
            "pageNo": page, "pageSize": size, "bfPageNo": "", "startRowNo": "",
            "totalCnt": "", "totalYn": "Y", "groupTotalCount": "",
        },
    }


def make_detail_payload(sd, sgg, d_from, d_to, page, size=PAGE_SIZE):
    """물건상세검색 (PGJ151F00 화면 → PGJ151F01, 검색조건 0004601) — 매각기일 오늘~+14일."""
    return {
        "dma_pageInfo": {"pageNo": page, "pageSize": size, "bfPageNo": "", "startRowNo": "",
                         "totalCnt": "", "totalYn": "Y", "groupTotalCount": ""},
        "dma_srchGdsDtlSrchInfo": {
            "rletDspslSpcCondCd": "", "bidDvsCd": "000331", "mvprpRletDvsCd": "00031R",
            "cortAuctnSrchCondCd": "0004601",
            "rprsAdongSdCd": sd, "rprsAdongSggCd": sgg, "rprsAdongEmdCd": "",
            "rdnmSdCd": "", "rdnmSggCd": "", "rdnmNo": "",
            "mvprpDspslPlcAdongSdCd": "", "mvprpDspslPlcAdongSggCd": "", "mvprpDspslPlcAdongEmdCd": "",
            "rdDspslPlcAdongSdCd": "", "rdDspslPlcAdongSggCd": "", "rdDspslPlcAdongEmdCd": "",
            "cortOfcCd": "", "jdbnCd": "", "execrOfcDvsCd": "",
            "lclDspslGdsLstUsgCd": "", "mclDspslGdsLstUsgCd": "", "sclDspslGdsLstUsgCd": "",
            "cortAuctnMbrsId": "",
            "aeeEvlAmtMin": "", "aeeEvlAmtMax": "",
            "lwsDspslPrcRateMin": "", "lwsDspslPrcRateMax": "",
            "flbdNcntMin": "", "flbdNcntMax": "", "objctArDtsMin": "", "objctArDtsMax": "",
            "mvprpArtclKndCd": "", "mvprpArtclNm": "", "mvprpAtchmPlcTypCd": "", "notifyLoc": "off",
            "lafjOrderBy": "", "pgmId": "PGJ151F01", "csNo": "", "cortStDvs": "2", "statNum": 1,
            "bidBgngYmd": d_from, "bidEndYmd": d_to,
            "dspslDxdyYmd": "", "fstDspslHm": "", "scndDspslHm": "", "thrdDspslHm": "", "fothDspslHm": "",
            "dspslPlcNm": "", "lwsDspslPrcMin": "", "lwsDspslPrcMax": "",
            "grbxTypCd": "", "gdsVendNm": "", "fuelKndCd": "", "carMdyrMax": "", "carMdyrMin": "",
            "carMdlNm": "", "sideDvsCd": "",
        },
    }


def fetch_window(session, gu, kind, d_from, d_to):
    """한 구(구 안의 모든 시군구 코드)에 대해 기간 구간 전체를 페이지네이션으로 수집."""
    payload_fn = make_sched_payload if kind == "sched" else make_detail_payload
    raw = []
    per_sgg = []
    for sgg in gu["sggs"]:
        total = None
        page = 1
        got = 0
        while True:
            pg, its = session.post(payload_fn(gu["sd"], sgg, d_from, d_to, page))
            t = int(pg["totalCnt"])
            if total is None:
                total = t
            elif t != total:
                total = max(total, t)       # 페이지 수집 중 목록이 바뀐 경우 넉넉한 쪽으로
            raw.extend(its)
            got += len(its)
            if page * PAGE_SIZE >= total or not its:
                break
            page += 1
            time.sleep(SLEEP_SECONDS)
        per_sgg.append(dict(sgg=sgg, total=total, fetched=got))
        time.sleep(SLEEP_SECONDS)
    # 같은 물건이 두 번 들어올 수 있어 (saNo, mokmulSer)로 중복 제거
    seen = set()
    uniq = []
    for it in raw:
        k = (it.get("saNo"), it.get("mokmulSer"))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    return dict(total=sum(x["total"] for x in per_sgg), fetched=len(uniq), per_sgg=per_sgg, items=uniq)


# ------------------------------------------------------------------ 아이템 변환
def dong_lookup_maps(gu):
    by_name = {}
    for d in gu["dongs"]:
        by_name[d[1]] = d[0]
    for alias, dk in (gu.get("aliases") or {}).items():
        by_name[alias] = dk
    return by_name


def resolve_dong(gu, it, by_name):
    """응답의 hjguDong(물건 소재지 법정동) 우선, 없으면 주소 문자열에서 동 이름 매칭."""
    cand = (it.get("hjguDong") or "").strip()
    if cand in by_name:
        return by_name[cand]
    text = (it.get("printSt") or "")
    for name in sorted(by_name.keys(), key=len, reverse=True):
        if name in text:
            return by_name[name]
    return None


def in_gu_address(gu, it):
    """사용본거지(시군구)·주소 문자열이 이 구와 전혀 무관한 타 구 물건이면 False."""
    sigu = (it.get("hjguSigu") or "").strip()
    names = [gu["name"]] + list(gu.get("sigu_aliases") or [])
    if sigu and not any(n in sigu for n in names) and not any(n in (it.get("printSt") or "") for n in names):
        return False
    return True


def is_vehicle(it):
    """자동차·중기 등 동산 물건 — 기존 지도(양천·강서·부천 빌드)에서도 제외했던 기준."""
    usg = it.get("dspslUsgNm") or ""
    return str(it.get("mokGbncd") or "") == "04" or "자동차" in usg


def kakao_geocode(addr, rest_key):
    """(선택) 카카오 주소검색 — 환경변수 KAKAO_REST_API_KEY 가 있을 때만. (lat, lon) 또는 None."""
    if not rest_key or not addr:
        return None
    url = "https://dapi.kakao.com/v2/local/search/address.json?" + urllib.parse.urlencode({"query": addr})
    req = urllib.request.Request(url, headers={"Authorization": "KakaoAK " + rest_key, "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            j = json.loads(r.read().decode("utf-8", "ignore"))
        docs = j.get("documents") or []
        if docs:
            return round(float(docs[0]["y"]), 6), round(float(docs[0]["x"]), 6)
    except Exception:  # noqa: BLE001 - 보강 실패는 치명적이지 않음
        return None
    return None


# ------------------------------------------------------------------ 지번 주소 좌표 1순위 (카카오 지번 조회 캐시)
_LOT_RX = re.compile(r"^\s*(산)?\s*(\d+)(?:\s*-\s*(\d+))?")


def parse_lotno(lotno):
    """'421-17' / '산37-5' / '24-18,24-572' → (산여부, 본번, 부번) 또는 None."""
    m = _LOT_RX.match(str(lotno or "").strip())
    if not m:
        return None
    return (m.group(1) == "산", m.group(2), m.group(3) or "")


def jibun_cache_key(gu_key, dong_name, lotno):
    return "%s|%s|%s" % (gu_key, dong_name, re.sub(r"\s+", " ", str(lotno or "").strip()))


def load_jibun_cache():
    try:
        with open(GEOCODE_CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_jibun_cache(cache):
    dump_json(GEOCODE_CACHE_PATH, cache, pretty=False)


def match_jibun_docs(docs, gu, dong_name, lotno):
    """카카오 주소검색 결과 중 REGION_ADDR(지번) + 같은 동(별칭·읍면 리 포함) + 본번·부번·산 일치만 채택.
    서로 다른 좌표 후보가 2건 이상이면 모호 → 미채택."""
    nl = parse_lotno(lotno)
    by_name = dong_lookup_maps(gu)
    dk = by_name.get(dong_name)
    names = {dong_name} | set(al for al, v in (gu.get("aliases") or {}).items() if v == dk)
    toks = [t for t in re.split(r"\s+", gu["name"]) if t] + list(gu.get("sigu_aliases") or [])
    em = str(dong_name).endswith(("읍", "면"))
    good = {}
    for d in docs or []:
        if d.get("address_type") != "REGION_ADDR":
            continue
        a = d.get("address") or {}
        r3 = a.get("region_3depth_name") or ""
        if not (r3 in names or (em and (r3 == dong_name or r3.startswith(dong_name + " ")))):
            continue
        r2 = a.get("region_2depth_name") or ""
        if not (r2 == gu["name"] or any(t in r2 for t in toks)):
            continue
        if nl and not ((a.get("mountain_yn") == "Y") == nl[0] and (a.get("main_address_no") or "") == nl[1]
                       and (a.get("sub_address_no") or "") == nl[2]):
            continue
        lat, lon = round(float(d["y"]), 6), round(float(d["x"]), 6)
        good[(lat, lon)] = dict(lat=lat, lon=lon, addr=a.get("address_name") or d.get("address_name") or "")
    if len(good) == 1:
        return list(good.values())[0]
    return None


def kakao_jibun_search(gu, dong_name, lotno, rest_key):
    """KAKAO_REST_API_KEY 가 있을 때만: 지번 주소(시도+시군구+동+지번) 카카오 주소검색 → 일치(REGION_ADDR) 결과만 반환."""
    if not rest_key:
        return None
    nl = parse_lotno(lotno)
    if not nl:
        return None
    lot = ("산" if nl[0] else "") + nl[1] + (("-" + nl[2]) if nl[2] else "")
    queries = ["%s %s %s %s" % (gu["sido"], gu["name"], dong_name, lot)]
    if gu["key"] in ("seohae", "geomdan"):
        queries.append("인천광역시 서구 %s %s" % (dong_name, lot))
    for q in queries:
        url = "https://dapi.kakao.com/v2/local/search/address.json?" + urllib.parse.urlencode({"query": q})
        req = urllib.request.Request(url, headers={"Authorization": "KakaoAK " + rest_key, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                j = json.loads(r.read().decode("utf-8", "ignore"))
        except Exception:  # noqa: BLE001
            return None
        hit = match_jibun_docs(j.get("documents") or [], gu, dong_name, lotno)
        if hit:
            hit.update(dict(ok=True, src="kakao_jibun", q=q))
            return hit
        time.sleep(0.15)
    return None


def lookup_jibun_coord(gu, dong_name, lotno, cache, rest_key, stat, cache_dirty):
    """지번 좌표 조회(1순위). 반환: (entry 또는 None, 확인필요 여부).
    순서: 저장소 지번 캐시의 성공분 → (캐시 없음 + KAKAO_REST_API_KEY 있음) 카카오 주소검색 후 캐시 저장.
    캐시에 실패로 기록된 지번은 매일 재조회하지 않고 '확인 필요'로 둔다."""
    key = jibun_cache_key(gu["key"], dong_name, lotno)
    e = cache.get(key)
    if e is not None:
        if e.get("ok") and e.get("lat") is not None:
            stat["jibun"] += 1
            return e, False
        stat["jibun_missing"] += 1
        return None, True
    if rest_key:
        hit = kakao_jibun_search(gu, dong_name, lotno, rest_key)
        if hit:
            cache[key] = dict(ok=True, src="kakao_jibun", lat=hit["lat"], lon=hit["lon"], addr=hit.get("addr"), q=hit.get("q"),
                              checked=datetime.now(KST).strftime("%Y-%m-%d"))
            cache_dirty[0] = True
            stat["jibun_new"] += 1
            return cache[key], False
        if parse_lotno(lotno):
            cache[key] = dict(ok=False, src="kakao_jibun", status="NOT_FOUND", checked=datetime.now(KST).strftime("%Y-%m-%d"))
            cache_dirty[0] = True
    stat["jibun_missing"] += 1
    return None, True


def mark_checks(items):
    """확정 판정에서 제외할 '확인 필요' 표시.
      - checkKind='coord'   : 지번 주소 좌표를 확정하지 못해 법원 좌표(임시)로 표시 — 좌표 확인 필요
      - checkKind='boundary': 지번 좌표가 공개 경계에서 BOUNDARY_CHECK_M(5m) 이내 — 경계 확인 필요
    status(inside/near/outside)는 참고용 원값으로 남기고, 집계·필터에서는 check 를 별도로 센다."""
    for it in items:
        k = None
        if it.get("coordNeedsCheck") or it.get("needsGeocode"):
            k = "coord"
        elif it.get("status") == "inside" and it.get("zoneDepth") is not None and it["zoneDepth"] <= BOUNDARY_CHECK_M:
            k = "boundary"
        elif it.get("status") == "near" and it.get("nearDist") is not None and it["nearDist"] <= BOUNDARY_CHECK_M:
            k = "boundary"
        it["check"] = bool(k)
        if k:
            it["checkKind"] = k
        else:
            it.pop("checkKind", None)


def build_items(gu, raw_sched, raw_detail, old_items, rest_key=None, jibun_cache=None, cache_dirty=None):
    """원시 응답 → items 스키마 + 좌표: 지번 주소(카카오 지번) 1순위 → 없으면 법원 좌표(임시) + coordNeedsCheck."""
    by_name = dong_lookup_maps(gu)
    old_by_key = {}
    for o in old_items:
        old_by_key[(o.get("saNo"), int(o.get("mokmulSer") or 0))] = o

    if jibun_cache is None:
        jibun_cache = {}
    if cache_dirty is None:
        cache_dirty = [False]
    items = []
    skipped = []
    needs = []
    stat = dict(kept=0, epsg=0, kakao=0, centroid=0, cache=0, jibun=0, jibun_new=0, jibun_missing=0, court=0, coordCheck=0, kept_coord=0)
    seen = set()

    for src, arr in (("sched", raw_sched), ("detail", raw_detail)):
        for it in arr:
            try:
                mok = int(it.get("mokmulSer") or 0)
            except Exception:
                mok = 0
            key = (it.get("saNo"), mok)
            if key in seen:
                continue
            seen.add(key)

            if is_vehicle(it):
                skipped.append(dict(src=src, srnSaNo=it.get("srnSaNo"), mokmulSer=mok,
                                    usg=it.get("dspslUsgNm"), hjguDong=it.get("hjguDong"),
                                    addr=(it.get("printSt") or "")[:90], reason="차량(자동차) 물건 — 기존 지도 제외 기준"))
                continue
            if not in_gu_address(gu, it):
                skipped.append(dict(src=src, srnSaNo=it.get("srnSaNo"), mokmulSer=mok,
                                    hjguSido=it.get("hjguSido"), hjguSigu=it.get("hjguSigu"),
                                    hjguDong=it.get("hjguDong"), addr=(it.get("printSt") or "")[:90],
                                    reason="다른 시군구 물건"))
                continue
            dk = resolve_dong(gu, it, by_name)
            if dk is None:
                skipped.append(dict(src=src, srnSaNo=it.get("srnSaNo"), mokmulSer=mok,
                                    hjguDong=it.get("hjguDong"), addr=(it.get("printSt") or "")[:90],
                                    reason="법정동 매칭 실패"))
                continue
            dong_name = next(d[1] for d in gu["dongs"] if d[0] == dk)

            old = old_by_key.get(key)
            # 1) 법원 좌표(참고·임시용) — 응답 xCordi·yCordi → 없으면 기존 데이터에 저장된 법원 좌표
            court_ll = court_xy_to_latlon(it.get("xCordi"), it.get("yCordi"))
            if court_ll is None and old is not None:
                if old.get("coordLat") is not None and old.get("coordLon") is not None:
                    court_ll = (old["coordLat"], old["coordLon"])
                elif old.get("lat") is not None and old.get("coordSrc") != "kakao_jibun":
                    court_ll = (old["lat"], old["lon"])
            # 2) 지번 주소 좌표 1순위 (카카오 지번 조회 캐시)
            lotno = (it.get("daepyoLotno") or "").strip()
            jib, need_check = lookup_jibun_coord(gu, dong_name, lotno, jibun_cache, rest_key, stat, cache_dirty)
            lat = lon = None
            coord_src = None
            if jib is not None:
                lat, lon = jib["lat"], jib["lon"]
                coord_src = jib.get("src") or "kakao_jibun"
            elif (old is not None and old.get("lat") is not None and old.get("lon") is not None
                  and old.get("coordSrc") not in (None, "court") and not old.get("coordNeedsCheck")):
                # 지번 캐시 파일(scripts/geocode_cache.json)이 저장소에서 제거된 뒤:
                # 기존 데이터가 이미 확정한 지번 좌표를 그대로 유지한다(기존 좌표 변경 0).
                lat, lon = old["lat"], old["lon"]
                coord_src = old.get("coordSrc") or "kakao_jibun"
                need_check = False
                stat["kept_coord"] += 1
            elif court_ll is not None:
                lat, lon = court_ll
                coord_src = "court"
                stat["court"] += 1
                stat["coordCheck"] += 1
            elif old is not None and old.get("lat") is not None and old.get("lon") is not None:
                lat, lon = old["lat"], old["lon"]
                coord_src = old.get("coordSrc") or "cache"
                stat["cache"] += 1
                stat["coordCheck"] += 1
            else:
                kg = kakao_geocode((it.get("printSt") or "").strip(), rest_key)
                if kg is not None:
                    lat, lon = kg
                    coord_src = "kakao_addr"
                    stat["kakao"] += 1
                    stat["coordCheck"] += 1
            if old is not None:
                stat["kept"] += 1

            print_cs = (it.get("printCsNo") or "")
            cs = print_cs.replace("<br/>", " ").strip()
            rec = dict(
                id=0,
                saNo=it.get("saNo") or "",
                srnSaNo=it.get("srnSaNo") or "",
                caseDisp=(it.get("srnSaNo") or "") + (" 등" if print_cs.count("<br/>") >= 2 else ""),
                printCsNo=cs,
                mokmulSer=mok,
                court=(gu.get("courtByCode") or {}).get(it.get("boCd"), gu["court"]),   # boCd별 법원명 예외(광주 1건 수원지원 B000250) 대응
                courtCode=it.get("boCd") or gu["courtCode"],
                usg=it.get("dspslUsgNm") or "",
                addr=(it.get("printSt") or "").strip(),
                lotno=it.get("daepyoLotno") or "",
                bldNm=(it.get("buldNm") or "").strip(),
                bldList=(it.get("buldList") or "").strip(),
                pjb=(it.get("pjbBuldList") or "").replace("\n", " ").replace("\r", " ").strip(),
                gameval=it.get("gamevalAmt") or "",
                minPrice=it.get("notifyMinmaePrice1") or "",
                rate=it.get("notifyMinmaePriceRate1") or "",
                yuchal=it.get("yuchalCnt") or "",
                maeGiil=it.get("maeGiil") or "",
                maeHh=it.get("maeHh1") or "",
                maePlace=(it.get("maePlace") or "").strip(),
                mulStatcd=it.get("mulStatcd") or "",
                mulBigo=(it.get("mulBigo") or "").strip(),
                lat=lat, lon=lon,
                coordSrc=coord_src,
            )
            if court_ll is not None:
                rec["coordLat"], rec["coordLon"] = round(court_ll[0], 6), round(court_ll[1], 6)
                if jib is not None:
                    rec["courtCoordDiffM"] = round(dist_point_m(jib["lon"], jib["lat"], court_ll[1], court_ll[0]), 1)
                elif old is not None and old.get("courtCoordDiffM") is not None:
                    rec["courtCoordDiffM"] = old["courtCoordDiffM"]
            if need_check:
                rec["coordNeedsCheck"] = True
            if old is not None:
                if "geoLat" in old and "geoLon" in old:
                    rec["geoLat"] = old["geoLat"]
                    rec["geoLon"] = old["geoLon"]
                if old.get("dongKey") == dk and "src14" in old and old.get("src14"):
                    rec["src14"] = True
            rec["gu"] = gu["name"]
            rec["dong"] = dong_name
            rec["dongKey"] = dk
            if src == "detail":
                rec["src14"] = True
            # 실전 낙찰용 키워드 태그 (매칭된 물건에만 선택 필드로 기록)
            tags, snippet = tag_special(rec["mulBigo"])
            if tags:
                rec["specialTags"] = tags
                rec["bigoSnippet"] = snippet
            if lat is None or lon is None:
                rec["needsGeocode"] = True
                needs.append(rec)
            items.append(rec)

    # 좌표가 비어 있는 물건(법원 좌표 0·주소검색 실패): 같은 동의 정상 좌표 평균에 임시 배치
    if needs:
        centers = {}
        for it in items:
            if it.get("needsGeocode"):
                continue
            centers.setdefault(it["dongKey"], []).append((it["lat"], it["lon"]))
        allpts = [(it["lat"], it["lon"]) for it in items if not it.get("needsGeocode")]
        for it in needs:
            pts = centers.get(it["dongKey"]) or allpts
            if pts:
                it["lat"] = round(sum(p[0] for p in pts) / len(pts), 6)
                it["lon"] = round(sum(p[1] for p in pts) / len(pts), 6)
                stat["centroid"] += 1
            else:
                it["lat"] = 0.0
                it["lon"] = 0.0

    items.sort(key=lambda r: (r["maeGiil"], r["saNo"], r["mokmulSer"]))
    for i, it in enumerate(items, start=1):
        it["id"] = i
    stat["old_kept"] = stat.get("kept", 0)
    return items, skipped, needs, stat


# ------------------------------------------------------------------ 판정 (기존 빌드 로직 그대로)
def _zone_hits(lon, lat, zones):
    """zones 각각에 대해 (안에 있으면 True, 최소 경계 거리) — 목록 순서 유지."""
    out = []
    for z in zones:
        inside = False
        dmin = 1e9
        for p in z.get("polys") or []:
            if pip_ring(lon, lat, p):
                inside = True
            dd = ring_dist_m(lon, lat, p)
            if dd < dmin:
                dmin = dd
        out.append((inside, dmin))
    return out


def _ref_judge(lon, lat, ref_zones):
    rin, rnr = [], []
    for z in ref_zones:
        cx, cy, r = z["refCircle"]
        dd = dist_point_m(lon, lat, cx, cy)
        if dd <= r:
            rin.append(z["id"])
        elif dd - r <= REF_NEAR_METERS:
            rnr.append(z["id"])
    return rin, rnr


def judge_yangcheon(items, yc_pub, yc_ref, prev_zone=None):
    """양천구 기존 로직: 자기 구 공개 경계 구역으로만 판정, 참고 원은 자기 구 것만."""
    prev_zone = prev_zone or {}
    for it in items:
        lon, lat = it["lon"], it["lat"]
        ev = _zone_hits(lon, lat, yc_pub)
        hits = [(z, d) for z, (ins, d) in zip(yc_pub, ev) if ins]
        nearest_z, nearest_d = None, None
        for z, (ins, d) in zip(yc_pub, ev):
            if nearest_d is None or d < nearest_d:
                nearest_z, nearest_d = z, d
        if hits:
            hit_ids = [h[0]["id"] for h in hits]
            pz = prev_zone.get((it["saNo"], it["mokmulSer"]))
            if pz in hit_ids:
                zid = pz
                zd = dict((h[0]["id"], h[1]) for h in hits)[zid]
            else:
                zid, zd = hits[0][0]["id"], hits[0][1]
            it["status"] = "inside"
            it["zoneId"] = zid
            it["zoneDepth"] = round(zd, 1)
        else:
            it["status"] = "near" if nearest_d <= NEAR_METERS else "outside"
            it["zoneId"] = None
            it["zoneDepth"] = None
        it["nearId"] = nearest_z["id"]
        it["nearDist"] = round(nearest_d, 1)
        it["refIn"], it["refNear"] = _ref_judge(lon, lat, yc_ref)


def judge_gangseo(items, gs_pub, yc_pub, gs_ref):
    """강서구 기존 로직(build_gangseo_full13): 강서 공개 경계 + 양천 공개 경계(교차 표시)."""
    for it in items:
        lon, lat = it["lon"], it["lat"]
        hits = []
        nearest = None          # (src, zone, dist)
        yc_hit = False
        yc_min = 1e9
        for z, (ins, d) in zip(gs_pub, _zone_hits(lon, lat, gs_pub)):
            if ins:
                hits.append(("gs", z, d))
            if nearest is None or d < nearest[2]:
                nearest = ("gs", z, d)
        for z, (ins, d) in zip(yc_pub, _zone_hits(lon, lat, yc_pub)):
            if ins:
                hits.append(("yc", z, d))
                yc_hit = True
            if d < yc_min:
                yc_min = d
            if nearest is None or d < nearest[2]:
                nearest = ("yc", z, d)
        nsrc, nz, nd = nearest
        it["nearDist"] = round(nd, 1)
        if nsrc == "gs":
            it["nearId"] = nz["id"]        # 기존 빌드와 동일: 상태와 무관하게 최근접 구역 id 기록
            it.pop("nearCross", None)
        else:
            it["nearId"] = None
            it["nearCross"] = dict(guKey="yangcheon", zoneId=nz["id"])
        if hits:
            src0, z0, d0 = hits[0]
            it["status"] = "inside"
            it["zoneDepth"] = round(d0, 1)
            if src0 == "gs":
                it["zoneId"] = z0["id"]
                it.pop("zoneCross", None)
            else:
                it["zoneId"] = None
                it["zoneCross"] = dict(guKey="yangcheon", zoneId=z0["id"])
        else:
            it["status"] = "near" if nd <= NEAR_METERS else "outside"
            it["zoneId"] = None
            it["zoneDepth"] = None
            it.pop("zoneCross", None)
        it["refIn"], it["refNear"] = _ref_judge(lon, lat, gs_ref)
        it["_ycHit"] = yc_hit
        it["_ycMin"] = yc_min


def judge_bucheon(items, pub, bc_ref):
    """부천 기존 로직(apply_vworld_polys): 강서·양천·부천 공개 경계 전체로 판정(교차 표시), 참고 원은 부천 것만."""
    for it in items:
        lon, lat = it["lon"], it["lat"]
        it.pop("zoneCross", None)
        it.pop("nearCross", None)
        ev = _zone_hits(lon, lat, pub)
        hits = [(z, d) for z, (ins, d) in zip(pub, ev) if ins]
        nearest_z, nearest_d = None, None
        for z, (ins, d) in zip(pub, ev):
            if nearest_d is None or d < nearest_d:
                nearest_z, nearest_d = z, d
        if hits:
            hz, hd = hits[0]
            it["status"] = "inside"
            it["zoneDepth"] = round(hd, 1)
            if hz["guKey"] == "bucheon":
                it["zoneId"] = hz["id"]
            else:
                it["zoneId"] = None
                it["zoneCross"] = dict(guKey=hz["guKey"], zoneId=hz["id"])
        else:
            it["status"] = "near" if nearest_d <= NEAR_METERS else "outside"
            it["zoneId"] = None
            it["zoneDepth"] = None
        if nearest_z["guKey"] == "bucheon":
            it["nearId"] = nearest_z["id"]
        else:
            it["nearId"] = None
            if nearest_d <= NEAR_METERS or it["status"] != "inside":
                it["nearCross"] = dict(guKey=nearest_z["guKey"], zoneId=nearest_z["id"])
        it["nearDist"] = round(nearest_d, 1)
        it["refIn"], it["refNear"] = _ref_judge(lon, lat, bc_ref)
        if it["status"] != "near":
            it.pop("nearCross", None)


def judge_seoul_new(items, gu_key, pub, ref_zones):
    """은평·서대문·…·광진·동대문·성동·용산·종로·중구·광명: 서울 25개 구(+부천·광명) 공개 경계 전체로 판정(타 구역은 교차 표시), 참고 원은 자기 구 것만."""
    # 성능: 구역별 bbox 로 하한 거리를 먼저 계산해 현재 최근접보다 먼 구역은 상세 계산을 생략한다(결과 동일).
    pre = []
    for z in pub:
        xs = []
        ys = []
        for p in z.get("polys") or []:
            for q in p:
                xs.append(q[0]); ys.append(q[1])
        if xs:
            pre.append((z, min(xs), max(xs), min(ys), max(ys)))
    for it in items:
        lon, lat = it["lon"], it["lat"]
        it.pop("zoneCross", None)
        it.pop("nearCross", None)
        hits = []
        nearest_z, nearest_d = None, None
        ky = math.cos(math.radians(lat)) * 111320.0
        for z, minx, maxx, miny, maxy in pre:
            if nearest_d is not None:
                dx = (minx - lon) if lon < minx else ((lon - maxx) if lon > maxx else 0.0)
                dy = (miny - lat) if lat < miny else ((lat - maxy) if lat > maxy else 0.0)
                if dx or dy:
                    if math.hypot(dx * ky, dy * 111320.0) >= nearest_d:
                        continue
            ins, d = _zone_hits(lon, lat, [z])[0]
            if ins:
                hits.append((z, d))
            if nearest_d is None or d < nearest_d:
                nearest_z, nearest_d = z, d
        if hits:
            hz, hd = hits[0]
            it["status"] = "inside"
            it["zoneDepth"] = round(hd, 1)
            if hz["guKey"] == gu_key:
                it["zoneId"] = hz["id"]
            else:
                it["zoneId"] = None
                it["zoneCross"] = dict(guKey=hz["guKey"], zoneId=hz["id"])
        else:
            it["status"] = "near" if nearest_d <= NEAR_METERS else "outside"
            it["zoneId"] = None
            it["zoneDepth"] = None
        if nearest_z is not None:
            it["nearDist"] = round(nearest_d, 1)
            if nearest_z["guKey"] == gu_key:
                it["nearId"] = nearest_z["id"]
            else:
                it["nearId"] = None
                if it["status"] == "near":
                    it["nearCross"] = dict(guKey=nearest_z["guKey"], zoneId=nearest_z["id"])
        it["refIn"], it["refNear"] = _ref_judge(lon, lat, ref_zones)


def run_judges(gu, items, zones_by_gu, prev_items):
    """구별 판정 로직 일괄 적용 + '확인 필요'(좌표/경계) 표시. build_gu_data·self_check·rejudge 공용."""
    gu_key = gu["key"]

    def pub(zs):
        return [z for z in zs if z.get("isPublicBoundary") and z.get("polys")]

    def with_gu(zs, gk):
        out = []
        for z in zs:
            zz = dict(z)
            zz["guKey"] = gk
            out.append(zz)
        return out

    yc_pub = pub(zones_by_gu["yangcheon"])
    gs_pub = pub(zones_by_gu["gangseo"])
    bc_pub = pub(zones_by_gu["bucheon"])
    gm_pub = pub(zones_by_gu.get("gwangmyeong", []))
    prev_zone = {}
    for o in prev_items or []:
        if o.get("zoneId") is not None:
            prev_zone[(o.get("saNo"), int(o.get("mokmulSer") or 0))] = o["zoneId"]

    if gu["judge"] == "yangcheon":
        yc_ref = [z for z in zones_by_gu["yangcheon"] if z.get("ref")]
        judge_yangcheon(items, with_gu(yc_pub, "yangcheon"), yc_ref, prev_zone)
    elif gu["judge"] == "gangseo":
        gs_ref = [z for z in zones_by_gu["gangseo"] if z.get("ref")]
        judge_gangseo(items, with_gu(gs_pub, "gangseo"), with_gu(yc_pub, "yangcheon"), gs_ref)
    elif gu["judge"] in ("seoul_new", "gwangmyeong", "sw5", "gg3", "gy"):
        pub_all = []
        for gk2 in ("yangcheon", "gangseo", "eunpyeong", "seodaemun", "mapo", "yeongdeungpo", "guro", "geumcheon", "dongjak", "gwanak", "seocho", "gangnam", "songpa", "gangdong", "dobong", "gangbuk", "seongbuk", "nowon", "jungnang", "gwangjin", "dongdaemun", "seongdong", "yongsan", "jongno", "junggu", "bucheon", "gwangmyeong") + SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
            if gk2 in zones_by_gu:
                pub_all += with_gu(pub(zones_by_gu[gk2]), gk2)
        own_ref = [z for z in zones_by_gu[gu_key] if z.get("ref")]
        judge_seoul_new(items, gu_key, pub_all, own_ref)
    else:  # bucheon
        pub_all = with_gu(gs_pub, "gangseo") + with_gu(yc_pub, "yangcheon") + with_gu(bc_pub, "bucheon") + with_gu(gm_pub, "gwangmyeong")
        bc_ref = [z for z in zones_by_gu["bucheon"] if z.get("ref")]
        judge_bucheon(items, pub_all, bc_ref)
    mark_checks(items)


def build_groups(items):
    groups = []
    gmap = {}
    for it in items:
        k = (it["lat"], it["lon"])
        if k not in gmap:
            g = dict(id=len(groups) + 1, lat=it["lat"], lon=it["lon"], items=[])
            groups.append(g)
            gmap[k] = g
        gmap[k]["items"].append(it["id"])
    byid = {it["id"]: it for it in items}
    for g in groups:
        first = byid[g["items"][0]]
        g["status"] = first["status"]
        g["zoneId"] = first["zoneId"]
        g["nearId"] = first["nearId"]
        g["nearDist"] = first["nearDist"]
        if first.get("zoneCross"):
            g["zoneCross"] = first["zoneCross"]
        if first.get("nearCross"):
            g["nearCross"] = first["nearCross"]
    return groups


def stat_meta(lst):
    """집계: inside/near/outside 는 '확인 필요(check)'를 뺀 확정 판정만 세고, check 를 별도로 센다.
    total = inside + near + outside + check."""
    ok = [x for x in lst if not x.get("check")]
    ins = [x for x in ok if x["status"] == "inside"]
    return dict(
        total=len(lst),
        inside=len(ins),
        near=sum(1 for x in ok if x["status"] == "near"),
        outside=sum(1 for x in ok if x["status"] == "outside"),
        check=sum(1 for x in lst if x.get("check")),
        checkCoord=sum(1 for x in lst if x.get("check") and x.get("checkKind") == "coord"),
        checkBoundary=sum(1 for x in lst if x.get("check") and x.get("checkKind") == "boundary"),
        cases=len(set(x["saNo"] for x in lst)),
        insideCases=len(set(x["saNo"] for x in ins)),
    )


def view_of(dk, dname, items, zones, fallback, gu_key):
    """manifest 의 동별 view(남서/북동 경계) — 구별 기존 빌드와 같은 방식, 계산할 것이 없으면 기존 manifest 값 유지."""
    lons, lats = [], []
    for x in items:
        if x["dongKey"] == dk:
            lons.append(x["lon"])
            lats.append(x["lat"])
    if gu_key == "yangcheon":
        # build_data.py: 양천은 물건 좌표만으로(0.03 여유)
        margin = 0.03
    elif gu_key in ("gangseo", "gwangmyeong", "eunpyeong", "seodaemun", "mapo", "yeongdeungpo", "guro", "geumcheon", "dongjak", "gwanak", "seocho", "gangnam", "songpa", "gangdong", "dobong", "gangbuk", "seongbuk", "nowon", "jungnang", "gwangjin", "dongdaemun", "seongdong", "yongsan", "jongno", "junggu") + SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
        # build_gangseo_full13.py: dongKeys 에 속한 구역(참고 원·폴리곤)까지(0.04 여유)
        margin = 0.04
        for z in zones:
            if dk not in (z.get("dongKeys") or []):
                continue
            rc = z.get("refCircle")
            if z.get("ref") and rc:
                dl = rc[2] / (111320.0 * math.cos(math.radians(rc[1])))
                dt = rc[2] / 111320.0
                lons += [rc[0] - dl, rc[0] + dl]
                lats += [rc[1] - dt, rc[1] + dt]
            for poly in z.get("polys") or []:
                for p in poly:
                    lons.append(p[0])
                    lats.append(p[1])
    else:
        # build_bucheon_items.py: 그 동의 참고 원(refCircle)까지(0.04 여유)
        margin = 0.04
        for z in zones:
            rc = z.get("refCircle")
            if z.get("dong") == dname and rc:
                dl = rc[2] / (111320.0 * math.cos(math.radians(rc[1])))
                dt = rc[2] / 111320.0
                lons += [rc[0] - dl, rc[0] + dl]
                lats += [rc[1] - dt, rc[1] + dt]
    if not lons or not lats:
        return fallback
    w, e = min(lons), max(lons)
    s, n = min(lats), max(lats)
    MIN_SPAN = 0.012      # 물건 1건뿐인 동도 최소 범위 보장(광명 가학동 등)
    if e - w < MIN_SPAN:
        c = (e + w) / 2.0; w, e = c - MIN_SPAN / 2.0, c + MIN_SPAN / 2.0
    if n - s < MIN_SPAN:
        c = (n + s) / 2.0; s, n = c - MIN_SPAN / 2.0, c + MIN_SPAN / 2.0
    dx = (e - w) * margin
    dy = (n - s) * margin
    return dict(sw=[round(s - dy, 6), round(w - dx, 6)], ne=[round(n + dy, 6), round(e + dx, 6)])


# ------------------------------------------------------------------ 구별 데이터 조립
def build_gu_data(gu, old_data, zones_by_gu, man_gu, today, raw_sched, raw_detail, rest_key, d_from, d_to, d_to14, jibun_cache=None, cache_dirty=None):
    zones = copy.deepcopy(old_data["zones"])       # 정비구역은 100% 보존
    gu_key = gu["key"]

    items, skipped, needs, stat = build_items(gu, raw_sched["items"], raw_detail["items"],
                                               old_data["items"], rest_key, jibun_cache, cache_dirty)
    run_judges(gu, items, zones_by_gu, old_data["items"])

    groups = build_groups(items)

    # ---- meta
    meta = stat_meta(items)
    zones_public = sum(1 for z in zones if z.get("isPublicBoundary"))
    zones_ref = sum(1 for z in zones if z.get("ref"))
    n14 = sum(1 for it in items if it.get("src14"))
    nsched = len(items) - n14
    w_from = d_from.strftime("%Y-%m-%d")
    w_to = d_to.strftime("%Y-%m-%d")
    w_today = today.strftime("%Y-%m-%d")
    w14 = d_to14.strftime("%Y-%m-%d")
    if gu_key in ("bucheon", "gwangmyeong", "eunpyeong", "seodaemun", "mapo", "yeongdeungpo", "guro", "geumcheon", "dongjak", "gwanak", "seocho", "gangnam", "songpa", "gangdong", "dobong", "gangbuk", "seongbuk", "nowon", "jungnang", "gwangjin", "dongdaemun", "seongdong", "yongsan", "jongno", "junggu") + SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
        sched_dates = sorted(it["maeGiil"] for it in items if not it.get("src14") and len(it.get("maeGiil") or "") == 8)
        rng = ""
        if sched_dates:
            gmin, gmax = sched_dates[0], sched_dates[-1]
            rng = "; 실제 매각기일 %s-%s-%s~%s-%s" % (gmin[:4], gmin[4:6], gmin[6:8], gmax[4:6], gmax[6:8])
        window = ("%s ~ %s (매각예정물건 — 물건상세검색 오늘~+14일 %d건 + 매각예정물건목록 오늘+15일~+60일 %d건)"
                  % (w_today, w_to, n14, nsched))
        window2 = ("날짜 구간: %s ~ %s (물건상세검색, 오늘~+14일: %d건) · %s ~ %s (매각예정물건, 오늘+15일~+60일: %d건%s)"
                   % (w_today, w14, n14, w_from, w_to, nsched, rng))
    else:
        window = "%s ~ %s (매각예정물건, 예정매각기일 오늘+15일~+60일)" % (w_from, w_to)
        window2 = "%s ~ %s (물건상세검색, 오늘~+14일: %d건)" % (w_today, w14, n14)

    meta.update(dict(
        title=gu["title"],
        date=today.strftime("%Y-%m-%d"),
        source=SRC_NOTE,
        window=window,
        window2=window2,
        zones=len(zones),
        zonesPublic=zones_public,
        zonesRef=zones_ref,
        refIn=sum(1 for x in items if x["refIn"]),
        refNear=sum(1 for x in items if x["refNear"]),
        dongs={},
    ))

    if gu_key == "gangseo":
        cross_in = 0
        cross_near = 0
        for it in items:
            yc_hit = it.pop("_ycHit", False)
            yc_min = it.pop("_ycMin", 1e9)
            if it.get("check"):
                continue
            if yc_hit:
                cross_in += 1
            elif yc_min <= NEAR_METERS:
                cross_near += 1
        meta["crossIn"] = cross_in
        meta["crossNear"] = cross_near
        meta["dongsCount"] = len(gu["dongs"])
    elif gu_key == "bucheon":
        meta["crossIn"] = sum(1 for x in items if x["status"] == "inside" and x.get("zoneCross") and not x.get("check"))
        meta["crossNear"] = sum(1 for x in items if x["status"] == "near" and x.get("nearCross") and not x.get("check"))
        meta["dongsCount"] = len(gu["dongs"])
        meta["zoneSource"] = gu.get("zoneSource", "")
        if gu_key == "bucheon":
            meta["boundaryNote"] = (
            "부천시 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
            "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/인접 판정에 반영 · "
            "나머지 %d곳은 공개 경계 미확보로 부천시 정비사업 통합 홈페이지 표로보기·고시 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
            % (len(zones), zones_public, zones_ref)
        )
    elif gu_key == "gwangmyeong" or gu_key in SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
        meta["crossIn"] = sum(1 for x in items if x["status"] == "inside" and x.get("zoneCross") and not x.get("check"))
        meta["crossNear"] = sum(1 for x in items if x["status"] == "near" and x.get("nearCross") and not x.get("check"))
        meta["dongsCount"] = len(gu["dongs"])
        meta["zoneSource"] = gu.get("zoneSource", "")
        if gu_key == "gwangmyeong":
            meta["boundaryNote"] = (
                "광명시 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 광명시 정비사업 추진현황(2026.4.29)·경기도 도시정비사업 추진현황(2026 2Q)·경기도 가로주택정비사업 추진현황·광명시 고시공고·보도 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (len(zones), zones_public, zones_ref)
            )
        elif gu_key in SW5_GUS:
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8)·시 고시공고 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref)
            )
        elif gu_key in GY_GUS:   # 경기도 고양시(덕양·일산동·일산서)
            if zones_public == 0:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳은 공개 경계 미확보로 일산 노후계획도시 아파트21구역(백송마을 1·2·3·5단지) 특별정비계획 결정·특별정비구역(선도지구) 지정 및 지형도면 고시(고양시 고시 제2026-352호, 2026.12.18) 기반 위치 참고 원(면적 비례 · 공식 경계 아님, 판정 제외) — "
                    "국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 일산동구 공개 경계 없음 · 경매물건 구역 안/인접 판정은 공개 경계가 있는 다른 지역(고양시 덕양구·일산서구 및 서울·경기 공개 경계 전체) 구역과 교차 판정"
                    % (gu["name"], len(zones))
                )
            else:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                    "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                    "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·고양시 재정비촉진지구 추진현황(2026-11-30 기준)·고양시 소규모주택정비사업 추진현황(2026-11-30 기준)·고양시 고시(2026) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                    % (gu["name"], len(zones), zones_public, zones_ref)
                )
        elif gu_key in PAJU_GUS:   # 경기도 파주시
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref)
            )
        elif gu_key in YONGIN_GUS:   # 경기도 용인시(수지·기흥·처인)
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref)
            )
        elif gu_key in HNG_GUS:   # 경기도 하남시·남양주시·구리시
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8)%s 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref, ("·남양주시 재정비촉진사업 현황(2026 3분기)·남양주시 고시(2026)" if gu_key == "namyangju" else ("·구리시 도시재정비센터·구리시 고시·공고(2025~2026)" if gu_key == "guri" else "·하남시 고시·공고(2025~2026)")))
            )
        elif gu_key in UJB_GUS:   # 경기도 의정부시
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8)·의정부시 고시·공고(2022~2026) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref)
            )
        elif gu_key in GIMPO_GUS:   # 경기도 김포시
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳(재정비촉진구역 재개발 3곳 — 북변3·4·5구역 · 주거환경개선 2곳 — 서암·양곡마을)은 모두 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "공개 경계가 확인되어 실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "공개 경계 미확보 참고 원 없음(가로주택정비·소규모재건축·소규모재개발·자율주택정비 고시 없음 · 김포시 고시·공고 2019~2026 · 용도지역지구정보에 있으나 도시계획시설사업인 북변6은 정비사업이 아니어서 제외)"
                % (gu["name"], len(zones))
            )
        elif gu_key in GWANGJU_GUS:   # 경기도 광주시 (2026-12-27 기준 지정 정비구역 0곳)
            meta["boundaryNote"] = (
                "광주시 정비구역 0곳(2026-12-27 기준) — 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 광주시 공개 경계 0피처 · "
                "경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) 24개 시에 광주시 없음(0행) · 국토교통부 전국 도시정비사업 통합 데이터(2026-05-18) 경기도 광주시 0행 · "
                "광주시 고시·공고·GH 확인상 공공재개발 역동구역은 후보지 선정(2022.11)·정비계획 입안제안(2026.07) 단계로 정비구역 지정 전(2027 상반기 예정)이라 미포함, "
                "경기도 가로주택정비사업 추진현황(2026.8) 경안동 38-20 (가칭)경안동 가로주택정비사업은 조합 미설립·사업취소·기타(사업중단)로 제외, "
                "광주상설시장 정비사업은 「전통시장 및 상점가 육성을 위한 특별법」 사업으로 도시정비법 정비구역이 아니어서 제외 · "
                "경매물건 구역 안/경계 60m 인접 판정은 공개 경계가 있는 다른 지역(서울 25개 구·경기·인천광역시 11개 구·군 공개 경계 전체) 구역과 교차 판정"
            )
        elif gu_key in YANGJU_GUS:   # 경기도 양주시 (2026-12-27 기준 지정 정비구역 0곳)
            meta["boundaryNote"] = (
                "양주시 정비구역 0곳(2026-12-27 기준) — 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 양주시 공개 경계 0피처 · "
                "경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준) 일반정비구역 576행에 양주시 0행 · 국토교통부 전국 도시정비사업 통합 데이터(2026-05-18) 경기도 양주시 0행 · "
                "경기도 가로주택정비사업 추진현황(2026.8) 양주시 0행 · 양주시 고시·공고(2025~2026) 확인상 지정 정비구역·소규모재건축·소규모재개발·자율주택정비 고시 없음 · "
                "양주시 도시·주거환경정비기본계획(2011.05.20, 2035)은 정비예정구역 단계이며 신산Ⅰ·Ⅱ·덕계Ⅰ·Ⅱ·Ⅳ 5개소는 2021-11-15 해제 · "
                "덕계동 덕계5구역은 정비예정구역 지정(2026-06-08 공개 서비스 확인) 단계로 정비구역 지정 전이라 미포함 · "
                "회정지구·용암1지구·백석지구·양주역세권·양주샘내·가석지구는 도시개발사업, 덕계공업지구 특별계획구역(지웰 엘리움 양주 덕계역)은 지구단위계획 특별계획구역, "
                "회천지구는 택지개발지구, 양주장흥은 공공주택지구(2026-07-31 국토부 고시), 삼숭지역주택조합은 지역주택조합, 덕정역 공간혁신구역은 공간재구조화사업으로 도시정비법 정비구역이 아니어서 제외 · "
                "경매물건 구역 안/경계 60m 인접 판정은 공개 경계가 있는 다른 지역(서울 25개 구·경기·인천광역시 11개 구·군 공개 경계 전체) 구역과 교차 판정"
            )
        elif gu_key in IC3_GUS:   # 인천광역시 강화군·옹진군 (잔여 2개 군)
            if len(zones) == 0:
                meta["boundaryNote"] = (
                    "%s 정비구역 0곳 — 인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준)에 %s 지정 정비구역 없음 · "
                    "국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 %s 공개 경계 없음 · "
                    "경매물건 구역 안/경계 60m 인접 판정은 공개 경계가 있는 다른 지역(서울 25개 구·경기·인천광역시 11개 구·군 공개 경계 전체) 구역과 교차 판정"
                    % (gu["name"], gu["name"], gu["name"])
                )
            else:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                    "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                    "나머지 %d곳은 공개 경계 미확보로 인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                    % (gu["name"], len(zones), zones_public, zones_ref)
                )
        elif gu_key in IC2_GUS:   # 인천광역시 2차 4개 구(미추홀·연수·제물포·영종)
            if len(zones) == 0:
                meta["boundaryNote"] = (
                    "%s 정비구역 0곳 — 인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준)에 %s 지정 정비구역 없음 · "
                    "국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 %s 공개 경계 없음 · "
                    "경매물건 구역 안/경계 60m 인접 판정은 공개 경계가 있는 다른 지역(서울 25개 구·경기·인천광역시 11개 구·군 공개 경계 전체) 구역과 교차 판정"
                    % (gu["name"], gu["name"], gu["name"])
                )
            else:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                    "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                    "나머지 %d곳은 공개 경계 미확보로 인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준)·구 고시 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                    % (gu["name"], len(zones), zones_public, zones_ref)
                )
        elif gu_key in IC_GUS:   # 인천광역시 1차 5개 구(부평·계양·남동·서해·검단)
            meta["boundaryNote"] = (
                "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                "나머지 %d곳은 공개 경계 미확보로 인천광역시 도시 및 주거환경 정비사업 추진현황(2026-11-30 기준)·인천광역시 소규모주택정비사업 추진현황(2026-09-30 기준) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                % (gu["name"], len(zones), zones_public, zones_ref)
            )
        else:  # 경기권 3개 시(과천·성남·수원)
            if zones_public == 0:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳은 공개 경계 미확보로 성남시 분당 노후계획도시 특별정비구역 지정 고시(2026.01.19·2026.01.27·결합 2026.05.05) 기반 위치 참고 원(면적 비례 · 공식 경계 아님, 판정 제외) — "
                    "국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준)에 분당구 공개 경계 없음 · 경매물건 구역 안/인접 판정은 공개 경계가 있는 다른 지역(수정·중원·수원·과천 등) 구역과 교차 판정"
                    % (gu["name"], len(zones))
                )
            else:
                meta["boundaryNote"] = (
                    "%s 정비구역 %d곳 중 공개 경계가 확인된 %d곳은 국토교통부 용도지역지구정보(도시및주거환경정비/정비구역, CC BY, 2026-12-09 기준) "
                    "실제 구역 경계(polys, isPublicBoundary=true)로 표시하고 경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구·부천시·광명시·경기 서남권 5개 시·경기권 3개 시·경기도 고양시·파주시·용인시·하남시·구리시·남양주시·의정부시·김포시·인천광역시 11개 구·군 공개 경계 전체 교차 판정) · "
                    "나머지 %d곳은 공개 경계 미확보로 경기도 도시정비사업 추진현황(2026 3분기, 2026-09-30 기준)·경기도 가로주택정비사업 추진현황(2026.8)·수원시 고시·공고(2025~2026)·성남시 분당 특별정비구역 고시(2026) 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
                    % (gu["name"], len(zones), zones_public, zones_ref)
                )
    elif gu_key in ("eunpyeong", "seodaemun", "mapo", "yeongdeungpo", "guro", "geumcheon", "dongjak", "gwanak", "seocho", "gangnam", "songpa", "gangdong", "dobong", "gangbuk", "seongbuk", "nowon", "jungnang", "gwangjin", "dongdaemun", "seongdong", "yongsan", "jongno", "junggu"):
        meta["crossIn"] = sum(1 for x in items if x["status"] == "inside" and x.get("zoneCross") and not x.get("check"))
        meta["crossNear"] = sum(1 for x in items if x["status"] == "near" and x.get("nearCross") and not x.get("check"))
        meta["dongsCount"] = len(gu["dongs"])
        meta["zoneSource"] = gu.get("zoneSource", "")
        meta["boundaryNote"] = (
            "서울시 서울플랜+ 도시계획사업 공간정보(OA-22712, 2026.09 배포 SHP)에서 추출한 실제 정비구역 경계 %d곳(polys, isPublicBoundary=true)을 표시하고 "
            "경매물건 구역 안/경계 60m 인접 판정에 반영(서울 25개 구 공개 경계 전체 교차 판정) · "
            "공개 경계가 없는 최근 선정 구역(신통기획 후보지·모아타운·재건축·도심복합 등) %d곳은 서울시 선정 공고·정보몽땅·국토부 공고 기반 위치 참고 원(공식 경계 아님, 판정 제외)"
            % (zones_public, zones_ref)
        )

    for d in gu["dongs"]:
        dk, dname, short = d[0], d[1], d[2]
        lst = [x for x in items if x["dongKey"] == dk]
        st = stat_meta(lst)
        if gu_key == "yangcheon":
            # build_data.py 와 동일: dongKeys 에 속하면 그 동 구역으로 센다(신정1-3 교차 구역 포함)
            zs = [z for z in zones if dk in (z.get("dongKeys") or [])]
        else:
            zs = [z for z in zones if z["dong"] == dname]
        st["dong"] = dname
        st["short"] = short
        if gu_key == "bucheon":
            st["bcGu"] = d[3]
        st.update(dict(
            zones=len(zs),
            zonesPublic=sum(1 for z in zs if z.get("isPublicBoundary")),
            zonesRef=sum(1 for z in zs if z.get("ref")),
        ))
        if gu_key in ("gangseo", "bucheon"):
            st["zonesCross"] = len([z for z in zones if dk in (z.get("dongKeys") or []) and z["dong"] != dname])
        if gu_key in ("bucheon", "gwangmyeong") or gu_key in SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
            st["refIn"] = sum(1 for x in lst if x["refIn"])
            st["refNear"] = sum(1 for x in lst if x["refNear"])
        meta["dongs"][dk] = st

    D = dict(gu=gu["name"], guKey=gu_key, asOf=today.strftime("%Y-%m-%d"),
             meta=meta, zones=zones, items=items, groups=groups)

    # ---- manifest 구 항목
    old_views = {}
    if man_gu:
        old_views = {d["key"]: d.get("view") for d in man_gu.get("dongs", [])}
    man_dongs = []
    for d in gu["dongs"]:
        dk, dname, short = d[0], d[1], d[2]
        entry = dict(key=dk, name=dname, short=short)
        if gu_key == "bucheon":
            entry["bcGu"] = d[3]
        # 동 선택 시 기본 지도 범위(view): 기존 manifest 값을 그대로 유지(없을 때만 계산)
        entry["view"] = old_views.get(dk) or view_of(dk, dname, items, zones, None, gu_key)
        man_dongs.append(entry)

    by_dong = {}
    for d in gu["dongs"]:
        dk = d[0]
        st = meta["dongs"][dk]
        if gu_key == "yangcheon":
            by_dong[dk] = {k: st[k] for k in ("dong", "short", "total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases",
                                               "zones", "zonesPublic", "zonesRef")}
        elif gu_key == "gangseo":
            by_dong[dk] = {k: st[k] for k in ("dong", "short", "total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases",
                                               "zones", "zonesPublic", "zonesRef", "zonesCross")}
        elif gu_key == "bucheon":
            by_dong[dk] = {k: st[k] for k in ("dong", "short", "bcGu", "total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases",
                                               "zones", "zonesPublic", "zonesRef", "zonesCross")}
        elif gu_key == "gwangmyeong" or gu_key in SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
            by_dong[dk] = {k: st[k] for k in ("dong", "short", "total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases",
                                               "zones", "zonesPublic", "zonesRef", "refIn", "refNear")}
        else:
            by_dong[dk] = {k: st[k] for k in ("dong", "short", "total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases",
                                               "zones", "zonesPublic", "zonesRef")}

    man_gu_new = dict(key=gu_key, name=gu["name"], short=gu["short"])
    if gu.get("region"):
        man_gu_new["region"] = gu["region"]
    man_gu_new.update(dict(
        file="data/" + gu["file"],
        title=gu["manifest_title"],
        asOf=today.strftime("%Y-%m-%d"),
        source=SRC_NOTE,
        window=window,
        window2=window2,
        dongs=man_dongs,
        stats=dict(items=meta["total"], cases=meta["cases"], inside=meta["inside"], near=meta["near"],
                   outside=meta["outside"], check=meta.get("check", 0), checkCoord=meta.get("checkCoord", 0),
                   checkBoundary=meta.get("checkBoundary", 0), insideCases=meta["insideCases"], zones=meta["zones"],
                   zonesPublic=meta["zonesPublic"], zonesRef=meta["zonesRef"], byDong=by_dong),
    ))

    # ---- 키워드 태그 집계 (HUG · 대항력포기 · 대위변제 등)
    tag_counts = {}
    tagged_n = 0
    tag_samples = []
    for it in items:
        ts = it.get("specialTags")
        if not ts:
            continue
        tagged_n += 1
        for t in ts:
            tag_counts[t] = tag_counts.get(t, 0) + 1
        if len(tag_samples) < 8:
            tag_samples.append(dict(saNo=it["saNo"], mokmulSer=it["mokmulSer"], srnSaNo=it["srnSaNo"], dongKey=it["dongKey"],
                                    maeGiil=it["maeGiil"], minPrice=it["minPrice"], status=it["status"],
                                    specialTags=ts, bigoSnippet=it.get("bigoSnippet")))

    return D, man_gu_new, dict(skipped=skipped, needs=[dict(saNo=n["saNo"], srnSaNo=n["srnSaNo"], mokmulSer=n["mokmulSer"],
                                                                dongKey=n["dongKey"], addr=n["addr"][:90]) for n in needs],
                                coord_stat=stat, n14=n14, nsched=nsched, tagged=tagged_n, tag_counts=tag_counts,
                                tag_samples=tag_samples)


# ------------------------------------------------------------------ 기존 데이터로 판정 로직만 검증 (--self-check)
def self_check(zones_by_gu):
    result = {}
    for gu in GUS:
        gk = gu["key"]
        D = json.load(open(os.path.join(DATA_DIR, gu["file"]), encoding="utf-8"))
        items = copy.deepcopy(D["items"])
        orig = D["items"]
        for it in items:
            it.pop("_ycHit", None)
            it.pop("_ycMin", None)
        run_judges(gu, items, zones_by_gu, orig)

        mism = 0
        samples = []
        for a, b in zip(orig, items):
            bad = {}
            for k in ("status", "zoneId", "zoneDepth", "nearId", "nearDist", "refIn", "refNear", "check", "checkKind"):
                if a.get(k) != b.get(k):
                    bad[k] = (a.get(k), b.get(k))
            for k in ("zoneCross", "nearCross"):
                if (a.get(k) or None) != (b.get(k) or None):
                    bad[k] = (a.get(k), b.get(k))
            if bad:
                mism += 1
                if len(samples) < 5:
                    samples.append(dict(id=a.get("id"), srnSaNo=a.get("srnSaNo"), diff=bad))
        result[gk] = dict(items=len(orig), mismatches=mism, samples=samples)
    return result


# ------------------------------------------------------------------ 지번 좌표 기준 일괄 재판정 (--rejudge, 네트워크 수집 없음)
def rejudge_all(old, manifest, zones_by_gu, jibun_cache, cache_dirty, today, only=None, dry_run=False):
    """기존 59개 지역 물건 좌표를 지번 캐시(카카오 지번) 1순위로 다시 잡고 구역 판정·집계·manifest 재계산."""
    targets = [g for g in GUS if (not only or g["key"] in only)]
    man = copy.deepcopy(manifest)
    man_by_key = {g["key"]: g for g in man.get("gus", [])}
    today_s = today.strftime("%Y-%m-%d")
    lines = ["== 지번 좌표 기준 일괄 재판정 (%s) ==" % ("드라이런" if dry_run else "저장"), ""]
    tot_changed = 0
    tot = dict(items=0, inside=0, near=0, outside=0, check=0, checkCoord=0, checkBoundary=0)
    for gu in targets:
        gk = gu["key"]
        D = old[gk]
        items = copy.deepcopy(D["items"])
        stat = dict(kept=0, epsg=0, kakao=0, centroid=0, cache=0, jibun=0, jibun_new=0, jibun_missing=0, court=0, coordCheck=0)
        changed = 0
        for it in items:
            old_lat, old_lon = it.get("lat"), it.get("lon")
            court_ll = None
            if it.get("coordLat") is not None and it.get("coordLon") is not None:
                court_ll = (it["coordLat"], it["coordLon"])
            elif it.get("coordSrc") != "kakao_jibun" and old_lat is not None:
                court_ll = (old_lat, old_lon)
            lotno = (it.get("lotno") or "").strip()
            jib, need_check = lookup_jibun_coord(gu, it["dong"], lotno, jibun_cache, rest_key=None, stat=stat, cache_dirty=cache_dirty)
            it.pop("coordNeedsCheck", None)
            it.pop("courtCoordDiffM", None)
            if jib is not None:
                it["lat"], it["lon"] = jib["lat"], jib["lon"]
                it["coordSrc"] = jib.get("src") or "kakao_jibun"
                if court_ll is not None:
                    it["coordLat"], it["coordLon"] = round(court_ll[0], 6), round(court_ll[1], 6)
                    it["courtCoordDiffM"] = round(dist_point_m(jib["lon"], jib["lat"], court_ll[1], court_ll[0]), 1)
                it.pop("needsGeocode", None)
            elif (old_lat is not None and old_lon is not None and it.get("coordSrc") not in (None, "court")
                  and not it.get("coordNeedsCheck")):
                # 지번 캐시 파일이 없어도 기존 확정 지번 좌표는 그대로 유지한다.
                it["lat"], it["lon"] = old_lat, old_lon
                it["coordSrc"] = it.get("coordSrc") or "kakao_jibun"
                if court_ll is not None:
                    it["coordLat"], it["coordLon"] = round(court_ll[0], 6), round(court_ll[1], 6)
                    it["courtCoordDiffM"] = round(dist_point_m(old_lon, old_lat, court_ll[1], court_ll[0]), 1)
                it.pop("needsGeocode", None)
            else:
                if court_ll is not None:
                    it["lat"], it["lon"] = round(court_ll[0], 6), round(court_ll[1], 6)
                it["coordLat"], it["coordLon"] = round(it["lat"], 6), round(it["lon"], 6)
                it["coordSrc"] = "court"
                it["coordNeedsCheck"] = True
            if it["lat"] != old_lat or it["lon"] != old_lon:
                changed += 1
        for it in items:
            it.pop("_ycHit", None)
            it.pop("_ycMin", None)
        run_judges(gu, items, zones_by_gu, D["items"])
        groups = build_groups(items)
        # meta·dongs 다시 계산(나머지 설명 필드 보존)
        meta = D["meta"]
        m = stat_meta(items)
        meta.update(dict(total=m["total"], inside=m["inside"], near=m["near"], outside=m["outside"],
                         check=m["check"], checkCoord=m["checkCoord"], checkBoundary=m["checkBoundary"],
                         cases=m["cases"], insideCases=m["insideCases"],
                         refIn=sum(1 for x in items if x["refIn"]), refNear=sum(1 for x in items if x["refNear"])))
        if gk == "gangseo":
            cross_in = 0
            cross_near = 0
            for it in items:
                yc_hit = it.pop("_ycHit", False)
                yc_min = it.pop("_ycMin", 1e9)
                if it.get("check"):
                    continue
                if yc_hit:
                    cross_in += 1
                elif yc_min <= NEAR_METERS:
                    cross_near += 1
            meta["crossIn"] = cross_in
            meta["crossNear"] = cross_near
        elif gk in ("bucheon", "gwangmyeong", "eunpyeong", "seodaemun", "mapo", "yeongdeungpo", "guro", "geumcheon", "dongjak", "gwanak", "seocho", "gangnam", "songpa", "gangdong", "dobong", "gangbuk", "seongbuk", "nowon", "jungnang", "gwangjin", "dongdaemun", "seongdong", "yongsan", "jongno", "junggu") + SW5_GUS + GG3_GUS + GY_GUS + PAJU_GUS + YONGIN_GUS + HNG_GUS + UJB_GUS + GIMPO_GUS + IC_GUS + IC2_GUS + IC3_GUS + GWANGJU_GUS + YANGJU_GUS:
            meta["crossIn"] = sum(1 for x in items if x["status"] == "inside" and x.get("zoneCross") and not x.get("check"))
            meta["crossNear"] = sum(1 for x in items if x["status"] == "near" and x.get("nearCross") and not x.get("check"))
        meta["date"] = today_s
        for d in gu["dongs"]:
            dk, dname = d[0], d[1]
            lst = [x for x in items if x["dongKey"] == dk]
            st = stat_meta(lst)
            ost = meta["dongs"].setdefault(dk, {})
            ost.update({k: st[k] for k in ("total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases", "insideCases")})
            if "refIn" in ost:
                ost["refIn"] = sum(1 for x in lst if x["refIn"])
                ost["refNear"] = sum(1 for x in lst if x["refNear"])
        D["items"] = items
        D["groups"] = groups
        D["asOf"] = today_s
        mg = man_by_key.get(gk)
        if mg is not None:
            st_g = mg.setdefault("stats", {})
            st_g.update({k: meta[k] for k in ("total", "cases", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "insideCases")})
            st_g["items"] = meta["total"]
            st_g.pop("total", None)
            bd = st_g.setdefault("byDong", {})
            for d in gu["dongs"]:
                dk = d[0]
                st = meta["dongs"][dk]
                o = bd.setdefault(dk, {})
                for k in ("total", "inside", "near", "outside", "check", "checkCoord", "checkBoundary", "cases"):
                    o[k] = st[k]
                if "refIn" in o or "refIn" in st:
                    o["refIn"] = st.get("refIn", 0)
                    o["refNear"] = st.get("refNear", 0)
            mg["asOf"] = today_s
        tot["items"] += m["total"]; tot["inside"] += m["inside"]; tot["near"] += m["near"]; tot["outside"] += m["outside"]
        tot["check"] += m["check"]; tot["checkCoord"] += m["checkCoord"]; tot["checkBoundary"] += m["checkBoundary"]
        tot_changed += changed
        lines.append("  %-16s 좌표변경 %3d / %4d · 안 %4d · 인접 %4d · 밖 %4d · 확인필요 %2d (좌표 %d · 경계 %d) · 지번캐시 %d · 지번없음 %d"
                     % (gk, changed, m["total"], m["inside"], m["near"], m["outside"], m["check"], m["checkCoord"], m["checkBoundary"], stat["jibun"], stat["jibun_missing"]))
        if not dry_run:
            dump_json(os.path.join(DATA_DIR, gu["file"]), D, pretty=False)
    man["updated"] = today_s
    man["asOf"] = today_s
    if not dry_run:
        dump_json(MANIFEST_PATH, man, pretty=True)
        if cache_dirty[0]:
            save_jibun_cache(jibun_cache)
    lines.append("")
    lines.append("  합계: 물건 %d · 구역 안 %d · 인접 %d · 밖 %d · 확인 필요 %d (좌표 %d · 경계 %d) · 좌표 변경 %d건"
                 % (tot["items"], tot["inside"], tot["near"], tot["outside"], tot["check"], tot["checkCoord"], tot["checkBoundary"], tot_changed))
    print("\n".join(lines), flush=True)
    return 0


# ------------------------------------------------------------------ 메인
def parse_args(argv):
    args = dict(dry_run=False, only=None, out_dir=None, report=None, self_check=False, rejudge=False, allow_drop=None)
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry-run":
            args["dry_run"] = True
        elif a == "--self-check":
            args["self_check"] = True
        elif a == "--allow-drop" and i + 1 < len(argv):
            # 안전 가드 1회 수동 허용 — 쉼표로 구분해 정확히 이름을 댄 항목만 통과(기본값 없음 = 가드 그대로 동작)
            #   gu/dong  예: gwangmyeong/gm_cheolsan   · 구 전체: gwangmyeong/* · 물건상세검색: gwangmyeong/detail14
            args["allow_drop"] = argv[i + 1]
            i += 1
        elif a == "--rejudge":
            args["rejudge"] = True
        elif a == "--only" and i + 1 < len(argv):
            args["only"] = [x.strip() for x in argv[i + 1].split(",") if x.strip()]
            i += 1
        elif a == "--out-dir" and i + 1 < len(argv):
            args["out_dir"] = argv[i + 1]
            i += 1
        elif a == "--report" and i + 1 < len(argv):
            args["report"] = argv[i + 1]
            i += 1
        elif a in ("-h", "--help"):
            print(__doc__)
            raise SystemExit(0)
        else:
            print("알 수 없는 인자:", a)
            raise SystemExit(2)
        i += 1
    return args


def dump_json(path, obj, pretty=False):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if pretty:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        else:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def emit_summary(lines, report):
    """표준출력 + GITHUB_STEP_SUMMARY + --report 파일."""
    text = "\n".join(lines)
    print(text, flush=True)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as f:
                f.write("## 경매지도 자동 갱신 결과\n\n```\n" + text + "\n```\n")
        except Exception:  # noqa: BLE001
            pass
    if report.get("report_path"):
        with open(report["report_path"], "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)


def main(argv):
    args = parse_args(argv)
    today = datetime.now(KST).date()
    d_from = today + timedelta(days=15)
    d_to = today + timedelta(days=60)
    d_to14 = today + timedelta(days=14)

    # ---- 기존 데이터 로드
    old = {}
    for gu in GUS:
        old[gu["key"]] = json.load(open(os.path.join(DATA_DIR, gu["file"]), encoding="utf-8"))
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    man_by_key = {g["key"]: g for g in manifest.get("gus", [])}
    zones_by_gu = {gu["key"]: old[gu["key"]]["zones"] for gu in GUS}

    jibun_cache = load_jibun_cache()
    cache_dirty = [False]

    if args["rejudge"]:
        return rejudge_all(old, manifest, zones_by_gu, jibun_cache, cache_dirty, today,
                           only=args["only"], dry_run=args["dry_run"])

    if args["self_check"]:
        res = self_check(zones_by_gu)
        lines = ["== self-check (기존 데이터 재판정 → 저장된 판정과 비교) =="]
        ok = True
        for gk, r in res.items():
            lines.append("  %-10s items=%d mismatches=%d" % (gk, r["items"], r["mismatches"]))
            if r["mismatches"]:
                ok = False
                for s in r["samples"]:
                    lines.append("     " + json.dumps(s, ensure_ascii=False))
        print("\n".join(lines))
        return 0 if ok else 1

    targets = [g for g in GUS if (not args["only"] or g["key"] in args["only"])]
    if not targets:
        print("--only 대상 없음:", args["only"])
        return 2

    rest_key = os.environ.get("KAKAO_REST_API_KEY") or os.environ.get("KAKAO_API_KEY") or None
    sched_session = CourtSession(WARM_SCHED_URL, "매각예정물건(PGJ157M01)")
    detail_session = CourtSession(WARM_DETAIL_URL, "물건상세검색(PGJ151F01)")
    log = []
    report = dict(started_kst=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
                  today=today.strftime("%Y-%m-%d"),
                  windows=dict(sched="%s~%s" % (d_from.strftime("%Y%m%d"), d_to.strftime("%Y%m%d")),
                               detail="%s~%s" % (today.strftime("%Y%m%d"), d_to14.strftime("%Y%m%d"))),
                  dry_run=args["dry_run"], gus={}, aborted=False, abort_reason=None,
                  report_path=args["report"])

    # ---- 1) 수집
    raw = {}
    try:
        for gu in targets:
            rs = fetch_window(sched_session, gu, "sched", d_from.strftime("%Y%m%d"), d_to.strftime("%Y%m%d"))
            log.append("[fetch/sched] %s: total=%d fetched=%d per_sgg=%s" % (gu["key"], rs["total"], rs["fetched"], rs["per_sgg"]))
            time.sleep(SLEEP_SECONDS)
            rd = fetch_window(detail_session, gu, "detail", today.strftime("%Y%m%d"), d_to14.strftime("%Y%m%d"))
            log.append("[fetch/detail] %s: total=%d fetched=%d per_sgg=%s" % (gu["key"], rd["total"], rd["fetched"], rd["per_sgg"]))
            time.sleep(SLEEP_SECONDS)
            raw[gu["key"]] = dict(sched=rs, detail=rd)
    except FetchError as e:
        report["aborted"] = True
        report["abort_reason"] = str(e)
        lines = ["❌ 안전 중단: " + str(e), "기존 데이터 파일은 그대로 두었습니다."] + log
        emit_summary(lines, report)
        return 1

    # ---- 2) 구 데이터 조립 + 안전 가드
    new_data = {}
    new_man = {}
    abort_reasons = []
    warnings = []
    allow_drop = set(x.strip() for x in (args.get("allow_drop") or "").split(",") if x.strip())
    # 1회 수동 허용 파일(scripts/safety_allow_drop.json: {"date":"YYYY-MM-DD","tokens":["gu/dong", ...]})
    # — 오늘(KST) 날짜와 정확히 같을 때만 쓰이고, 다른 날에는 무시된다(기본 가드 그대로).
    allow_path = os.path.join(HERE, "safety_allow_drop.json")
    if os.path.exists(allow_path):
        try:
            with open(allow_path, encoding="utf-8") as f:
                allow_cfg = json.load(f)
            if str(allow_cfg.get("date") or "") == today.isoformat():
                allow_drop |= set(str(x).strip() for x in (allow_cfg.get("tokens") or []) if str(x).strip())
            else:
                sys.stderr.write("[safety] safety_allow_drop.json 날짜(%s) ≠ 오늘(%s) — 무시\n" % (allow_cfg.get("date"), today.isoformat()))
        except Exception as e:  # noqa: BLE001 - 허용 파일이 깨져 있으면 무시(가드 유지)
            sys.stderr.write("[safety] safety_allow_drop.json 읽기 실패 — 무시: %r\n" % (e,))
    overrides = []

    def guard_hit(token, reason):
        """안전 가드 위반 — --allow-drop 으로 이름을 댄 항목만 통과시키고, 나머지는 중단 사유로 모은다."""
        if token in allow_drop:
            overrides.append("%s — %s" % (token, reason))
            return
        abort_reasons.append(reason)

    for gu in targets:
        gk = gu["key"]
        try:
            D, man_gu_new, extra = build_gu_data(gu, old[gk], zones_by_gu, man_by_key.get(gk), today,
                                                 raw[gk]["sched"], raw[gk]["detail"], rest_key,
                                                 d_from, d_to, d_to14, jibun_cache, cache_dirty)
        except Exception as e:  # noqa: BLE001 - 조립 실패도 덮어쓰지 않고 중단
            abort_reasons.append("%s 데이터 조립 실패: %r" % (gk, e))
            continue
        new_data[gk] = D
        new_man[gk] = man_gu_new

        old_items = old[gk]["items"]
        new_items = D["items"]
        old_total, new_total = len(old_items), len(new_items)

        # (a) 구 전체 50% 이상 급감
        if old_total >= 1 and new_total <= old_total * SAFETY_DROP_RATIO:
            guard_hit("%s/*" % gk, "%s 전체 건수 급감: %d → %d (기존의 %.0f%%) — 사이트 점검/오류 의심"
                      % (gk, old_total, new_total, 100.0 * new_total / old_total))

        # (b) 동별 50% 이상 급감 (기존 8건 이상인 동만)
        old_by_dk = {}
        for o in old_items:
            old_by_dk[o.get("dongKey")] = old_by_dk.get(o.get("dongKey"), 0) + 1
        new_by_dk = {}
        for n in new_items:
            new_by_dk[n["dongKey"]] = new_by_dk.get(n["dongKey"], 0) + 1
        for dk, oc in old_by_dk.items():
            nc = new_by_dk.get(dk, 0)
            if oc >= SAFETY_DONG_MIN_OLD and nc <= oc * SAFETY_DROP_RATIO:
                guard_hit("%s/%s" % (gk, dk), "%s/%s 동 건수 급감: %d → %d" % (gk, dk, oc, nc))

        # (c) 물건상세검색(오늘~+14일) 건수 50% 이상 급감
        old14 = sum(1 for o in old_items if o.get("src14"))
        new14 = extra["n14"]
        if old14 >= 6 and new14 <= old14 * SAFETY_DROP_RATIO:
            guard_hit("%s/detail14" % gk, "%s 물건상세검색 건수 급감: %d → %d" % (gk, old14, new14))

        # ---- 보고용 비교
        old_by_key = {(o["saNo"], int(o["mokmulSer"])): o for o in old_items}
        new_by_key = {(n["saNo"], n["mokmulSer"]): n for n in new_items}
        kept = [k for k in new_by_key if k in old_by_key]
        added = [k for k in new_by_key if k not in old_by_key]
        removed = [k for k in old_by_key if k not in new_by_key]
        jud_changes = []
        for k in kept:
            o, n = old_by_key[k], new_by_key[k]
            diff = {}
            for f in ("status", "zoneId", "nearId", "nearDist", "zoneDepth"):
                if o.get(f) != n.get(f):
                    diff[f] = (o.get(f), n.get(f))
            if diff:
                jud_changes.append(dict(saNo=k[0], mokmulSer=k[1], srnSaNo=n["srnSaNo"], dongKey=n["dongKey"], diff=diff))
        om, nm = old[gk]["meta"], D["meta"]
        report["gus"][gk] = dict(
            old_total=old_total, new_total=new_total, delta=new_total - old_total,
            added=len(added), removed=len(removed), kept=len(kept),
            added_list=[dict(saNo=k[0], mokmulSer=k[1], srnSaNo=new_by_key[k]["srnSaNo"], dongKey=new_by_key[k]["dongKey"],
                             maeGiil=new_by_key[k]["maeGiil"], minPrice=new_by_key[k]["minPrice"], addr=new_by_key[k]["addr"][:70],
                             src14=bool(new_by_key[k].get("src14")))
                        for k in sorted(added)][:60],
            removed_list=[dict(saNo=k[0], mokmulSer=k[1], srnSaNo=old_by_key[k]["srnSaNo"], dongKey=old_by_key[k]["dongKey"],
                               maeGiil=old_by_key[k]["maeGiil"], addr=old_by_key[k]["addr"][:70])
                          for k in sorted(removed)][:60],
            coord_stat=extra["coord_stat"],
            needsGeocode=extra["needs"],
            skipped=extra["skipped"],
            judging_changes=jud_changes[:40],
            judging_changes_count=len(jud_changes),
            old_stats=dict(inside=om["inside"], near=om["near"], outside=om["outside"], cases=om["cases"], insideCases=om["insideCases"]),
            new_stats=dict(inside=nm["inside"], near=nm["near"], outside=nm["outside"], cases=nm["cases"], insideCases=nm["insideCases"]),
            old_by_dong=old_by_dk, new_by_dong=new_by_dk,
            window=nm["window"], window2=nm["window2"],
            n14=extra["n14"], nsched=extra["nsched"],
            zones=nm["zones"], zonesPublic=nm["zonesPublic"], zonesRef=nm["zonesRef"],
            crossIn=nm.get("crossIn"), crossNear=nm.get("crossNear"),
            refIn=nm.get("refIn"), refNear=nm.get("refNear"),
            tagged=extra["tagged"], tag_counts=extra["tag_counts"], tag_samples=extra["tag_samples"],
        )
        if extra["needs"]:
            warnings.append("%s: 좌표 미확인(needsGeocode) %d건 — 동 중심점 임시 배치: %s"
                            % (gk, len(extra["needs"]), ", ".join(x["srnSaNo"] for x in extra["needs"][:10])))
        ncoord = sum(1 for x in new_items if x.get("checkKind") == "coord")
        nbnd = sum(1 for x in new_items if x.get("checkKind") == "boundary")
        if ncoord or nbnd:
            warnings.append("%s: 확인 필요 %d건 (좌표 확인 필요 %d · 경계 확인 필요 %d) — 구역 안/밖 확정 집계에서 제외"
                            % (gk, ncoord + nbnd, ncoord, nbnd))
        if extra["skipped"]:
            warnings.append("%s: 동 매칭 실패·타 구 물건으로 제외 %d건" % (gk, len(extra["skipped"])))

    report["safety_overrides"] = overrides
    if overrides:
        warnings.append("안전 가드 수동 허용(--allow-drop) %d건: %s" % (len(overrides), " / ".join(overrides)))

    if abort_reasons:
        report["aborted"] = True
        report["abort_reason"] = "; ".join(abort_reasons)
        lines = ["❌ 안전 중단 — 기존 데이터 파일은 그대로 두었습니다."] + ["  - " + r for r in abort_reasons] + [""] + log
        emit_summary(lines, report)
        return 1

    # ---- 3) manifest 갱신 (대상 구만 교체, 나머지 구는 유지)
    man = copy.deepcopy(manifest)
    gus_list = []
    for g in man.get("gus", []):
        gus_list.append(new_man.get(g["key"], g))
    for gk, v in new_man.items():
        if gk not in [x["key"] for x in gus_list]:
            gus_list.append(v)
    man["gus"] = gus_list
    man["updated"] = today.strftime("%Y-%m-%d")
    man["asOf"] = today.strftime("%Y-%m-%d")

    if cache_dirty[0] and not args["dry_run"]:
        save_jibun_cache(jibun_cache)

    # ---- 4) 저장 or 드라이런 출력
    out_dir = args["out_dir"]
    if not args["dry_run"]:
        for gk, D in new_data.items():
            gu = next(g for g in GUS if g["key"] == gk)
            dump_json(os.path.join(DATA_DIR, gu["file"]), D, pretty=False)
        dump_json(MANIFEST_PATH, man, pretty=True)
        report["written"] = True
    else:
        report["written"] = False
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            for gk, D in new_data.items():
                gu = next(g for g in GUS if g["key"] == gk)
                dump_json(os.path.join(out_dir, gu["file"]), D, pretty=False)
            dump_json(os.path.join(out_dir, "manifest.json"), man, pretty=True)
            report["out_dir"] = out_dir

    # ---- 5) 보고
    lines = []
    lines.append("🗺️ 경매지도 자동 갱신 %s — 오늘(KST) %s%s" % (
        "드라이런(저장 안 함)" if args["dry_run"] else "저장 완료", today.strftime("%Y-%m-%d"),
        (" · 결과 폴더 " + out_dir) if (args["dry_run"] and out_dir) else ""))
    lines.append("  기간: 매각예정물건 %s~%s / 물건상세검색 %s~%s" % (
        d_from.strftime("%Y-%m-%d"), d_to.strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d"), d_to14.strftime("%Y-%m-%d")))
    for gk in new_data:
        r = report["gus"][gk]
        lines.append("")
        lines.append("■ %s · 건수 %d → %d (%+d) · 사건 %d → %d" % (
            gk, r["old_total"], r["new_total"], r["delta"], r["old_stats"]["cases"], r["new_stats"]["cases"]))
        lines.append("   판정 안/인접/일반: %d/%d/%d → %d/%d/%d · 안 사건 %d → %d" % (
            r["old_stats"]["inside"], r["old_stats"]["near"], r["old_stats"]["outside"],
            r["new_stats"]["inside"], r["new_stats"]["near"], r["new_stats"]["outside"],
            r["old_stats"]["insideCases"], r["new_stats"]["insideCases"]))
        lines.append("   유지 %d · 신규 %d · 제외(사라짐) %d · 좌표: 지번캐시 %d / 지번신규 %d / 법원좌표(확인필요) %d / 카카오주소 %d / 동중심임시 %d" % (
            r["kept"], r["added"], r["removed"],
            r["coord_stat"].get("jibun", 0), r["coord_stat"].get("jibun_new", 0), r["coord_stat"].get("court", 0),
            r["coord_stat"].get("kakao", 0), r["coord_stat"].get("centroid", 0)))
        lines.append("   유지 물건 판정 변경 %d건 · 물건상세검색 %d건 + 매각예정물건 %d건" % (
            r["judging_changes_count"], r["n14"], r["nsched"]))
        lines.append("   특별태그(HUG·대항력포기 등) %d건 %s" % (
            r["tagged"], json.dumps(r["tag_counts"], ensure_ascii=False)))
        for t in r["tag_samples"][:5]:
            lines.append("     🏷 %s m%d %s %s %s | %s" % (t["srnSaNo"], t["mokmulSer"], t["dongKey"], t["maeGiil"],
                                                           ",".join(t["specialTags"]), (t["bigoSnippet"] or "").replace("\n", " ")[:80]))
        lines.append("   window:  %s" % r["window"])
        lines.append("   window2: %s" % r["window2"])
        lines.append("   동별 건수: %s" % ", ".join("%s %d→%d" % (dk, r["old_by_dong"].get(dk, 0), r["new_by_dong"].get(dk, 0))
                                                for dk in r["new_by_dong"]))
        for ch in r["judging_changes"][:10]:
            lines.append("     판정변경 %s m%d %s: %s" % (ch["srnSaNo"], ch["mokmulSer"], ch["dongKey"],
                                                       json.dumps(ch["diff"], ensure_ascii=False)))
        for a in r["added_list"][:15]:
            lines.append("     +신규 %s m%d %s %s %s" % (a["saNo"], a["mokmulSer"], a["dongKey"], a["maeGiil"], a["addr"]))
        if len(r["added_list"]) == 0:
            pass
        for a in r["removed_list"][:10]:
            lines.append("     -제외 %s m%d %s %s %s" % (a["saNo"], a["mokmulSer"], a["dongKey"], a["maeGiil"], a["addr"]))
    if warnings:
        lines.append("")
        lines.append("⚠ 주의:")
        for w in warnings:
            lines.append("   - " + w)
    lines.append("")
    lines.append("로그:")
    for l in log:
        lines.append("   " + l)
    lines.append("요청 수: 매각예정물건 %d · 물건상세검색 %d (요청 간 %.1f초 대기)" % (
        sched_session.post_count, detail_session.post_count, SLEEP_SECONDS))
    report["warnings"] = warnings
    report["log"] = log
    report["requests"] = dict(sched=sched_session.post_count, detail=detail_session.post_count)

    emit_summary(lines, report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
