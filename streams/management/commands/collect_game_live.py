import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
from dotenv import load_dotenv
from googleapiclient.discovery import build
from django.core.management.base import BaseCommand
from django.db import transaction
from streams.models import DiscoveredChannel, GameLiveStream

SPLATOON3_GAME_ID = "UCVhW3DfOHgFBYG1Roqp7ukg"
JAPANESE = re.compile(r"[ぁ-んァ-ヶ]")


def fetch_game_live_page():
    try:
        resp = requests.get(
            f"https://www.youtube.com/channel/{SPLATOON3_GAME_ID}/live",
            headers={"Accept-Language": "ja"},
            timeout=30,
        )
    except Exception as e:
        print(f"game live page failed: {str(e)[:120]}")
        return None

    if resp.status_code != 200:
        print(f"game live page failed: status={resp.status_code}")
        return None
    return resp.text


def find_video_renderers(obj, found):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "gridVideoRenderer":
                found.append(value)
            else:
                find_video_renderers(value, found)
    elif isinstance(obj, list):
        for value in obj:
            find_video_renderers(value, found)


def is_live_now(renderer):
    return any(
        badge.get("metadataBadgeRenderer", {}).get("style") == "BADGE_STYLE_TYPE_LIVE_NOW"
        for badge in renderer.get("badges", [])
    )


def parse_game_live(html):
    match = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []

    renderers = []
    find_video_renderers(data, renderers)

    streams = []
    seen_channels = set()
    for renderer in renderers:
        if not is_live_now(renderer):
            continue
        try:
            owner = renderer["shortBylineText"]["runs"][0]
            channel_id = owner["navigationEndpoint"]["browseEndpoint"]["browseId"]
            viewers = re.sub(r"\D", "", renderer["viewCountText"]["runs"][0]["text"])
            stream = {
                "video_id": renderer["videoId"],
                "title": "".join(run["text"] for run in renderer["title"]["runs"]),
                "channel_id": channel_id,
                "channel_name": owner["text"],
                "viewer_count": int(viewers) if viewers else 0,
            }
        except (KeyError, IndexError, TypeError):
            continue

        if channel_id in seen_channels:
            continue
        seen_channels.add(channel_id)
        streams.append(stream)
    return streams


def record_sightings(streams, today):
    channels = {}
    for stream in streams:
        channel, created = DiscoveredChannel.objects.get_or_create(
            channel_id=stream["channel_id"],
            defaults={"channel_name": stream["channel_name"], "last_seen_date": today},
        )
        if not created and channel.last_seen_date != today:
            channel.days_seen += 1
            channel.last_seen_date = today
        channel.channel_name = stream["channel_name"]
        if JAPANESE.search(stream["title"]):
            channel.has_japanese_title = True
        channel.save()
        channels[stream["channel_id"]] = channel
    return channels


def fill_icons(youtube):
    ids = list(DiscoveredChannel.objects.filter(channel_icon="").values_list("channel_id", flat=True))
    for i in range(0, len(ids), 50):
        try:
            resp = youtube.channels().list(part="snippet", id=",".join(ids[i:i + 50])).execute()
        except Exception as e:
            print(f"channels.list failed: {str(e)[:120]}")
            return
        for item in resp.get("items", []):
            DiscoveredChannel.objects.filter(channel_id=item["id"]).update(
                channel_icon=item["snippet"]["thumbnails"]["default"]["url"],
            )


class Command(BaseCommand):
    def handle(self, *args, **options):
        html = fetch_game_live_page()
        streams = parse_game_live(html) if html else []
        if not streams:
            self.stdout.write("配信を1件も取得できませんでした")
            return

        today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        channels = record_sightings(streams, today)

        with transaction.atomic():
            GameLiveStream.objects.all().delete()
            GameLiveStream.objects.bulk_create([
                GameLiveStream(
                    channel=channels[s["channel_id"]],
                    video_id=s["video_id"],
                    title=s["title"][:200],
                    viewer_count=s["viewer_count"],
                )
                for s in streams
            ])

        load_dotenv()
        fill_icons(build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"]))

        self.stdout.write(f"{len(streams)}件の配信を取得しました")
