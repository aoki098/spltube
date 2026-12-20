import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
from dotenv import load_dotenv
from googleapiclient.discovery import build
from django.core.management.base import BaseCommand
from django.db import transaction
from streams.models import DiscoveredChannel, GameLiveStream
from streams.twitch import get_twitch_access_token

SPLATOON3_GAME_ID = "UCVhW3DfOHgFBYG1Roqp7ukg"
SPLATOON3_TWITCH_GAME_ID = "1158884259"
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
                "platform": "youtube",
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


def is_splatoon_stream(video_id):
    try:
        resp = requests.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers={"Accept-Language": "ja"},
            timeout=30,
        )
    except Exception as e:
        print(f"watch page failed for {video_id}: {str(e)[:120]}")
        return False
    return resp.status_code == 200 and SPLATOON3_GAME_ID in resp.text


def keep_splatoon_streams(streams):
    checked = set(GameLiveStream.objects.filter(channel__platform="youtube").values_list("video_id", flat=True))
    new_ids = [s["video_id"] for s in streams if s["video_id"] not in checked]
    with ThreadPoolExecutor(max_workers=5) as executor:
        results = dict(zip(new_ids, executor.map(is_splatoon_stream, new_ids)))
    return [s for s in streams if s["video_id"] in checked or results[s["video_id"]]]


def twitch_headers():
    client_id = os.environ["TWITCH_CLIENT_ID"]
    token = get_twitch_access_token(client_id, os.environ["TWITCH_CLIENT_SECRET"])
    return {"Client-Id": client_id, "Authorization": f"Bearer {token}"}


def fetch_twitch_streams(headers):
    try:
        resp = requests.get(
            "https://api.twitch.tv/helix/streams",
            params={"game_id": SPLATOON3_TWITCH_GAME_ID, "language": "ja", "first": 100},
            headers=headers,
            timeout=30,
        )
        data = resp.json()["data"]
    except Exception as e:
        print(f"twitch streams failed: {str(e)[:120]}")
        return None

    return [
        {
            "platform": "twitch",
            "video_id": stream["id"],
            "title": stream["title"],
            "channel_id": stream["user_login"],
            "channel_name": stream["user_name"],
            "viewer_count": stream["viewer_count"],
        }
        for stream in data
    ]


def record_sightings(streams, today):
    channels = {}
    for stream in streams:
        channel, created = DiscoveredChannel.objects.get_or_create(
            channel_id=stream["channel_id"],
            defaults={
                "channel_name": stream["channel_name"],
                "platform": stream["platform"],
                "last_seen_date": today,
            },
        )
        if not created and channel.last_seen_date != today:
            channel.days_seen += 1
            channel.last_seen_date = today
        channel.channel_name = stream["channel_name"]
        if stream["platform"] == "twitch" or JAPANESE.search(stream["title"]):
            channel.has_japanese_title = True
        channel.save()
        channels[stream["channel_id"]] = channel
    return channels


def fill_icons(youtube):
    ids = list(DiscoveredChannel.objects.filter(channel_icon="", platform="youtube").values_list("channel_id", flat=True))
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


def fill_twitch_icons(headers):
    logins = list(DiscoveredChannel.objects.filter(channel_icon="", platform="twitch").values_list("channel_id", flat=True))
    for i in range(0, len(logins), 100):
        try:
            resp = requests.get(
                "https://api.twitch.tv/helix/users",
                params=[("login", login) for login in logins[i:i + 100]],
                headers=headers,
                timeout=30,
            )
            users = resp.json()["data"]
        except Exception as e:
            print(f"twitch users failed: {str(e)[:120]}")
            return
        for user in users:
            DiscoveredChannel.objects.filter(channel_id=user["login"]).update(
                channel_icon=user["profile_image_url"],
            )


def save_streams(platform, streams, channels):
    with transaction.atomic():
        GameLiveStream.objects.filter(channel__platform=platform).delete()
        GameLiveStream.objects.bulk_create([
            GameLiveStream(
                channel=channels[s["channel_id"]],
                video_id=s["video_id"],
                title=s["title"][:200],
                viewer_count=s["viewer_count"],
            )
            for s in streams
        ])


class Command(BaseCommand):
    def handle(self, *args, **options):
        load_dotenv()
        today = datetime.now(ZoneInfo("Asia/Tokyo")).date()

        html = fetch_game_live_page()
        youtube_streams = keep_splatoon_streams(parse_game_live(html)) if html else []
        if youtube_streams:
            save_streams("youtube", youtube_streams, record_sightings(youtube_streams, today))
            fill_icons(build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"]))
            self.stdout.write(f"{len(youtube_streams)}件の配信を取得しました")
        else:
            self.stdout.write("配信を1件も取得できませんでした")

        try:
            headers = twitch_headers()
        except Exception as e:
            self.stdout.write(f"Twitchのトークンを取得できませんでした: {str(e)[:120]}")
            return

        twitch_streams = fetch_twitch_streams(headers)
        if twitch_streams is None:
            self.stdout.write("Twitchの配信を取得できませんでした")
            return
        save_streams("twitch", twitch_streams, record_sightings(twitch_streams, today))
        fill_twitch_icons(headers)
        self.stdout.write(f"Twitchの配信を{len(twitch_streams)}件取得しました")
