import csv
import re
import os
from dotenv import load_dotenv
from googleapiclient.discovery import build
from google import genai
from pydantic import BaseModel, Field
from django.conf import settings
from django.core.management.base import BaseCommand
from streams.models import ChannelProfile, RegisteredChannel


AXES = ["entertainment", "explanation", "skill", "unusual", "calmness", "dark"]

ANSWER_KEY_PATH = settings.BASE_DIR.parent / "answer_key.csv"


class ChannelScore(BaseModel):
    entertainment: int = Field(description="エンタメ度 0〜10")
    explanation: int = Field(description="解説度 0〜10")
    skill: int = Field(description="実力 0〜10")
    unusual: int = Field(description="異色度 0〜10")
    calmness: int = Field(description="落ち着き度 0〜10")
    dark: int = Field(description="ダーク度 0〜10")
    reason: str = Field(description="判定の根拠(日本語で3文以内)")


PROMPT = """あなたはスプラトゥーンのYouTubeチャンネルを分類する担当です。
以下のチャンネル情報と、最新動画の一部(映像と音声)をもとに、6つの軸をそれぞれ0〜10の整数で採点してください。
点数は高いほど良いという意味ではなく、そのチャンネルの特徴の強さを表します。

## 軸の定義
- entertainment(エンタメ): 笑い・企画・リアクションなど、どれだけ楽しませようとしているか
- explanation(解説): 立ち回りやブキの使い方を、どれだけ言葉で説明しているか
- skill(実力): 高XPや大会勢など、プレイの上手さをどれだけ見せているか
- unusual(異色): 普通のスプラ実況とどれだけ違うか(マイナーブキ、変わった企画、独特な形式など)
- calmness(落ち着き度): 話す頻度が少なく、声が小さいほど高い。よくしゃべる・声が大きいほど低い。音声から判断すること
- dark(ダーク度): 王道(スーパーマン)ではなく、クールで影がある・ワルっぽい(バットマン)雰囲気がどれだけあるか

## チャンネル情報
チャンネル名: {name}

概要欄:
{description}

最近の動画タイトル:
{titles}
"""


def fetch_channel_info(youtube, channel_id, title_count):
    resp = youtube.channels().list(part="snippet", id=channel_id).execute()
    items = resp.get("items", [])
    description = items[0]["snippet"].get("description", "") if items else ""

    playlist_id = channel_id.replace("UC", "UULF", 1)
    resp = youtube.playlistItems().list(
        part="snippet", playlistId=playlist_id, maxResults=title_count
    ).execute()
    videos = [
        {"video_id": item["snippet"]["resourceId"]["videoId"], "title": item["snippet"]["title"]}
        for item in resp.get("items", [])
    ]

    if videos:
        resp = youtube.videos().list(
            part="contentDetails", id=",".join(v["video_id"] for v in videos)
        ).execute()
        durations = {
            item["id"]: parse_duration(item["contentDetails"]["duration"])
            for item in resp.get("items", [])
        }
        for v in videos:
            v["seconds"] = durations.get(v["video_id"], 0)

    return description, videos


def parse_duration(text):
    match = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", text)
    if not match:
        return 0
    days, hours, minutes, seconds = (int(x or 0) for x in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def classify(client, model, name, description, videos, clip_start, clip_seconds):
    prompt = PROMPT.format(
        name=name,
        description=description or "(なし)",
        titles="\n".join(f"- {v['title']}" for v in videos) or "(なし)",
    )
    contents = [{"type": "text", "text": prompt}]

    clip_video = next((v for v in videos if v.get("seconds", 0) >= clip_start + clip_seconds), None)
    if clip_video and clip_seconds > 0:
        contents.append({
            "type": "video",
            "uri": f"https://www.youtube.com/watch?v={clip_video['video_id']}",
            "processing": {
                "type": "static",
                "start_offset": f"{clip_start}s",
                "end_offset": f"{clip_start + clip_seconds}s",
                "fps": 0.2,
            },
        })

    interaction = client.interactions.create(
        model=model,
        input=contents,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": ChannelScore.model_json_schema(),
        },
    )
    return ChannelScore.model_validate_json(interaction.output_text), clip_video


def load_answer_key():
    if not ANSWER_KEY_PATH.exists():
        return {}
    with open(ANSWER_KEY_PATH, encoding="utf-8") as f:
        return {row["channel_name"]: row for row in csv.DictReader(f)}


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--channel", help="チャンネル名(部分一致)。省略するとYouTubeの全チャンネル")
        parser.add_argument("--model", default="gemini-3.5-flash-lite")
        parser.add_argument("--titles", type=int, default=20)
        parser.add_argument("--clip-start", type=int, default=60, help="切り出し開始(秒)。冒頭のOPを避ける")
        parser.add_argument("--clip-seconds", type=int, default=180, help="0にすると動画を見せない")
        parser.add_argument("--save", action="store_true", help="結果をChannelProfileに保存する")

    def handle(self, *args, **options):
        load_dotenv()
        youtube = build("youtube", "v3", developerKey=os.environ["YOUTUBE_API_KEY"])
        client = genai.Client()

        channels = RegisteredChannel.objects.filter(platform="youtube")
        if options["channel"]:
            channels = channels.filter(channel_name__contains=options["channel"])

        answer_key = load_answer_key()
        errors = {axis: [] for axis in AXES}

        for channel in channels:
            try:
                description, videos = fetch_channel_info(youtube, channel.channel_id, options["titles"])
                score, clip_video = classify(
                    client, options["model"], channel.channel_name, description, videos,
                    options["clip_start"], options["clip_seconds"],
                )
            except Exception as e:
                self.stdout.write(f"{channel.channel_name}: 失敗 {str(e)[:200].split('key=')[0]}")
                continue

            self.stdout.write(f"\n=== {channel.channel_name} ({options['model']}) ===")
            self.stdout.write(f"  見せた動画: {clip_video['title'] if clip_video else '(なし)'}")
            answer = answer_key.get(channel.channel_name)
            for axis in AXES:
                ai_value = getattr(score, axis)
                if answer:
                    my_value = int(answer[axis])
                    errors[axis].append(abs(ai_value - my_value))
                    self.stdout.write(f"  {axis:13} AI={ai_value:2}  自分={my_value:2}  差={ai_value - my_value:+d}")
                else:
                    self.stdout.write(f"  {axis:13} AI={ai_value:2}")
            self.stdout.write(f"  根拠: {score.reason}")

            if options["save"]:
                ChannelProfile.objects.update_or_create(
                    which_channel=channel,
                    defaults={
                        **{axis: getattr(score, axis) for axis in AXES},
                        "reason": score.reason,
                        "model_name": options["model"],
                    },
                )

        if any(errors.values()):
            self.stdout.write("\n=== 平均のずれ ===")
            for axis in AXES:
                if errors[axis]:
                    mean = sum(errors[axis]) / len(errors[axis])
                    self.stdout.write(f"  {axis:13} {mean:.1f}  ({len(errors[axis])}件)")
