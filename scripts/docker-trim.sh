#!/usr/bin/env bash
# docker-trim.sh
# sudo DRY=1 PROTECT='mineru|celex-facts|immich|open-webui:v' ./scripts/docker-trim.sh
set -euo pipefail

LIMIT=$((30*1024**3))   # 30 GB, sum of image sizes (shared layers counted twice)
DRY=${DRY:-0}           # DRY=1 -> only print what would be removed
PROTECT=${PROTECT:-}    # optional regex of repo:tag names to never remove, e.g. 'immich|mariadb'

total() { docker image ls -q --no-trunc | sort -u | xargs -r docker image inspect -f '{{.Size}}' | awk '{s+=$1} END{print s+0}'; }

[ "$DRY" = 1 ] || docker image prune -f >/dev/null     # dangling images

# images referenced by any container (running or stopped) are protected
USED=$(docker ps -a --format '{{.Image}}' | xargs -r -n1 docker image inspect -f '{{.Id}}' 2>/dev/null | sort -u || true)

cur=$(total)
docker image ls -q --no-trunc | sort -u | xargs -r docker image inspect -f '{{.Created}} {{.Id}}' | sort | awk '{print $2}' |
while read -r id; do
  [ "$cur" -le "$LIMIT" ] && break
  grep -qx "$id" <<<"$USED" && continue
  size=$(docker image inspect -f '{{.Size}}' "$id")
  name=$(docker image inspect -f '{{join .RepoTags ","}}' "$id")
  if [ -n "$PROTECT" ] && grep -qE "$PROTECT" <<<"$name"; then continue; fi
  if [ "$DRY" = 1 ]; then
    echo "would remove ${name:-<none>} $id $((size/1024/1024))MB"
  else
    docker image rm -f "$id" >/dev/null 2>&1 || continue
  fi
  cur=$((cur - size))
done

# build cache last, since it becomes reclaimable once the images are gone
[ "$DRY" = 1 ] || docker builder prune -f --keep-storage 30GB >/dev/null

docker system df
