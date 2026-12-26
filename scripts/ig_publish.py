#!/usr/bin/env python3
"""
Free Official Meta Instagram API Publisher for @stillnote.daily (Instagram Login).
- Host: https://graph.instagram.com/v26.0
- Direct binary upload for Reels (.mp4) via https://rupload.facebook.com/ig-api-upload/v26.0
  (no external video hosting required for the 4 daily Reels).
- Carousel (4:5 JPEG slides) via public HTTPS URLs (--media-base-url or STILLNOTE_MEDIA_BASE_URL).
- Strictly refuses to publish unapproved drafts (approved must be true in batch.json).
- Idempotent: records published_media_id in batch.json so slots never double-post.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API_VERSION = os.environ.get("IG_API_VERSION", "v26.0")
GRAPH_BASE = f"https://graph.facebook.com/{API_VERSION}"
RUPLOAD_BASE = f"https://rupload.facebook.com/ig-api-upload/{API_VERSION}"
MONCTON_TZ = ZoneInfo("America/Moncton")
DEFAULT_STILLNOTE_IG_ID = "17841465443818616"


def get_token() -> str:
    for var in ("STILLNOTE_API_TOKEN", "META_GRAPH_ACCESS_TOKEN", "IG_ACCESS_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    raise RuntimeError("Missing STILLNOTE_API_TOKEN environment variable.")


def api_request(url: str, method: str = "GET", headers: dict | None = None, json_body: dict | None = None, raw_body: bytes | None = None):
    req_headers = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif raw_body is not None:
        data = raw_body
    req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Meta API HTTP {e.code} on {method} {url}: {err_text}") from e


def get_ig_user_id(_token: str) -> str:
    return os.environ.get("IG_USER_ID", "").strip() or DEFAULT_STILLNOTE_IG_ID


def get_account_info(token: str) -> dict:
    ig_id = get_ig_user_id(token)
    url = f"{GRAPH_BASE}/{ig_id}?fields=id,username,name,biography,followers_count,media_count"
    info = api_request(url, headers={"Authorization": f"Bearer {token}"})
    if info.get("username") != "stillnote.daily":
        raise RuntimeError(f"Safety lock: expected @stillnote.daily, got @{info.get('username')}")
    return info


def wait_for_container(container_id: str, token: str, timeout_sec: int = 180) -> dict:
    deadline = time.time() + timeout_sec
    last_resp = {}
    while time.time() < deadline:
        url = f"{GRAPH_BASE}/{container_id}?fields=status_code,status"
        last_resp = api_request(url, headers={"Authorization": f"Bearer {token}"})
        code = last_resp.get("status_code")
        if code in ("FINISHED", "PUBLISHED"):
            return last_resp
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {container_id} failed: {last_resp}")
        time.sleep(4)
    raise TimeoutError(f"Timed out waiting for container {container_id}: {last_resp}")


def _norm_caption(text: str) -> str:
    return " ".join((text or "").lower().split())[:75]


def find_already_live_post(ig_id: str, token: str, caption: str, limit: int = 15) -> dict | None:
    """Check recent live Instagram posts so we NEVER duplicate a post even if Meta returned a bogus 403/500."""
    target = _norm_caption(caption)
    if not target:
        return None
    try:
        resp = api_request(
            f"{GRAPH_BASE}/{ig_id}/media?fields=id,caption,permalink,timestamp&limit={limit}",
            headers={"Authorization": f"Bearer {token}"},
        )
        for m in resp.get("data", []):
            if _norm_caption(m.get("caption", "")) == target:
                return {
                    "media_id": m["id"],
                    "permalink": m.get("permalink"),
                    "timestamp": m.get("timestamp"),
                }
    except Exception:
        pass
    return None


def safe_media_publish(ig_id: str, token: str, creation_id: str, caption: str) -> tuple[str, str | None, bool]:
    """
    Publish a Meta container with automatic recovery when Meta publishes the media
    but still responds with a false HTTP 403 (e.g. error_subcode 2207051) or 5xx.
    Returns (media_id, permalink, recovered_after_error).
    """
    try:
        pub_resp = api_request(
            f"{GRAPH_BASE}/{ig_id}/media_publish",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            json_body={"creation_id": creation_id},
        )
        media_id = pub_resp["id"]
        permalink = None
        try:
            meta = api_request(
                f"{GRAPH_BASE}/{media_id}?fields=id,permalink",
                headers={"Authorization": f"Bearer {token}"},
            )
            permalink = meta.get("permalink")
        except Exception:
            pass
        return media_id, permalink, False
    except Exception as orig_err:
        # Wait briefly and verify whether Meta actually published it despite returning an error
        time.sleep(5)
        live = find_already_live_post(ig_id, token, caption, limit=8)
        if live:
            print(
                f"Recovered live media {live['media_id']} after Meta error on media_publish: {orig_err}",
                file=sys.stderr,
                flush=True,
            )
            return live["media_id"], live.get("permalink"), True
        raise


def publish_reel_binary(ig_id: str, token: str, mp4_path: Path, caption: str, is_ai_generated: bool = True) -> dict:
    if not mp4_path.exists():
        raise FileNotFoundError(f"Missing Reel video: {mp4_path}")

    # Step 1: Create resumable Reel container
    body = {
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": caption,
        "share_to_feed": True,
        "thumb_offset": 2000,
    }
    if is_ai_generated:
        body["is_ai_generated"] = True

    create_resp = api_request(
        f"{GRAPH_BASE}/{ig_id}/media",
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
        json_body=body,
    )
    container_id = create_resp["id"]

    # Step 2: Upload MP4 bytes directly to rupload.facebook.com (zero external hosting needed)
    video_bytes = mp4_path.read_bytes()
    upload_resp = api_request(
        f"{RUPLOAD_BASE}/{container_id}",
        method="POST",
        headers={
            "Authorization": f"OAuth {token}",
            "offset": "0",
            "file_size": str(len(video_bytes)),
            "Content-Type": "application/octet-stream",
        },
        raw_body=video_bytes,
    )
    if not upload_resp.get("success", False):
        raise RuntimeError(f"Resumable upload failed for {mp4_path.name}: {upload_resp}")

    # Step 3: Poll until Meta finishes processing
    wait_for_container(container_id, token)

    # Step 4: Publish container with post-error live-feed recovery
    media_id, permalink, recovered = safe_media_publish(ig_id, token, container_id, caption)
    return {
        "container_id": container_id,
        "media_id": media_id,
        "permalink": permalink,
        "is_ai_generated": is_ai_generated,
        "recovered_after_meta_error": recovered,
    }


def publish_carousel(ig_id: str, token: str, slide_urls: list[str], caption: str, is_ai_generated: bool = True) -> dict:
    if len(slide_urls) < 2:
        raise ValueError("Instagram carousels require at least 2 JPEG image URLs.")

    child_ids = []
    for idx, img_url in enumerate(slide_urls):
        if idx > 0:
            time.sleep(2)
        # Note: Meta requires is_ai_generated on the parent CAROUSEL container only, never on child items.
        c_resp = api_request(
            f"{GRAPH_BASE}/{ig_id}/media",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            json_body={
                "image_url": img_url,
                "is_carousel_item": True,
            },
        )
        cid = c_resp["id"]
        wait_for_container(cid, token, timeout_sec=90)
        child_ids.append(cid)

    time.sleep(2)
    parent_body = {
        "media_type": "CAROUSEL",
        "children": ",".join(child_ids),
        "caption": caption,
    }
    if is_ai_generated:
        parent_body["is_ai_generated"] = True

    parent_resp = api_request(
        f"{GRAPH_BASE}/{ig_id}/media",
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
        json_body=parent_body,
    )
    parent_id = parent_resp["id"]
    wait_for_container(parent_id, token, timeout_sec=120)

    media_id, permalink, recovered = safe_media_publish(ig_id, token, parent_id, caption)
    return {
        "container_id": parent_id,
        "child_ids": child_ids,
        "media_id": media_id,
        "permalink": permalink,
        "is_ai_generated": is_ai_generated,
        "recovered_after_meta_error": recovered,
    }


DEFAULT_STILLNOTE_FB_PAGE_ID = "1555392597651970"


def get_fb_page_token_if_permitted(user_token: str) -> tuple[str | None, str]:
    """Return (page_access_token, status_reason) for Stillnote.daily FB Page if pages_manage_posts is granted."""
    try:
        perms_resp = api_request(
            f"{GRAPH_BASE}/me/permissions",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        granted = {p["permission"] for p in perms_resp.get("data", []) if p.get("status") == "granted"}
        if "pages_manage_posts" not in granted:
            return None, "missing_pages_manage_posts"

        accts = api_request(
            f"{GRAPH_BASE}/me/accounts?fields=id,name,access_token",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        for p in accts.get("data", []):
            if str(p.get("id")) == DEFAULT_STILLNOTE_FB_PAGE_ID and p.get("access_token"):
                return p["access_token"], "ready"
        return None, "fb_page_not_found"
    except Exception as e:
        return None, f"error:{e}"


def publish_fb_page_reel(page_token: str, mp4_path: Path, caption: str) -> dict:
    """Publish a Reel directly to the Stillnote.daily Facebook Page (1555392597651970)."""
    start_resp = api_request(
        f"{GRAPH_BASE}/{DEFAULT_STILLNOTE_FB_PAGE_ID}/video_reels",
        method="POST",
        headers={"Authorization": f"Bearer {page_token}"},
        json_body={"upload_phase": "start"},
    )
    video_id = start_resp["video_id"]
    upload_url = start_resp.get("upload_url") or f"https://rupload.facebook.com/video-upload/{API_VERSION}/{video_id}"

    video_bytes = mp4_path.read_bytes()
    up_resp = api_request(
        upload_url,
        method="POST",
        headers={
            "Authorization": f"OAuth {page_token}",
            "offset": "0",
            "file_size": str(len(video_bytes)),
            "Content-Type": "application/octet-stream",
        },
        raw_body=video_bytes,
    )
    if not up_resp.get("success", False):
        raise RuntimeError(f"FB Reel upload failed: {up_resp}")

    finish_resp = api_request(
        f"{GRAPH_BASE}/{DEFAULT_STILLNOTE_FB_PAGE_ID}/video_reels",
        method="POST",
        headers={"Authorization": f"Bearer {page_token}"},
        json_body={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
        },
    )
    return {"fb_video_id": video_id, "fb_finish": finish_resp}


def publish_item(batch_dir: Path, data: dict, item: dict, token: str, ig_id: str, media_base_url: str | None) -> dict:
    if item.get("published_media_id"):
        return {"skipped": True, "reason": "already_published", "media_id": item["published_media_id"]}

    # Pre-publish live feed check: mathematically prevents duplicates even if a prior run failed to commit
    existing = find_already_live_post(ig_id, token, item.get("caption", ""), limit=15)
    if existing:
        item["published_media_id"] = existing["media_id"]
        item["published_permalink"] = existing.get("permalink")
        item["published_at_utc"] = existing.get("timestamp") or datetime.now(timezone.utc).isoformat()
        return {"skipped": True, "reason": "found_already_live_on_instagram", **existing}

    fmt = item["format"]
    rendered = item.get("rendered_files", {})
    is_ai_generated = bool(item.get("is_ai_generated", True))

    if fmt == "reel_9x16":
        mp4_path = batch_dir / rendered["video_mp4"]
        res = publish_reel_binary(ig_id, token, mp4_path, item["caption"], is_ai_generated=is_ai_generated)
        # Optional automatic cross-post to Stillnote.daily Facebook Page (never blocks Instagram)
        page_tok, fb_status = get_fb_page_token_if_permitted(token)
        if page_tok:
            try:
                fb_res = publish_fb_page_reel(page_tok, mp4_path, item["caption"])
                res["facebook_crosspost"] = fb_res
                item["fb_published_video_id"] = fb_res.get("fb_video_id")
            except Exception as e:
                res["facebook_crosspost"] = {"error": str(e)}
        else:
            res["facebook_crosspost"] = {"skipped": True, "reason": fb_status}
    elif fmt == "carousel_4x5":
        if not media_base_url:
            raise RuntimeError(
                "Carousel slides require public HTTPS JPEG URLs (--media-base-url or STILLNOTE_MEDIA_BASE_URL)."
            )
        slide_urls = [f"{media_base_url.rstrip('/')}/{rel}" for rel in rendered["slides"]]
        res = publish_carousel(ig_id, token, slide_urls, item["caption"], is_ai_generated=is_ai_generated)
    else:
        raise ValueError(f"Unsupported format: {fmt}")

    item["published_media_id"] = res["media_id"]
    item["published_permalink"] = res.get("permalink")
    item["published_at_utc"] = datetime.now(timezone.utc).isoformat()
    return res


def cmd_verify(_args):
    token = get_token()
    info = get_account_info(token)
    ig_id = str(info.get("user_id") or info.get("id"))
    quota = api_request(
        f"{GRAPH_BASE}/{ig_id}/content_publishing_limit?fields=quota_usage,config",
        headers={"Authorization": f"Bearer {token}"},
    )
    _, fb_status = get_fb_page_token_if_permitted(token)
    print(json.dumps({
        "account": info,
        "publishing_limit": quota,
        "facebook_page_crosspost": {"page_id": DEFAULT_STILLNOTE_FB_PAGE_ID, "status": fb_status},
    }, indent=2))


def cmd_publish_slot(args):
    manifest_path = args.batch_dir / "batch.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not data.get("approved"):
        print("BLOCKED: Batch is not approved (approved=false).", file=sys.stderr)
        sys.exit(2)

    item = next((i for i in data["items"] if i["slot"] == args.slot), None)
    if not item:
        raise ValueError(f"Slot {args.slot} not found in {manifest_path}")

    token = get_token()
    ig_id = get_ig_user_id(token)
    res = publish_item(args.batch_dir, data, item, token, ig_id, args.media_base_url)
    manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"slot": args.slot, "result": res}, indent=2))


MAX_STALE_SECONDS = int(3.5 * 3600)


def cmd_publish_due(args):
    manifest_path = args.batch_dir / "batch.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not data.get("approved"):
        print("Skipping unapproved draft batch.")
        return

    now_moncton = datetime.now(MONCTON_TZ)
    wait_window_sec = max(0, int(getattr(args, "wait_window", 0)) * 60)

    # Check if an approved unpublished slot is due now (within MAX_STALE_SECONDS) or upcoming
    upcoming = []
    due_now = []
    stale_expired = []
    for item in data["items"]:
        if item.get("published_media_id"):
            continue
        sched = datetime.fromisoformat(item["scheduled_local"]).astimezone(MONCTON_TZ)
        delta = (sched - now_moncton).total_seconds()
        if delta < -MAX_STALE_SECONDS:
            stale_expired.append(item)
        elif delta <= 0:
            due_now.append((sched, item))
        elif wait_window_sec > 0 and delta <= wait_window_sec:
            upcoming.append((delta, sched, item))

    results = []
    dirty = False
    if stale_expired and not args.dry_run:
        for item in stale_expired:
            item["published_media_id"] = "SKIPPED_EXPIRED"
            item["skipped_reason"] = f"expired_past_{MAX_STALE_SECONDS}s_at_{now_moncton.isoformat()}"
            results.append({"slot": item["slot"], "id": item["id"], "skipped": "expired"})
            dirty = True
        manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if not due_now and upcoming and not args.dry_run:
        upcoming.sort(key=lambda x: x[0])
        sleep_sec = upcoming[0][0]
        target_str = upcoming[0][1].isoformat()
        print(f"Pre-woken early: waiting {sleep_sec:.1f}s until exact Moncton slot {target_str} ...", flush=True)
        time.sleep(sleep_sec + 1.0)
        now_moncton = datetime.now(MONCTON_TZ)

    # Re-evaluate due items after optional pre-wake sleep
    items_to_process = []
    for item in data["items"]:
        if item.get("published_media_id"):
            continue
        sched = datetime.fromisoformat(item["scheduled_local"]).astimezone(MONCTON_TZ)
        delta = (sched - now_moncton).total_seconds()
        if -MAX_STALE_SECONDS <= delta <= 0:
            items_to_process.append(item)

    if items_to_process:
        token = get_token() if not args.dry_run else ""
        ig_id = get_ig_user_id(token) if not args.dry_run else "DRY_RUN"
        for item in items_to_process:
            if args.dry_run:
                results.append({"slot": item["slot"], "id": item["id"], "would_publish": True, "scheduled": item["scheduled_local"]})
            else:
                try:
                    res = publish_item(args.batch_dir, data, item, token, ig_id, args.media_base_url)
                    results.append({"slot": item["slot"], "id": item["id"], "result": res})
                    dirty = True
                    # Persist immediately after EVERY slot so a later failure can never lose an ID
                    manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                except Exception as err:
                    print(f"ERROR publishing {item['id']}: {err}", file=sys.stderr, flush=True)
                    results.append({"slot": item["slot"], "id": item["id"], "error": str(err)})

    if not args.dry_run and dirty:
        manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"now_moncton": now_moncton.isoformat(), "processed": results}, indent=2))


def cmd_refresh_token(_args):
    token = get_token()
    qs = urllib.parse.urlencode({"grant_type": "ig_refresh_token", "access_token": token})
    resp = api_request(f"https://graph.instagram.com/refresh_access_token?{qs}")
    # Never print raw token to stdout; only print expiry metadata
    print(json.dumps({
        "refreshed": "access_token" in resp,
        "token_type": resp.get("token_type"),
        "expires_in_seconds": resp.get("expires_in"),
    }, indent=2))


def cmd_insights(args):
    token = get_token()
    info = get_account_info(token)
    ig_id = str(info.get("id") or get_ig_user_id(token))
    limit = int(getattr(args, "limit", 10))
    media_resp = api_request(
        f"{GRAPH_BASE}/{ig_id}/media?fields=id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count&limit={limit}",
        headers={"Authorization": f"Bearer {token}"},
    )
    items_out = []
    for m in media_resp.get("data", []):
        mid = m["id"]
        mtype = m.get("media_product_type") or m.get("media_type")
        metrics_data = {}
        # Try v26.0 unified metrics (views, reach, likes, comments, saved, shares, total_interactions)
        for metric_set in (
            "views,reach,saved,shares,total_interactions",
            "reach,saved,shares",
        ):
            try:
                ins = api_request(
                    f"{GRAPH_BASE}/{mid}/insights?metric={metric_set}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                for entry in ins.get("data", []):
                    vals = entry.get("values") or []
                    if vals:
                        metrics_data[entry["name"]] = vals[0].get("value")
                break
            except Exception as e:
                metrics_data["_note"] = str(e)[:180]
        items_out.append({
            "id": mid,
            "timestamp": m.get("timestamp"),
            "type": mtype,
            "permalink": m.get("permalink"),
            "likes": m.get("like_count"),
            "comments": m.get("comments_count"),
            "insights": metrics_data,
            "caption_preview": (m.get("caption") or "").replace("\n", " ")[:70],
        })
    print(json.dumps({
        "account": info,
        "recent_media": items_out,
    }, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Official Meta Instagram API publisher for @stillnote.daily")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ver = sub.add_parser("verify", help="Verify IG token, username, and 24h publishing quota")
    p_ver.set_defaults(func=cmd_verify)

    p_ins = sub.add_parser("insights", help="Fetch live reach, views, likes, saves, and shares for recent posts")
    p_ins.add_argument("--limit", type=int, default=10)
    p_ins.set_defaults(func=cmd_insights)

    p_slot = sub.add_parser("publish-slot", help="Publish a single approved slot immediately")
    p_slot.add_argument("batch_dir", type=Path)
    p_slot.add_argument("--slot", type=int, required=True)
    p_slot.add_argument("--media-base-url", default=os.environ.get("STILLNOTE_MEDIA_BASE_URL"))
    p_slot.set_defaults(func=cmd_publish_slot)

    p_due = sub.add_parser("publish-due", help="Publish all approved slots due at or before current Moncton time")
    p_due.add_argument("batch_dir", type=Path)
    p_due.add_argument("--media-base-url", default=os.environ.get("STILLNOTE_MEDIA_BASE_URL"))
    p_due.add_argument("--wait-window", type=int, default=0, help="Wait up to N minutes if a slot is about to become due")
    p_due.add_argument("--dry-run", action="store_true")
    p_due.set_defaults(func=cmd_publish_due)

    p_ref = sub.add_parser("refresh-token", help="Check/refresh 60-day Instagram long-lived token")
    p_ref.set_defaults(func=cmd_refresh_token)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
