#!/bin/sh
set -e
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data/yangcheon.json data/gangseo.json data/bucheon.json data/gwangmyeong.json data/siheung.json data/anyang_manan.json data/anyang_dongan.json data/gunpo.json data/uiwang.json data/ansan_sangnok.json data/ansan_danwon.json data/gwacheon.json data/seongnam_sujeong.json data/seongnam_jungwon.json data/seongnam_bundang.json data/suwon_jangan.json data/suwon_gwonseon.json data/suwon_paldal.json data/suwon_yeongtong.json data/goyang_deogyang.json data/goyang_ilsandong.json data/goyang_ilsanseo.json data/paju.json data/yongin_suji.json data/yongin_giheung.json data/yongin_cheoin.json data/hanam.json data/namyangju.json data/guri.json data/uijeongbu.json data/gimpo.json data/gwangju.json data/yangju.json data/bupyeong.json data/gyeyang.json data/namdong.json data/seohae.json data/geomdan.json data/michuhol.json data/yeonsu.json data/jemulpo.json data/yeongjong.json data/ganghwa.json data/ongjin.json data/eunpyeong.json data/seodaemun.json data/mapo.json data/yeongdeungpo.json data/guro.json data/geumcheon.json data/dongjak.json data/gwanak.json data/seocho.json data/gangnam.json data/songpa.json data/gangdong.json data/dobong.json data/gangbuk.json data/seongbuk.json data/nowon.json data/jungnang.json data/gwangjin.json data/dongdaemun.json data/seongdong.json data/yongsan.json data/jongno.json data/junggu.json data/manifest.json scripts/geocode_cache.json
if git diff --cached --quiet; then
  echo "no changes"
  exit 0
fi
TODAY=$(TZ=Asia/Seoul date +%F)
git commit -m "chore(jipline): daily auto update $TODAY"
git pull --rebase origin main
git push origin HEAD:main
