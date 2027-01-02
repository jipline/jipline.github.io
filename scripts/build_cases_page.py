#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""집라인 판례 자료실 정적 페이지 생성기.

`data/cases.json` → `cases/index.html` (검색엔진이 JS 없이 읽을 수 있는 정적 본문 + 앵커)
→ `sitemap.xml`, `robots.txt` 갱신.

새 판례 추가 방법:
  1) data/cases.json 의 "cases" 배열에 판례 1건 추가 (id, caseNumber, anchorId, date, category,
     title, summary, easyPoints, factNote, tags, keywords, lawRefs, courtCase, lawUrl,
     youtubeShortsUrl/Id, youtubeLongUrl/Id, videoNote, publishedAt, matchRules)
  2) python3 scripts/build_cases_page.py 실행
  3) git add -A && git commit && git push

주의: cases/index.html 은 이 스크립트가 통째로 다시 씀. 직접 손으로 고치지 말 것.
"""
import datetime
import html
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data', 'cases.json')
OUT_DIR = os.path.join(ROOT, 'cases')
OUT_HTML = os.path.join(OUT_DIR, 'index.html')
SITE = 'https://jipline.kr'


def e(s):
    return html.escape(str(s or ''), quote=True)


def video_html(c):
    out = []
    items = []
    if c.get('youtubeShortsUrl'):
        items.append((c['youtubeShortsUrl'], c.get('youtubeShortsId') or '', c.get('youtubeShortsLabel') or '유튜브 쇼츠', c.get('youtubeShortsLen') or ''))
    if c.get('youtubeLongUrl'):
        items.append((c['youtubeLongUrl'], c.get('youtubeLongId') or '', c.get('youtubeLongLabel') or '유튜브 롱폼', c.get('youtubeLongLen') or ''))
    for url, vid, label, length in items:
        thumb = ''
        if vid:
            thumb = ('<span class="vthumb"><img src="https://i.ytimg.com/vi/' + e(vid) + '/maxresdefault.jpg" alt="' + e(c['caseNumber']) + ' ' + e(label) + ' 썸네일" loading="lazy" width="160" height="90">'
                     '<span class="vplay" aria-hidden="true">▶</span></span>')
        out.append('<a class="video" href="' + e(url) + '" target="_blank" rel="noopener">'
                   + thumb
                   + '<span class="vcap"><b>' + e(label) + '</b>' + (('<span>길이 ' + e(length) + ' · 유튜브에서 보기 ↗</span>') if length else '<span>유튜브에서 보기 ↗</span>') + '</span>'
                   + '</a>')
    if c.get('lawUrl'):
        out.append('<a class="law" href="' + e(c['lawUrl']) + '" target="_blank" rel="noopener">국가법령정보센터 판례 원문 ↗</a>')
    if not items:
        out.append('<span class="novideo">🎬 영상 준비 중</span>')
    return '\n        '.join(out)


def search_blob(c):
    parts = [c.get('caseNumber', ''), c.get('categoryLabel', ''), c.get('title', ''), c.get('summary', ''),
             c.get('courtCase', ''), c.get('lawRefs', ''), c.get('factNote', '')]
    parts += c.get('easyPoints', []) or []
    parts += c.get('tags', []) or []
    parts += c.get('keywords', []) or []
    return re.sub(r'\s+', ' ', ' '.join(str(p) for p in parts)).strip().lower()


def case_card(c):
    anchor = c.get('anchorId') or c['caseNumber']
    points = '\n        '.join('<li>' + e(p) + '</li>' for p in (c.get('easyPoints') or []))
    facts = []
    facts.append('<span><b>사건번호</b> ' + e(c['caseNumber']) + '</span>')
    facts.append('<span><b>선고일</b> ' + e(c.get('dateLabel') or c.get('date') or '') + '</span>')
    if c.get('lawRefs'):
        facts.append('<span><b>참조조문</b> ' + e(c['lawRefs']) + '</span>')
    vnote = ('\n      <p class="vnote">※ ' + e(c['videoNote']) + '</p>') if c.get('videoNote') else ''
    return f'''    <article class="case" id="{e(anchor)}" data-id="{e(c['id'])}" data-cat="{e(c.get('category', ''))}" data-search="{e(search_blob(c))}">
      <div class="case-top">
        <span class="cnum">{e(c['caseNumber'])}</span>
        <span class="cdate">{e(c.get('dateLabel') or c.get('date') or '')} 선고</span>
        <span class="ctag">{e(c.get('categoryLabel', ''))}</span>
        <a class="anchor" href="#{e(anchor)}" aria-label="{e(c['caseNumber'])} 판례 링크">#{e(anchor)}</a>
      </div>
      <h2 class="ctitle">{e(c['title'])}</h2>
      <p class="csum"><b>한 줄 결론</b>{e(c['summary'])}</p>
      <ul class="cpoints">
        {points}
      </ul>
      {(('<p class="factnote"><b>사건 메모</b>' + e(c['factNote']) + '</p>') if c.get('factNote') else '')}
      <div class="facts">
        {''.join(facts)}
      </div>
      <div class="links">
        {video_html(c)}
      </div>{vnote}
    </article>'''


def build():
    with open(DATA, encoding='utf-8') as f:
        data = json.load(f)
    cases = data.get('cases', [])
    updated = data.get('updated') or datetime.date.today().isoformat()
    cats = data.get('categories', [])
    counts = {'all': len(cases)}
    for cat in cats:
        counts[cat['id']] = sum(1 for c in cases if c.get('category') == cat['id'])

    chips = [f'<button type="button" class="chip on" data-cat="all" aria-pressed="true">전체 <span class="cnt">{counts["all"]}</span></button>']
    for cat in cats:
        chips.append(f'<button type="button" class="chip" data-cat="{e(cat["id"])}" aria-pressed="false">{e(cat["label"])} <span class="cnt">{counts.get(cat["id"], 0)}</span></button>')
    chips_html = '\n      '.join(chips)
    cards_html = '\n'.join(case_card(c) for c in cases)

    ld_items = []
    for i, c in enumerate(cases, 1):
        anchor = c.get('anchorId') or c['caseNumber']
        ld_items.append({
            '@type': 'ListItem', 'position': i,
            'url': SITE + '/cases/#' + anchor,
            'name': '대법원 ' + (c.get('dateLabel') or c.get('date') or '') + ' 선고 ' + c['caseNumber'] + ' 판결 — ' + c['title'],
        })
    ld = json.dumps({'@context': 'https://schema.org', '@type': 'ItemList',
                     'name': '집라인 판례 자료실 — 대법원 임대차 판례',
                     'url': SITE + '/cases/',
                     'itemListElement': ld_items}, ensure_ascii=False).replace('</', '<\\/')

    page = TEMPLATE
    page = page.replace('@@CHIPS@@', chips_html)
    page = page.replace('@@CARDS@@', cards_html)
    page = page.replace('@@COUNT@@', str(len(cases)))
    page = page.replace('@@UPDATED@@', e(updated))
    page = page.replace('@@UPDATED_DOT@@', e(updated.replace('-', '.')))
    page = page.replace('@@DISCLAIMER@@', e(data.get('disclaimer', '')))
    page = page.replace('@@JSONLD@@', ld)

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_HTML, 'w', encoding='utf-8') as f:
        f.write(page)

    sitemap = f'''<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{SITE}/</loc>
    <lastmod>{e(updated)}</lastmod>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
  <url>
    <loc>{SITE}/cases/</loc>
    <lastmod>{e(updated)}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>
  </url>
</urlset>
'''
    with open(os.path.join(ROOT, 'sitemap.xml'), 'w', encoding='utf-8') as f:
        f.write(sitemap)
    # robots.txt는 이미 있으면 손대지 않는다 (2026-12-29 AI 학습·수집 봇 차단 설정 보존).
    robots_p = os.path.join(ROOT, 'robots.txt')
    if not os.path.exists(robots_p):
        with open(robots_p, 'w', encoding='utf-8') as f:
            f.write('User-agent: *\nAllow: /\n\nSitemap: ' + SITE + '/sitemap.xml\n')

    print('cases/index.html:', len(cases), 'cases ·', os.path.getsize(OUT_HTML), 'bytes')
    print('sitemap.xml · robots.txt updated (lastmod ' + updated + ')')
    for c in cases:
        print('  -', c['caseNumber'], '|', c.get('category'), '| shorts', 'Y' if c.get('youtubeShortsUrl') else 'N', '| long', 'Y' if c.get('youtubeLongUrl') else 'N')


TEMPLATE = r'''<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>집라인 판례 자료실 — 대법원 임대차 판례 쉽게 보기 | JIPLINE</title>
<meta name="description" content="대법원 임대차 판례를 사건번호·핵심 쟁점·쉬운 해설로 정리한 집라인 판례 자료실. 주택임대차·상가임대차·대항력·보증금·권리금 판례와 관련 유튜브 쇼츠·롱폼을 함께 봅니다.">
<meta name="theme-color" content="#0f172a">
<link rel="canonical" href="https://jipline.kr/cases/">
<link rel="icon" href="../assets/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="../assets/favicon-32.png">
<link rel="icon" type="image/png" sizes="16x16" href="../assets/favicon-16.png">
<link rel="apple-touch-icon" sizes="180x180" href="../assets/apple-touch-icon.png">
<link rel="preconnect" href="https://fonts.googleapis.com" crossorigin>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="preconnect" href="https://i.ytimg.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@700&display=swap">
<style>@font-face{font-family:'Paperlogy'; src:url('https://fastly.jsdelivr.net/gh/projectnoonnu/2408-3@1.0/Paperlogy-7Bold.woff2') format('woff2'); font-weight:700; font-style:normal; font-display:swap;}</style>
<meta property="og:type" content="website">
<meta property="og:site_name" content="집라인 (JIPLINE)">
<meta property="og:locale" content="ko_KR">
<meta property="og:title" content="집라인 판례 자료실 — 대법원 임대차 판례 쉽게 보기">
<meta property="og:description" content="주택임대차·상가임대차·대항력·보증금·권리금 대법원 판례를 사건번호와 쉬운 해설로. 관련 유튜브 쇼츠·롱폼과 판례 원문 링크까지 한곳에서.">
<meta property="og:image" content="https://jipline.kr/assets/og-jipline.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:url" content="https://jipline.kr/cases/">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="집라인 판례 자료실 — 대법원 임대차 판례 쉽게 보기">
<meta name="twitter:description" content="대법원 임대차 판례를 사건번호·핵심 쟁점·쉬운 해설로 정리했습니다.">
<meta name="twitter:image" content="https://jipline.kr/assets/og-jipline.png">
<script type="application/ld+json">@@JSONLD@@</script>
<style>
:root{--navy:#16243D; --ink:#0F172A; --muted:#64748B; --line:#E2E8F0; --bg:#F5F2EA; --gold:#E2C578; --gold-deep:#8A5A00; --gold-bg:#FFFBEF; --gold-line:#F0DFAE;}
*{box-sizing:border-box;}
html{scroll-behavior:smooth; scroll-padding-top:78px;}
body{margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Noto Sans KR","Malgun Gothic",sans-serif; -webkit-font-smoothing:antialiased; line-height:1.5;}
a{color:inherit;}
header#top{position:sticky; top:0; z-index:50; background:var(--navy); color:#fff; box-shadow:0 2px 10px rgba(15,23,42,.28);}
.topbar{max-width:1020px; margin:0 auto; padding:9px 16px; display:flex; align-items:center; gap:10px;}
.brand{display:flex; align-items:center; gap:9px; text-decoration:none; color:#fff; min-width:0;}
.brand-logo{width:32px; height:32px; display:block; flex:none; filter:drop-shadow(0 1px 3px rgba(0,0,0,.35));}
.brand-txt{display:flex; align-items:center; gap:7px; min-width:0;}
.brand-stack{display:flex; flex-direction:column; align-items:stretch; flex:none;}
.t1{font-family:'Paperlogy',-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif; font-size:20px; font-weight:700; letter-spacing:0.4px; color:#F7F5F0; white-space:nowrap; line-height:1.05;}
.t1-en{display:flex; justify-content:space-between; width:100%; font-family:'Inter',sans-serif; font-size:8.5px; font-weight:700; color:#E2C578; margin-top:2px; line-height:1;}
.brand-div{width:1px; height:24px; background:rgba(217,185,92,.32); margin:0 1px; flex:none;}
.brand-sub{font-size:11.5px; font-weight:600; color:#AAB9CE; white-space:nowrap;}
.backbtn{margin-left:auto; display:inline-flex; align-items:center; gap:4px; flex:none; text-decoration:none; font-weight:800; font-size:12.5px; line-height:1.2; color:#F3E3B4; background:rgba(217,185,92,.14); border:1.5px solid rgba(217,185,92,.75); border-radius:999px; padding:6px 12px; white-space:nowrap;}
.backbtn:hover{background:rgba(217,185,92,.26);}
.backbtn:focus-visible{outline:2px solid #F3E3B4; outline-offset:1px;}
main{max-width:1020px; margin:0 auto; padding:18px 16px 36px;}
h1{margin:4px 0 6px; font-size:26px; letter-spacing:-.5px; color:var(--navy); font-weight:800;}
.lead{margin:0 0 10px; font-size:14.5px; color:#334155; max-width:780px; word-break:keep-all;}
.notice{margin:0 0 14px; padding:10px 12px; background:var(--gold-bg); border:1px solid var(--gold-line); border-radius:10px; font-size:12.5px; color:#5B4A16; line-height:1.55; word-break:keep-all;}
.notice b{color:var(--gold-deep);}
.tools{display:flex; flex-wrap:wrap; gap:8px 10px; align-items:center; margin:4px 0 4px;}
.chips{display:flex; flex-wrap:wrap; gap:6px;}
.chip{appearance:none; font-family:inherit; cursor:pointer; border:1.5px solid #CBD5E1; background:#fff; color:#334155; font-weight:800; font-size:13px; padding:6px 12px; border-radius:999px; line-height:1.2; white-space:nowrap;}
.chip .cnt{font-weight:800; opacity:.7; font-size:11.5px; margin-left:2px;}
.chip.on{background:var(--navy); border-color:var(--navy); color:#fff;}
.chip.on .cnt{color:#E2C578; opacity:1;}
.chip:hover{border-color:#94A3B8;}
.chip:focus-visible{outline:2px solid #2563EB; outline-offset:1px;}
.search{position:relative; display:flex; align-items:center; flex:1 1 240px; min-width:200px;}
.search input{width:100%; height:38px; border:1.5px solid #CBD5E1; border-radius:999px; padding:0 38px 0 36px; font-family:inherit; font-size:13.5px; color:var(--ink); background:#fff; outline:none;}
.search input:focus{border-color:#2563EB; box-shadow:0 0 0 3px rgba(37,99,235,.15);}
.search .sico{position:absolute; left:13px; font-size:13px; opacity:.65; pointer-events:none;}
.qclear{position:absolute; right:8px; width:26px; height:26px; border:none; border-radius:50%; background:#EEF2F7; color:#475569; font-weight:800; cursor:pointer; font-size:12px; line-height:1;}
.qclear:hover{background:#E2E8F0;}
.result{margin:8px 0 10px; font-size:12.5px; font-weight:700; color:#475569;}
.case-list{display:flex; flex-direction:column; gap:14px;}
.case{background:#fff; border:1.5px solid var(--line); border-radius:16px; padding:16px 18px 15px; box-shadow:0 1px 3px rgba(15,23,42,.05); scroll-margin-top:78px;}
.case[hidden]{display:none;}
.case.hit{border-color:#D9BA5F; background:#FFFDF4; box-shadow:0 0 0 4px rgba(226,197,120,.38), 0 10px 26px rgba(15,23,42,.12);}
.case-top{display:flex; flex-wrap:wrap; align-items:center; gap:6px;}
.cnum{display:inline-block; background:var(--navy); color:#E2C578; font-weight:800; font-size:13px; letter-spacing:.2px; padding:3px 9px; border-radius:8px; line-height:1.25;}
.cdate{font-size:12px; color:#64748B; font-weight:700;}
.ctag{display:inline-block; background:#EEF2F7; color:#334155; font-size:11.5px; font-weight:800; padding:2px 8px; border-radius:999px; border:1px solid #DDE5EF;}
.anchor{margin-left:auto; font-size:12px; font-weight:800; color:#94A3B8; text-decoration:none; padding:2px 6px; border-radius:6px;}
.anchor:hover{color:var(--navy); background:#F1F5F9;}
.ctitle{margin:8px 0 8px; font-size:19px; line-height:1.35; letter-spacing:-.3px; color:var(--navy); font-weight:800; word-break:keep-all;}
.csum{margin:0 0 8px; padding:9px 11px; background:var(--gold-bg); border:1px solid var(--gold-line); border-radius:10px; font-size:13.5px; color:#3F3208; line-height:1.55; word-break:keep-all;}
.csum b{display:inline-block; color:var(--gold-deep); font-size:11.5px; margin-right:7px; letter-spacing:.2px;}
.cpoints{margin:0 0 8px; padding-left:0; list-style:none;}
.cpoints li{position:relative; padding-left:14px; margin:4px 0; font-size:13.5px; line-height:1.62; color:#1E293B; word-break:keep-all;}
.cpoints li::before{content:''; position:absolute; left:2px; top:9px; width:5px; height:5px; border-radius:50%; background:#C69B3A;}
.factnote{margin:6px 0 8px; font-size:12.5px; color:#475569; line-height:1.55; word-break:keep-all;}
.factnote b{color:var(--navy); font-size:11.5px; margin-right:5px;}
.facts{display:flex; flex-wrap:wrap; gap:4px 8px; margin:0 0 10px; font-size:11.5px; color:#475569;}
.facts span{background:#F8FAFC; border:1px solid #E2E8F0; border-radius:7px; padding:2px 7px; line-height:1.45; word-break:keep-all;}
.facts b{color:#64748B; margin-right:4px; font-weight:800;}
.links{display:flex; flex-wrap:wrap; gap:8px; align-items:stretch; margin-top:2px;}
.video{display:flex; align-items:center; gap:8px; text-decoration:none; border:1.5px solid #FCA5A5; background:#FFF5F5; border-radius:11px; padding:5px 10px 5px 5px; min-width:0;}
.video:hover{background:#FFE9E9;}
.video:focus-visible{outline:2px solid #DC2626; outline-offset:1px;}
.vthumb{position:relative; flex:none; width:88px; aspect-ratio:16/9; border-radius:8px; overflow:hidden; background:#111827;}
.vthumb img{width:100%; height:100%; object-fit:cover; display:block;}
.vplay{position:absolute; inset:0; display:flex; align-items:center; justify-content:center; color:#fff; font-size:15px; text-shadow:0 1px 4px rgba(0,0,0,.7); background:rgba(0,0,0,.18);}
.vcap{display:flex; flex-direction:column; line-height:1.28; min-width:0;}
.vcap b{font-size:12.5px; font-weight:800; color:#991B1B; white-space:nowrap;}
.vcap span{font-size:11px; color:#7F1D1D; font-weight:700;}
.law{display:inline-flex; align-items:center; text-decoration:none; border:1.5px solid #CBD5E1; background:#F8FAFC; color:#1E293B; border-radius:11px; padding:0 12px; min-height:46px; font-size:12.5px; font-weight:800;}
.law:hover{background:#EEF2F7;}
.law:focus-visible{outline:2px solid #2563EB; outline-offset:1px;}
.novideo{display:inline-flex; align-items:center; border:1.5px dashed #CBD5E1; border-radius:11px; padding:0 12px; min-height:46px; font-size:12.5px; font-weight:700; color:#64748B; background:#F8FAFC;}
.vnote{margin:6px 0 0; font-size:11.5px; color:#92400E;}
.empty{margin:14px 0; padding:18px 14px; text-align:center; border:1.5px dashed #CBD5E1; border-radius:12px; color:#64748B; font-size:13.5px; background:#FAFBFC;}
.cta{margin:22px 0 8px; padding:16px 18px; background:var(--navy); color:#fff; border-radius:16px; display:flex; flex-wrap:wrap; align-items:center; gap:8px 16px;}
.cta h2{margin:0; font-size:17px; color:#F7F5F0; letter-spacing:-.2px;}
.cta p{margin:0; flex:1 1 280px; font-size:12.5px; color:#B9C7DC; line-height:1.55; word-break:keep-all;}
.cta p b{color:#E2C578;}
.ctabtn{display:inline-flex; align-items:center; text-decoration:none; background:#E2C578; color:#16243D; font-weight:800; font-size:13px; border-radius:999px; padding:9px 15px; white-space:nowrap;}
.ctabtn:hover{background:#F0D58E;}
.ctabtn:focus-visible{outline:2px solid #fff; outline-offset:2px;}
footer{max-width:1020px; margin:0 auto; padding:0 16px 28px; font-size:11.5px; color:#64748B; line-height:1.6;}
footer p{margin:2px 0;}
footer .fine{color:#94A3B8;}
@media (max-width:640px){
  .topbar{padding:7px 12px;}
  .brand-logo{width:26px; height:26px;}
  .t1{font-size:16px;}
  .t1-en{font-size:7.5px; margin-top:1.5px;}
  .brand-div{height:20px;}
  .brand-sub{font-size:10px;}
  .backbtn{font-size:11px; padding:5px 9px;}
  main{padding:14px 12px 28px;}
  h1{font-size:22px;}
  .lead{font-size:13.5px;}
  .case{padding:13px 13px 12px; border-radius:14px;}
  .ctitle{font-size:17px;}
  .chip{font-size:12px; padding:5px 10px;}
  .search{flex:1 1 100%;}
  .video{flex:1 1 100%;}
  .law{flex:1 1 100%; justify-content:center;}
  .cta p{flex-basis:100%;}
}
</style>
</head>
<body>
<header id="top">
  <div class="topbar">
    <a class="brand" href="../" aria-label="집라인 경매지도 홈으로">
      <img class="brand-logo" src="../assets/logo-header.png" alt="집라인 로고" width="32" height="32">
      <span class="brand-txt">
        <span class="brand-stack">
          <span class="t1">집라인</span>
          <span class="t1-en" aria-hidden="true"><span>J</span><span>I</span><span>P</span><span>L</span><span>I</span><span>N</span><span>E</span></span>
        </span>
        <span class="brand-div" aria-hidden="true"></span>
        <span class="brand-sub">판례 자료실</span>
      </span>
    </a>
    <a class="backbtn" href="../">← 경매지도로 돌아가기</a>
  </div>
</header>
<main>
  <section class="intro">
    <h1>⚖️ 판례 자료실</h1>
    <p class="lead">대법원 임대차 판례를 <b>사건번호 · 핵심 쟁점 · 쉬운 해설</b>로 정리했습니다. 카드의 <b>유튜브 쇼츠·롱폼</b> 버튼으로 같은 판례를 영상으로 이어 보고, <b>판례 원문</b>과 참조조문도 바로 확인할 수 있어요.</p>
    <p class="notice"><b>꼭 읽어 주세요</b> @@DISCLAIMER@@ 이 자료실은 판결의 일반 법리와 공개된 사실관계를 요약했으며, 특정 물건의 권리분석 결론이나 매수 가능성을 단정하지 않습니다. 실제 입찰 전에는 법원 원문 매각공고·매각물건명세서·등기부등본을 직접 확인하세요.</p>
  </section>
  <div class="tools">
    <div class="chips" role="group" aria-label="카테고리 필터">
      @@CHIPS@@
    </div>
    <label class="search">
      <span class="sico" aria-hidden="true">🔍</span>
      <input id="q" type="search" inputmode="search" autocomplete="off" placeholder="사건번호 · 키워드 검색 (예: 임차권등기, 권리금)" aria-label="판례 검색">
      <button type="button" id="qClear" class="qclear" aria-label="검색어 지우기" hidden>✕</button>
    </label>
  </div>
  <p class="result" id="resultCount" aria-live="polite">전체 @@COUNT@@건</p>
  <div id="caseList" class="case-list">
@@CARDS@@
  </div>
  <p class="empty" id="emptyMsg" hidden>검색 결과가 없어요. 다른 키워드로 찾아보세요.</p>
  <section class="cta">
    <h2>내 물건은 어떻게 될까요?</h2>
    <p>집라인 경매지도에서 물건을 선택하면, 물건 특성에 맞는 <b>관련 판례 1줄</b>과 <b>💬 권리·입찰 / 대출 문의</b> 버튼이 함께 열려요.</p>
    <a class="ctabtn" href="../">🗺️ 집라인 경매지도로 가기</a>
  </section>
</main>
<footer>
  <p>출처: 대법원 판결 원문 · 국가법령정보센터 종합법률정보 · 유튜브 채널 더조은부동산공인중개사사무소 · 정리 기준일 @@UPDATED_DOT@@</p>
  <p class="fine">집라인 (JIPLINE) · 판례 자료실은 일반 정보 제공용이며 법적 효력이 없습니다. ※ 이 페이지는 판례 원문과 현행 법령을 확인해 정리한 것이고, 개별 사건은 사실관계·권리관계에 따라 달라질 수 있으므로 원문 및 전문가 확인이 필요합니다.</p>
</footer>
<script>
(function(){
  'use strict';
  var listEl = document.getElementById('caseList');
  var qEl = document.getElementById('q');
  var qClear = document.getElementById('qClear');
  var resEl = document.getElementById('resultCount');
  var emptyEl = document.getElementById('emptyMsg');
  var chips = [].slice.call(document.querySelectorAll('.chip'));
  var cards = [].slice.call(listEl.querySelectorAll('.case'));
  var state = {cat: 'all', q: ''};

  function norm(s){ return String(s == null ? '' : s).toLowerCase().replace(/\s+/g, ' ').trim(); }
  function apply(){
    var q = norm(state.q);
    var shown = 0;
    cards.forEach(function(c){
      var okCat = (state.cat === 'all') || (c.getAttribute('data-cat') === state.cat);
      var blob = c.getAttribute('data-search') || c.textContent || '';
      var okQ = !q || norm(blob).indexOf(q) >= 0;
      var ok = okCat && okQ;
      c.hidden = !ok;
      if(ok) shown++;
    });
    resEl.textContent = (state.cat === 'all' && !q) ? ('전체 ' + shown + '건') : ('검색 결과 ' + shown + '건');
    emptyEl.hidden = shown > 0;
  }
  function setCat(cat){
    state.cat = cat;
    chips.forEach(function(ch){
      var on = ch.getAttribute('data-cat') === cat;
      ch.classList.toggle('on', on);
      ch.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  function updateCounts(){
    var counts = {all: cards.length};
    cards.forEach(function(c){ var k = c.getAttribute('data-cat') || ''; counts[k] = (counts[k] || 0) + 1; });
    chips.forEach(function(ch){
      var k = ch.getAttribute('data-cat');
      var cnt = ch.querySelector('.cnt');
      if(cnt) cnt.textContent = String(counts[k == null ? 'all' : k] || 0);
    });
  }
  chips.forEach(function(ch){
    ch.addEventListener('click', function(){ setCat(ch.getAttribute('data-cat') || 'all'); apply(); });
  });
  qEl.addEventListener('input', function(){
    state.q = qEl.value;
    qClear.hidden = !qEl.value;
    apply();
  });
  qClear.addEventListener('click', function(){
    qEl.value = ''; state.q = ''; qClear.hidden = true; qEl.focus(); apply();
  });

  // ---- 사건번호 앵커(#2025다211354) → 해당 카드 강조·스크롤 ----
  function findCard(h){
    if(!h) return null;
    var tries = [h, h.replace(/[,\s]+/g, ''), h.split(',')[0].trim()];
    for(var i = 0; i < tries.length; i++){
      var t = tries[i];
      if(!t) continue;
      var el = document.getElementById(t);
      if(!el){
        for(var j = 0; j < cards.length; j++){
          if(cards[j].id === t) { el = cards[j]; break; }
        }
      }
      if(el && el.classList && el.classList.contains('case')) return el;
    }
    return null;
  }
  function focusHash(scroll){
    var raw = (location.hash || '').replace(/^#/, '');
    if(!raw) return;
    var h;
    try { h = decodeURIComponent(raw); } catch(err){ h = raw; }
    var el = findCard(h);
    cards.forEach(function(c){ c.classList.remove('hit'); });
    if(!el) return;
    if(el.hidden){
      setCat('all');
      state.q = ''; qEl.value = ''; qClear.hidden = true;
      apply();
    }
    el.classList.add('hit');
    if(scroll !== false){
      setTimeout(function(){
        try { el.scrollIntoView({behavior: 'smooth', block: 'start'}); } catch(err){ el.scrollIntoView(); }
      }, 60);
    }
  }
  window.addEventListener('hashchange', function(){ focusHash(true); });

  // ---- data/cases.json 이 정적 HTML보다 새로우면 그 내용으로 다시 그림 ----
  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(ch){ return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[ch]; }); }
  function searchBlob(c){
    var parts = [c.caseNumber, c.categoryLabel, c.title, c.summary, c.courtCase, c.lawRefs, c.factNote].concat(c.easyPoints || []).concat(c.tags || []).concat(c.keywords || []);
    return parts.filter(Boolean).join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
  }
  function videoHtml(c){
    var items = [];
    if(c.youtubeShortsUrl) items.push([c.youtubeShortsUrl, c.youtubeShortsId || '', c.youtubeShortsLabel || '유튜브 쇼츠', c.youtubeShortsLen || '']);
    if(c.youtubeLongUrl) items.push([c.youtubeLongUrl, c.youtubeLongId || '', c.youtubeLongLabel || '유튜브 롱폼', c.youtubeLongLen || '']);
    var out = items.map(function(it){
      var thumb = it[1] ? ('<span class="vthumb"><img src="https://i.ytimg.com/vi/' + esc(it[1]) + '/maxresdefault.jpg" alt="' + esc(c.caseNumber) + ' ' + esc(it[2]) + ' 썸네일" loading="lazy" width="160" height="90"><span class="vplay" aria-hidden="true">▶</span></span>') : '';
      return '<a class="video" href="' + esc(it[0]) + '" target="_blank" rel="noopener">' + thumb + '<span class="vcap"><b>' + esc(it[2]) + '</b><span>' + (it[3] ? ('길이 ' + esc(it[3]) + ' · ') : '') + '유튜브에서 보기 ↗</span></span></a>';
    });
    if(c.lawUrl) out.push('<a class="law" href="' + esc(c.lawUrl) + '" target="_blank" rel="noopener">국가법령정보센터 판례 원문 ↗</a>');
    if(!items.length) out.push('<span class="novideo">🎬 영상 준비 중</span>');
    return out.join('\n        ');
  }
  function caseHtml(c){
    var anchor = c.anchorId || c.caseNumber;
    var points = (c.easyPoints || []).map(function(p){ return '<li>' + esc(p) + '</li>'; }).join('\n        ');
    var facts = '<span><b>사건번호</b> ' + esc(c.caseNumber) + '</span><span><b>선고일</b> ' + esc(c.dateLabel || c.date || '') + '</span>' + (c.lawRefs ? ('<span><b>참조조문</b> ' + esc(c.lawRefs) + '</span>') : '');
    var vnote = c.videoNote ? ('\n      <p class="vnote">※ ' + esc(c.videoNote) + '</p>') : '';
    return '<article class="case" id="' + esc(anchor) + '" data-id="' + esc(c.id) + '" data-cat="' + esc(c.category || '') + '" data-search="' + esc(searchBlob(c)) + '">'
      + '<div class="case-top"><span class="cnum">' + esc(c.caseNumber) + '</span><span class="cdate">' + esc(c.dateLabel || c.date || '') + ' 선고</span><span class="ctag">' + esc(c.categoryLabel || '') + '</span><a class="anchor" href="#' + esc(anchor) + '" aria-label="' + esc(c.caseNumber) + ' 판례 링크">#' + esc(anchor) + '</a></div>'
      + '<h2 class="ctitle">' + esc(c.title) + '</h2>'
      + '<p class="csum"><b>한 줄 결론</b>' + esc(c.summary) + '</p>'
      + '<ul class="cpoints">\n        ' + points + '\n      </ul>'
      + (c.factNote ? ('<p class="factnote"><b>사건 메모</b>' + esc(c.factNote) + '</p>') : '')
      + '<div class="facts">' + facts + '</div>'
      + '<div class="links">\n        ' + videoHtml(c) + '\n      </div>' + vnote
      + '</article>';
  }
  function loadCases(){
    if(!window.fetch) return;
    fetch('../data/cases.json', {cache: 'no-cache'}).then(function(r){ if(!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }).then(function(d){
      if(!d || !Array.isArray(d.cases) || !d.cases.length) return;
      var cur = cards.map(function(c){ return c.getAttribute('data-id'); }).join(',');
      var nw = d.cases.map(function(c){ return c.id; }).join(',');
      if(cur !== nw){
        listEl.innerHTML = d.cases.map(caseHtml).join('\n');
        cards = [].slice.call(listEl.querySelectorAll('.case'));
        updateCounts();
        apply();
      }
      focusHash(true);
    }).catch(function(){});
  }
  apply();
  focusHash(true);
  window.addEventListener('load', function(){ focusHash(true); });
  loadCases();
})();
</script>
<script>
/* 유입 추적 (?src=채널&v=영상·판례) — 지도(index.html)와 같은 sessionStorage 키로 보존.
   /cases/?src=...&v=...#사건 으로 들어와도 지도로 이동할 때 값이 유지된다. */
(function(){
  'use strict';
  var KEY = 'jipline_inflow';
  function getParam(params, name){
    var val = params.get(name);
    if(val === null){
      var keys = Array.from(params.keys());
      for(var i = 0; i < keys.length; i++){
        if(keys[i].toLowerCase() === name){ val = params.get(keys[i]); break; }
      }
    }
    return val === null ? '' : String(val);
  }
  function clean(s, maxLen){
    return String(s == null ? '' : s).replace(/[\u0000-\u001f\u007f<>"'`\\]/g, '').trim().slice(0, maxLen);
  }
  try {
    var params = new URLSearchParams(location.search || '');
    var urlSrc = clean(getParam(params, 'src'), 40);
    var urlV = clean(getParam(params, 'v'), 80);
    if(!urlSrc && !urlV) return;
    var saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch(e){ saved = null; }
    var s = (saved && typeof saved === 'object') ? { src: clean(saved.src, 40), v: clean(saved.v, 80) } : { src: '', v: '' };
    if(urlSrc) s.src = urlSrc;
    if(urlV) s.v = urlV;
    try { sessionStorage.setItem(KEY, JSON.stringify({ src: s.src, v: s.v })); } catch(e){}
  } catch(e){}
})();
</script>
</body>
</html>
'''


if __name__ == '__main__':
    build()
