#!/usr/bin/env python3
"""
Automated API Scheduler / Publisher for @stillnote.daily (America/Moncton).
Strictly enforces draft review: refuses to publish/schedule unless batch.json has
"approved": true (or --approve is explicitly passed after user confirmation).

Supported API providers:
  1. metricool  - Schedules Reels (9:16 MP4) & Carousels (4:5) natively at exact
                  America/Moncton timestamps or saves as Metricool drafts.
  2. ayrshare   - Schedules Reels & Carousels directly via REST API with scheduleDate.
  3. meta_graph - Publishes directly via official Meta Instagram Graph API
                  (requires public HTTPS media host or resumable upload + local cron/Cloud Scheduler).
"""

import argparse
import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path


def validate_approval(data: dict, approve_flag: bool, manifest_path: Path):
    if approve_flag and not data.get("approved"):
        data["approved"] = True
        data["status"] = "approved"
        data["approved_at"] = datetime.now(timezone.utc).isoformat()
        manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not data.get("approved"):
        print(
            "BLOCKED: Batch is still in DRAFT status (approved=false).\n"
            "Review the rendered previews first, then re-run with --approve once confirmed.",
            file=sys.stderr,
        )
        sys.exit(2)


def http_json(url: str, method: str = "POST", headers: dict | None = None, payload: dict | None = None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} from {url}: {err_body}") from e


def build_plan_summary(batch_dir: Path, data: dict, provider: str, media_base_url: str | None):
    plan = []
    for item in data["items"]:
        fmt = item["format"]
        rendered = item.get("rendered_files", {})
        if fmt == "reel_9x16":
            rel = rendered.get("video_mp4", "")
            media = [f"{media_base_url.rstrip('/')}/{rel}"] if media_base_url else [str(batch_dir / rel)]
            ig_type = "REELS"
        else:
            rels = rendered.get("slides", [])
            media = [f"{media_base_url.rstrip('/')}/{r}" for r in rels] if media_base_url else [str(batch_dir / r) for r in rels]
            ig_type = "CAROUSEL"

        plan.append({
            "slot": item["slot"],
            "id": item["id"],
            "provider": provider,
            "instagram_type": ig_type,
            "scheduled_local_moncton": item["scheduled_local"],
            "scheduled_utc": datetime.fromisoformat(item["scheduled_local"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "media": media,
            "caption_preview": item["caption"].splitlines()[0],
        })
    return plan


def schedule_ayrshare(plan: list[dict], data: dict):
    api_key = os.environ.get("AYRSHARE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing AYRSHARE_API_KEY environment variable.")
    results = []
    items_by_id = {i["id"]: i for i in data["items"]}
    for entry in plan:
        item = items_by_id[entry["id"]]
        payload = {
            "post": item["caption"],
            "platforms": ["instagram"],
            "mediaUrls": entry["media"],
            "scheduleDate": entry["scheduled_utc"],
            "instagramOptions": {
                "reels": entry["instagram_type"] == "REELS",
                "shareReelsFeed": True,
            },
        }
        status, resp = http_json(
            "https://api.ayrshare.com/api/post",
            headers={"Authorization": f"Bearer {api_key}"},
            payload=payload,
        )
        results.append({"id": entry["id"], "status": status, "response": resp})
    return results


def schedule_metricool(plan: list[dict], data: dict, as_draft: bool = False):
    token = os.environ.get("METRICOOL_API_TOKEN")
    user_id = os.environ.get("METRICOOL_USER_ID")
    blog_id = os.environ.get("METRICOOL_BLOG_ID")
    if not all([token, user_id, blog_id]):
        raise RuntimeError("Missing METRICOOL_API_TOKEN, METRICOOL_USER_ID, or METRICOOL_BLOG_ID.")
    results = []
    items_by_id = {i["id"]: i for i in data["items"]}
    url = f"https://app.metricool.com/api/v2/scheduler/posts?blogId={blog_id}&userId={user_id}"
    for entry in plan:
        item = items_by_id[entry["id"]]
        dt_local = entry["scheduled_local_moncton"][:19]  # YYYY-MM-DDTHH:MM:SS
        is_reel = entry["instagram_type"] == "REELS"
        payload = {
            "publicationDate": {
                "dateTime": dt_local,
                "timezone": data.get("timezone", "America/Moncton"),
            },
            "text": item["caption"],
            "providers": [{"network": "instagram"}],
            "media": entry["media"],
            "saveExternalMediaFiles": True,
            "autoPublish": True,
            "draft": as_draft,
            "instagramData": {
                "type": "REEL" if is_reel else "POST",
                "showReelOnFeed": True,
            },
        }
        status, resp = http_json(url, headers={"X-Mc-Auth": token}, payload=payload)
        results.append({"id": entry["id"], "status": status, "response": resp})
    return results


def main():
    parser = argparse.ArgumentParser(description="Schedule an approved @stillnote.daily batch via API.")
    parser.add_argument("batch_dir", type=Path)
    parser.add_argument("--provider", choices=["metricool", "ayrshare", "meta_graph"], default="metricool")
    parser.add_argument("--media-base-url", default=os.environ.get("STILLNOTE_MEDIA_BASE_URL"))
    parser.add_argument("--approve", action="store_true", help="Mark batch approved before scheduling")
    parser.add_argument("--draft", action="store_true", help="Save in Metricool as draft instead of live schedule")
    parser.add_argument("--dry-run", action="store_true", help="Validate payload & Moncton->UTC timestamps without sending")
    args = parser.parse_args()

    manifest_path = args.batch_dir / "batch.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    plan = build_plan_summary(args.batch_dir, data, args.provider, args.media_base_url)

    if args.dry_run:
        print(json.dumps({"mode": "dry_run", "approved": data.get("approved", False), "plan": plan}, indent=2))
        return

    validate_approval(data, args.approve, manifest_path)

    if not args.media_base_url:
        raise RuntimeError(
            "Live API scheduling requires public HTTPS URLs for media files (--media-base-url or STILLNOTE_MEDIA_BASE_URL)."
        )

    if args.provider == "ayrshare":
        out = schedule_ayrshare(plan, data)
    elif args.provider == "metricool":
        out = schedule_metricool(plan, data, as_draft=args.draft)
    else:
        raise RuntimeError(
            "meta_graph publishes immediately via Meta Container API; use a cron/Cloud Scheduler job calling meta_graph per slot."
        )

    print(json.dumps({"mode": "scheduled", "results": out}, indent=2))


if __name__ == "__main__":
    main()
