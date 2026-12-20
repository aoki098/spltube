import re
from datetime import timedelta
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from .gacha import draw, rank_totals, rarity_of
from .gacha_card import render_card
from .models import ChannelStatus, GachaChannel, GameLiveStream, RegisteredChannel
from .recommend import parse_clicks, recommend

GAME_LIVE_MIN_VIEWERS = 30
GAME_LIVE_LIMIT = 20
GAME_LIVE_MAX_AGE = timedelta(minutes=30)
JAPANESE = re.compile(r"[ぁ-んァ-ヶ]")


def registered_live_items(statuses):
    items = []
    for status in statuses:
        channel = status.which_channel
        if channel.platform == "twitch":
            url = f"https://twitch.tv/{channel.channel_id}"
        else:
            url = f"https://www.youtube.com/channel/{channel.channel_id}/live"
        items.append({
            "channel_pk": channel.id,
            "platform": channel.platform,
            "url": url,
            "icon": channel.channel_icon,
            "name": channel.channel_name,
            "thumbnail": status.live_thumbnail,
            "title": status.live_title,
            "viewer_count": status.viewer_count,
        })
    return items


def game_live_items():
    registered_ids = RegisteredChannel.objects.values_list("channel_id", flat=True)
    streams = (
        GameLiveStream.objects.select_related("channel")
        .filter(
            viewer_count__gte=GAME_LIVE_MIN_VIEWERS,
            fetched_at__gte=timezone.now() - GAME_LIVE_MAX_AGE,
            channel__excluded=False,
        )
        .exclude(channel__channel_id__in=registered_ids)
        .order_by("-viewer_count")
    )

    items = []
    for stream in streams:
        channel = stream.channel
        if channel.platform == "twitch":
            url = f"https://twitch.tv/{channel.channel_id}"
            thumbnail = f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{channel.channel_id}-440x248.jpg"
        else:
            if not JAPANESE.search(stream.title):
                continue
            url = f"https://www.youtube.com/watch?v={stream.video_id}"
            thumbnail = f"https://i.ytimg.com/vi/{stream.video_id}/mqdefault.jpg"
        items.append({
            "platform": channel.platform,
            "url": url,
            "icon": channel.channel_icon,
            "name": channel.channel_name,
            "thumbnail": thumbnail,
            "title": stream.title,
            "viewer_count": stream.viewer_count,
        })
        if len(items) >= GAME_LIVE_LIMIT:
            break
    return items


def channel_list(request):
    base = ChannelStatus.objects.select_related("which_channel")
    live = registered_live_items(base.filter(is_live=True))
    live = sorted(live + game_live_items(), key=lambda item: item["viewer_count"], reverse=True)
    videos = base.filter(new_video_exist=True).order_by("-latest_video_view_velocity")
    shorts = base.filter(new_short_exist=True).order_by("-latest_short_view_velocity")
    return render(request, "streams/channel_list.html", {
        "live": live,
        "videos": videos,
        "shorts": shorts,
        "use_analytics": not settings.DEBUG,
        "gacha_totals": rank_totals(),
    })


def recommend_list(request):
    clicks = parse_clicks(request.GET.get("clicks"))
    return JsonResponse({"items": recommend(clicks)})


def gacha_draw(request):
    result = draw()
    if result is None:
        return JsonResponse({"error": "no channels"}, status=404)

    channel, rarity = result
    return JsonResponse({
        "channel_id": channel.channel_id,
        "channel_name": channel.channel_name,
        "channel_icon": channel.channel_icon,
        "platform": channel.platform,
        "subscriber_count": channel.subscriber_count,
        "rarity": rarity,
    })


def gacha_share(request, channel_id):
    channel = GachaChannel.objects.filter(channel_id=channel_id).first()
    if channel is None:
        return redirect("/?gacha")
    rarity = rarity_of(channel.subscriber_count)
    return render(request, "streams/gacha_share.html", {
        "channel": channel,
        "title": f"スプラ実況者ガチャで「{channel.channel_name}」さん({rarity}ランク)が出た！",
    })


def gacha_card(request, channel_id):
    channel = GachaChannel.objects.filter(channel_id=channel_id).first()
    if channel is None:
        raise Http404
    image = render_card(
        channel.channel_name, channel.channel_icon, channel.platform,
        channel.subscriber_count, rarity_of(channel.subscriber_count),
    )
    response = HttpResponse(image, content_type="image/png")
    response["Cache-Control"] = "public, max-age=86400"
    return response
