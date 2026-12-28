import os
import requests
from dotenv import load_dotenv
from googleapiclient.discovery import build
from django.core.management.base import BaseCommand
from streams.models import DiscoveredChannel, GachaChannel, GachaExtraChannel, RegisteredChannel
from streams.twitch import get_twitch_access_token

MIN_DAYS_SEEN = 10
MIN_SUBSCRIBERS = 100


def gacha_candidates():
    candidates = {}
    discovered = DiscoveredChannel.objects.filter(
        days_seen__gte=MIN_DAYS_SEEN, has_japanese_title=True, excluded=False,
    )
    for channel in discovered:
        candidates[channel.channel_id] = channel.platform

    excluded = set(DiscoveredChannel.objects.filter(excluded=True).values_list("channel_id", flat=True))
    for channel in RegisteredChannel.objects.all():
        if channel.channel_id not in excluded:
            candidates[channel.channel_id] = channel.platform

    for channel in GachaExtraChannel.objects.all():
        candidates[channel.channel_id] = channel.platform
    return candidates


def always_included():
    excluded = set(DiscoveredChannel.objects.filter(excluded=True).values_list("channel_id", flat=True))
    registered = set(RegisteredChannel.objects.values_list("channel_id", flat=True)) - excluded
    return registered | set(GachaExtraChannel.objects.values_list("channel_id", flat=True))


def keep_channels(fetched, always):
    return [
        (platform, channel) for platform, channel in fetched
        if channel["channel_id"] in always or channel["subscriber_count"] >= MIN_SUBSCRIBERS
    ]


def fetch_youtube_channels(youtube, ids):
    channels = []
    for i in range(0, len(ids), 50):
        resp = youtube.channels().list(part="snippet,statistics", id=",".join(ids[i:i + 50])).execute()
        for item in resp.get("items", []):
            channels.append({
                "channel_id": item["id"],
                "channel_name": item["snippet"]["title"],
                "channel_icon": item["snippet"]["thumbnails"]["medium"]["url"],
                "subscriber_count": int(item["statistics"].get("subscriberCount", 0)),
            })
    return channels


def fetch_twitch_channels(headers, logins):
    channels = []
    for i in range(0, len(logins), 100):
        resp = requests.get(
            "https://api.twitch.tv/helix/users",
            params=[("login", login) for login in logins[i:i + 100]],
            headers=headers,
            timeout=30,
        )
        for user in resp.json()["data"]:
            followers = requests.get(
                "https://api.twitch.tv/helix/channels/followers",
                params={"broadcaster_id": user["id"]},
                headers=headers,
                timeout=30,
            ).json()["total"]
            channels.append({
                "channel_id": user["login"],
                "channel_name": user["display_name"],
                "channel_icon": user["profile_image_url"],
                "subscriber_count": followers,
            })
    return channels


class Command(BaseCommand):
    def handle(self, *args, **options):
        load_dotenv()
        candidates = gacha_candidates()
        youtube_ids = sorted(cid for cid, platform in candidates.items() if platform == "youtube")
        twitch_logins = sorted(cid for cid, platform in candidates.items() if platform == "twitch")

        youtube = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"])
        client_id = os.environ["TWITCH_CLIENT_ID"]
        token = get_twitch_access_token(client_id, os.environ["TWITCH_CLIENT_SECRET"])
        headers = {"Client-Id": client_id, "Authorization": f"Bearer {token}"}

        fetched = [("youtube", c) for c in fetch_youtube_channels(youtube, youtube_ids)]
        fetched += [("twitch", c) for c in fetch_twitch_channels(headers, twitch_logins)]
        fetched = keep_channels(fetched, always_included())

        for platform, channel in fetched:
            GachaChannel.objects.update_or_create(
                channel_id=channel["channel_id"],
                defaults={
                    "channel_name": channel["channel_name"],
                    "channel_icon": channel["channel_icon"],
                    "platform": platform,
                    "subscriber_count": channel["subscriber_count"],
                },
            )

        kept_ids = [channel["channel_id"] for _, channel in fetched]
        removed, _ = GachaChannel.objects.exclude(channel_id__in=kept_ids).delete()
        self.stdout.write(f"{len(fetched)}チャンネルを更新、{removed}チャンネルを外しました")
