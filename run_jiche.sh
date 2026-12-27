#!/bin/bash
# 맥미니 전용. 09:45·13:45 에 전국 지자체 고시공고를 읽어 올린다(서버가 10:00·14:00 에 받아 화면을 만든다).
# 예약: ~/Library/LaunchAgents/com.hayday.jiche-notice.plist · 기록: ~/Library/Logs/jiche-notice.log
cd "$(dirname "$0")" || exit 1
echo "=== $(date '+%F %T') 시작"
fail() { echo "!! $1"; "$HOME/bin/hq-notify" info 과업서칭 "전국 지자체 고시공고 수집 실패" "$1 — 기록 ~/Library/Logs/jiche-notice.log"; exit 1; }
git pull -q --rebase --autostash || fail "저장소를 못 받음"
ok=0
for i in 1 2 3; do
  /usr/bin/python3 -W ignore jiche_notice.py && { ok=1; break; }
  [ $i -lt 3 ] && sleep 120
done
[ $ok -eq 1 ] || fail "지자체 누리집을 3번 다 못 읽음"
git add jiche_notice.json
git diff --cached --quiet && { echo "변경 없음"; exit 0; }
git -c user.name=narajangteo-bot -c user.email=bot@sigmaad.local commit -q -m "전국 지자체 고시공고 $(date '+%F %H:%M') [skip ci]"
for i in 1 2 3; do
  git push -q && { echo "올림 $(git rev-parse --short HEAD)"; exit 0; }
  sleep 5; git pull -q --rebase
done
fail "저장소에 못 올림"
