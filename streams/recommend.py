from .models import ChannelProfile, ChannelStatus


AXES = ["entertainment", "explanation", "skill", "unusual", "calmness"]
KINDS = ["live", "video", "short"]

MAX_ITEMS = 8
DISCOVERY_SLOTS = 2


def parse_clicks(text, max_clicks=50):
    clicks = []
    for part in (text or "").split(",")[:max_clicks]:
        channel_id, _, kind = part.partition(":")
        if channel_id.isdigit() and kind in KINDS:
            clicks.append((int(channel_id), kind))
    return clicks


def profile_vector(profile):
    return [getattr(profile, axis) / 10 for axis in AXES]


def similarity(a, b):
    return 1 - sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def kind_weights(clicks):
    counts = {kind: 1 for kind in KINDS}
    for _, kind in clicks:
        counts[kind] += 1
    total = sum(counts.values())
    return {kind: count / total for kind, count in counts.items()}


def build_candidates(statuses):
    candidates = []
    for status in statuses:
        channel = status.which_channel
        if status.is_live:
            if channel.platform == "twitch":
                url = f"https://twitch.tv/{channel.channel_id}"
            else:
                url = f"https://www.youtube.com/channel/{channel.channel_id}/live"
            candidates.append({
                "kind": "live", "status": status, "url": url,
                "title": status.live_title, "thumbnail": status.live_thumbnail,
            })
        if status.new_video_exist and status.latest_video_id:
            candidates.append({
                "kind": "video", "status": status,
                "url": f"https://www.youtube.com/watch?v={status.latest_video_id}",
                "title": status.latest_video_title, "thumbnail": status.latest_video_thumbnail,
            })
        if status.new_short_exist and status.latest_short_id:
            candidates.append({
                "kind": "short", "status": status,
                "url": f"https://www.youtube.com/shorts/{status.latest_short_id}",
                "title": status.latest_short_title, "thumbnail": status.latest_short_thumbnail,
            })
    return candidates


def rank(candidates, profiles, clicks):
    clicked_vectors = [profiles[c] for c, _ in clicks if c in profiles]
    if not clicked_vectors:
        return []
    preference = [sum(values) / len(clicked_vectors) for values in zip(*clicked_vectors)]
    weights = kind_weights(clicks)

    best = {}
    for candidate in candidates:
        channel_id = candidate["status"].which_channel_id
        if channel_id not in profiles:
            continue
        score = similarity(preference, profiles[channel_id]) * weights[candidate["kind"]]
        if channel_id not in best or score > best[channel_id][0]:
            best[channel_id] = (score, candidate)

    ordered = [c for _, c in sorted(best.values(), key=lambda x: x[0], reverse=True)]

    clicked_ids = {c for c, _ in clicks}
    unclicked = [c for c in ordered if c["status"].which_channel_id not in clicked_ids]
    reserved = unclicked[:DISCOVERY_SLOTS]
    rest = [c for c in ordered if c not in reserved][:MAX_ITEMS - len(reserved)]
    return sorted(rest + reserved, key=ordered.index)


def recommend(clicks):
    statuses = ChannelStatus.objects.select_related("which_channel")
    profiles = {p.which_channel_id: profile_vector(p) for p in ChannelProfile.objects.all()}
    items = rank(build_candidates(statuses), profiles, clicks)

    return [
        {
            "kind": item["kind"],
            "url": item["url"],
            "title": item["title"],
            "thumbnail": item["thumbnail"],
            "channel_id": item["status"].which_channel_id,
            "channel_name": item["status"].which_channel.channel_name,
            "channel_icon": item["status"].which_channel.channel_icon,
            "viewer_count": item["status"].viewer_count if item["kind"] == "live" else None,
        }
        for item in items
    ]
