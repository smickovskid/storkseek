#!/usr/bin/env bash
# Upload site/dist to S3 and refresh CloudFront. Run from site/ after `npm run build`.
# Hashed assets are immutable for a year; every other file is fresh in browsers (max-age=0)
# and cached a day at the edge, which the invalidation below clears on each deploy.
set -euo pipefail
: "${S3_BUCKET:?Set S3_BUCKET}" "${CLOUDFRONT_DISTRIBUTION_ID:?Set CLOUDFRONT_DISTRIBUTION_ID}"

# Assets first, so new HTML never points at a file that is not there yet.
# old hashed assets are never deleted; prune if the bucket ever grows enough to matter.
aws s3 sync dist/_astro "s3://$S3_BUCKET/_astro" --cache-control 'public, max-age=31536000, immutable'
# --no-progress: progress lines end in \r, which glues them to the upload: lines parsed below.
synced=$(aws s3 sync dist "s3://$S3_BUCKET" --delete --exclude '_astro/*' --cache-control 'public, max-age=0, s-maxage=86400' --no-progress)
aws cloudfront create-invalidation --distribution-id "$CLOUDFRONT_DISTRIBUTION_ID" --paths '/*' --query Invalidation.Id --output text

# IndexNow (Bing and the engines it shares with; Google does not take it): the pages this sync
# uploaded. The key file is public/<key>.txt. indexnow.org/documentation
# a fresh build gives every file a new mtime, so each deploy pings every page; send only
# changed pages (compare dist with the previous build) if Bing ever throttles it.
KEY=1ac7321aa5d3fe3ca58f602f3d60966e
urls=$(printf '%s\n' "$synced" | sed -n 's#^upload: dist/\(.*\)index\.html to .*#"https://storkseek.com/\1"#p' | paste -sd, -)
if [[ -n "$urls" ]]; then
  curl -sS -o /dev/null -w 'IndexNow: HTTP %{http_code}\n' -H 'Content-Type: application/json; charset=utf-8' \
    --data "{\"host\":\"storkseek.com\",\"key\":\"$KEY\",\"keyLocation\":\"https://storkseek.com/$KEY.txt\",\"urlList\":[$urls]}" \
    https://www.bing.com/indexnow
fi
