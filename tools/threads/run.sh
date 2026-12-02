#!/usr/bin/env bash
# 스레드 게시 1개 + 기록 저장 (MODE, TARGET 등은 환경변수로)
set -e
python3 tools/threads/post.py
[ "$DRY_RUN" = "1" ] && exit 0
git config user.name "joopjwi-bot"
git config user.email "actions@users.noreply.github.com"
git add site/data/threads
git diff --cached --quiet || git commit -m "줍쥐 스레드 게시 $(TZ=Asia/Seoul date '+%F %H:%M') $MODE"
for i in 1 2 3; do git pull -q --rebase origin main && git push -q && break; sleep 5; done
