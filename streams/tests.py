import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
import httplib2
from googleapiclient.errors import HttpError
from django.test import TestCase
from django.utils import timezone as django_timezone
from .gacha import draw, rank_totals, rarity_of
from .management.commands.update_gacha import gacha_candidates, keep_channels
from .models import RegisteredChannel, ChannelStatus, ChannelProfile, DiscoveredChannel, GachaChannel, GachaExtraChannel, GameLiveStream
from .recommend import parse_clicks, kind_weights, similarity, recommend
from .management.commands.check_health import (
    check_game_live,
    check_data_freshness,
    check_live_detection,
)
from .management.commands.collect_game_live import fetch_twitch_streams, keep_splatoon_streams, parse_game_live, record_sightings, save_streams
from .management.commands.check_status import (
    check_youtube_live,
    fetch_live_data,
    fetch_video_details,
    get_twitch_stream,
    get_youtube_live_details,
    get_youtube_view_count,
    has_recent_upload,
)


class RegisteredChannelTests(TestCase):
    def test_チャンネルが作成できる(self):
        channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="テストチャンネル",
            channel_icon="https://example.com/icon.png",
        )
        self.assertEqual(channel.channel_name, "テストチャンネル")
        self.assertEqual(channel.platform, "youtube")  # デフォルト値の確認


class ChannelStatusTests(TestCase):
    def setUp(self):
        # 各テストの前に、共通で使うチャンネルを1つ用意する
        self.channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="テストチャンネル",
            channel_icon="https://example.com/icon.png",
        )

    def test_配信中ステータスが作成できる(self):
        status = ChannelStatus.objects.create(
            which_channel=self.channel,
            is_live=True,
            new_video_exist=False,
        )
        self.assertTrue(status.is_live)
        self.assertEqual(status.which_channel, self.channel)

    def test_チャンネルが消えたらステータスも消える(self):
        ChannelStatus.objects.create(
            which_channel=self.channel,
            is_live=False,
            new_video_exist=False,
        )
        self.channel.delete()
        self.assertEqual(ChannelStatus.objects.count(), 0)


class ChannelListViewTests(TestCase):
    def test_一覧ページが正常に表示される(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

    def test_配信中のチャンネルが一覧に表示される(self):
        channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="配信中テストチャンネル",
            channel_icon="https://example.com/icon.png",
        )
        ChannelStatus.objects.create(
            which_channel=channel,
            is_live=True,
            new_video_exist=False,
        )
        response = self.client.get("/")
        self.assertContains(response, "配信中テストチャンネル")

    def test_配信していないチャンネルは配信中セクションに出ない(self):
        # 否定側のテスト: is_live=Falseのチャンネルが、間違って表示されていないか
        channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="オフラインテストチャンネル",
            channel_icon="https://example.com/icon.png",
        )
        ChannelStatus.objects.create(
            which_channel=channel,
            is_live=False,
            new_video_exist=False,
        )
        response = self.client.get("/")
        self.assertNotContains(response, "オフラインテストチャンネル")

    def test_配信中は視聴者数の多い順に並ぶ(self):
        少ない = RegisteredChannel.objects.create(
            channel_id="UCsukunaixxxxxxxxxxxxx", channel_name="視聴者少ない", channel_icon="https://example.com/a.png",
        )
        多い = RegisteredChannel.objects.create(
            channel_id="UCooixxxxxxxxxxxxxxxxx", channel_name="視聴者多い", channel_icon="https://example.com/b.png",
        )
        ChannelStatus.objects.create(which_channel=少ない, is_live=True, new_video_exist=False, viewer_count=10)
        ChannelStatus.objects.create(which_channel=多い, is_live=True, new_video_exist=False, viewer_count=999)

        response = self.client.get("/")
        content = response.content.decode()
        # 「視聴者多い」の方が先に出てくるはず
        self.assertLess(content.index("視聴者多い"), content.index("視聴者少ない"))

    def test_新着動画は再生数の伸び順に並ぶ(self):
        伸び小 = RegisteredChannel.objects.create(
            channel_id="UCnobisyouxxxxxxxxxxxx", channel_name="伸び小さい動画", channel_icon="https://example.com/a.png",
        )
        伸び大 = RegisteredChannel.objects.create(
            channel_id="UCnobidaixxxxxxxxxxxxx", channel_name="伸び大きい動画", channel_icon="https://example.com/b.png",
        )
        ChannelStatus.objects.create(
            which_channel=伸び小, is_live=False, new_video_exist=True, latest_video_view_velocity=5,
        )
        ChannelStatus.objects.create(
            which_channel=伸び大, is_live=False, new_video_exist=True, latest_video_view_velocity=500,
        )

        response = self.client.get("/")
        content = response.content.decode()
        self.assertLess(content.index("伸び大きい動画"), content.index("伸び小さい動画"))


class HasRecentUploadTests(TestCase):
    # has_recent_uploadは本物のYouTube APIを呼ぶので、
    # APIクライアントを偽物(モック)に差し替えてテストする

    def _偽のyoutube(self, published_at):
        youtube = MagicMock()
        youtube.playlistItems().list().execute.return_value = {
            "items": [{
                "snippet": {
                    "publishedAt": published_at,
                    "title": "テスト動画タイトル",
                    "thumbnails": {"high": {"url": "https://example.com/thumb.jpg"}},
                    "resourceId": {"videoId": "abcdefghijk"},
                }
            }]
        }
        return youtube

    def test_24時間以内の投稿はis_recentがTrue(self):
        今 = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        youtube = self._偽のyoutube(今)

        result = has_recent_upload(youtube, "UULFxxxxxxxxxxxxxxxxxxxxxx")

        self.assertTrue(result["is_recent"])
        self.assertEqual(result["video_id"], "abcdefghijk")
        self.assertEqual(result["title"], "テスト動画タイトル")
        self.assertEqual(result["thumbnail"], "https://example.com/thumb.jpg")

    def test_25時間前の投稿はis_recentがFalse(self):
        昔 = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat().replace("+00:00", "Z")
        youtube = self._偽のyoutube(昔)

        result = has_recent_upload(youtube, "UULFxxxxxxxxxxxxxxxxxxxxxx")

        self.assertFalse(result["is_recent"])

    def test_取得に失敗したらNoneを返す(self):
        # API呼び出しが例外を投げた場合、「新着なし」ではなく「取得失敗(None)」を返す
        youtube = MagicMock()
        youtube.playlistItems().list().execute.side_effect = Exception("API error")

        result = has_recent_upload(youtube, "UULFxxxxxxxxxxxxxxxxxxxxxx")

        self.assertIsNone(result)

    def test_404は新着なしとして扱う(self):
        # ショートを投稿していないチャンネルはUUSH再生リストが存在せず404になる
        # これは取得失敗ではないので、Noneではなく「新着なし」を返す
        youtube = MagicMock()
        エラー = HttpError(httplib2.Response({"status": 404}), b"not found")
        youtube.playlistItems().list().execute.side_effect = エラー

        result = has_recent_upload(youtube, "UUSHxxxxxxxxxxxxxxxxxxxxxx")

        self.assertIsNotNone(result)
        self.assertFalse(result["is_recent"])


class CheckYoutubeLiveTests(TestCase):
    # check_youtube_liveは/liveページのHTMLを見て配信中か判定する
    # 本物のページは1MB以上あるので、判定に必要な部分だけを持つ偽のHTMLを使う

    def _偽のページ(self, text, status_code=200):
        response = MagicMock()
        response.text = text
        response.status_code = status_code
        return patch("streams.management.commands.check_status.requests.get",
                     return_value=response)

    # 配信中のページの構造(おすすめ動画のvideoIdが先に出てくるのが再現ポイント)
    配信中のHTML = (
        '{"videoId":"osusumeVID1"}'
        '"viewCount":{"videoViewCountRenderer":{"isLive":true}}'
        '"currentVideoEndpoint":{"clickTrackingParams":"xxx",'
        '"watchEndpoint":{"videoId":"haishinVID1"}}'
    )

    def test_配信中ならTrueと配信の動画IDを返す(self):
        with self._偽のページ(self.配信中のHTML):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx")

        self.assertTrue(is_live)
        # ページ先頭のおすすめ動画ではなく、今開いている配信のIDが取れること
        self.assertEqual(video_id, "haishinVID1")

    def test_配信していなければFalseを返す(self):
        with self._偽のページ('{"videoId":"osusumeVID1"}チャンネルページの中身'):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx")

        self.assertFalse(is_live)
        self.assertIsNone(video_id)

    def test_スプラ以外の配信は配信していない扱いにする(self):
        with self._偽のページ(self.配信中のHTML):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx", splatoon_only=True)

        self.assertFalse(is_live)
        self.assertIsNone(video_id)

    def test_スプラの配信なら配信中にする(self):
        with self._偽のページ(self.配信中のHTML + '"browseId":"UCVhW3DfOHgFBYG1Roqp7ukg"'):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx", splatoon_only=True)

        self.assertTrue(is_live)
        self.assertEqual(video_id, "haishinVID1")

    def test_ページが取得できなかったらNoneを返す(self):
        # 429などで弾かれた場合、「配信していない」と誤って判定してはいけない
        with self._偽のページ("", status_code=429):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx")

        self.assertIsNone(is_live)
        self.assertIsNone(video_id)

    def test_通信自体が失敗してもNoneを返す(self):
        with patch("streams.management.commands.check_status.requests.get",
                   side_effect=Exception("connection error")):
            is_live, video_id = check_youtube_live("UCtestxxxxxxxxxxxxxxxxx")

        self.assertIsNone(is_live)
        self.assertIsNone(video_id)


class CheckHealthTests(TestCase):
    # check_healthは「壊れていることに気づけない」状態を防ぐための監視
    # 異常があれば説明の文字列を、問題なければNoneを返す作りになっている

    def _偽の判定(self, is_live, video_id):
        return patch("streams.management.commands.check_health.check_youtube_live",
                     return_value=(is_live, video_id))

    def test_常時配信が検知できていれば異常なし(self):
        with self._偽の判定(True, "haishinVID1"):
            self.assertIsNone(check_live_detection())

    def test_常時配信が検知できなければ異常とみなす(self):
        # ページの構造が変わってYouTubeの配信を拾えなくなった状態
        with self._偽の判定(False, None):
            結果 = check_live_detection()

        self.assertIsNotNone(結果)
        self.assertIn("構造", 結果)

    def test_ページを取得できなければ異常とみなす(self):
        with self._偽の判定(None, None):
            self.assertIsNotNone(check_live_detection())

    def test_動画IDが取れなければ異常とみなす(self):
        with self._偽の判定(True, None):
            self.assertIsNotNone(check_live_detection())

    def test_データが新しければ異常なし(self):
        channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="テストチャンネル",
            channel_icon="https://example.com/icon.png",
        )
        ChannelStatus.objects.create(which_channel=channel, is_live=False)

        self.assertIsNone(check_data_freshness())

    def test_データが古ければ異常とみなす(self):
        # cronが止まってDBが更新されなくなった状態
        channel = RegisteredChannel.objects.create(
            channel_id="UCtestxxxxxxxxxxxxxxxxx",
            channel_name="テストチャンネル",
            channel_icon="https://example.com/icon.png",
        )
        status = ChannelStatus.objects.create(which_channel=channel, is_live=False)
        # checked_atはauto_nowなので、保存後にupdateで直接書き換える
        古い時刻 = django_timezone.now() - timedelta(hours=3)
        ChannelStatus.objects.filter(pk=status.pk).update(checked_at=古い時刻)

        結果 = check_data_freshness()

        self.assertIsNotNone(結果)
        self.assertIn("更新されていません", 結果)

    def test_チャンネルが1件もなければ異常とみなす(self):
        self.assertIsNotNone(check_data_freshness())


class FetchVideoDetailsTests(TestCase):
    # fetch_video_detailsは動画IDをまとめてAPIに渡すことでクォータを節約する
    # 「何回API呼び出しが発生したか」がそのまま消費量なので、回数をテストする

    def _偽のyoutube(self, items):
        youtube = MagicMock()
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": items}
        return youtube

    def _呼び出し回数(self, youtube):
        return youtube.videos.return_value.list.call_count

    def test_50件までは1回のAPI呼び出しで済む(self):
        video_ids = [f"video{i:06d}" for i in range(50)]
        youtube = self._偽のyoutube([])

        fetch_video_details(youtube, video_ids)

        self.assertEqual(self._呼び出し回数(youtube), 1)

    def test_51件だと2回に分かれる(self):
        # videos.listは1回50件までなので、超えたら分割される
        video_ids = [f"video{i:06d}" for i in range(51)]
        youtube = self._偽のyoutube([])

        fetch_video_details(youtube, video_ids)

        self.assertEqual(self._呼び出し回数(youtube), 2)

    def test_同じ動画IDは重複して数えない(self):
        youtube = self._偽のyoutube([])

        fetch_video_details(youtube, ["abcdefghijk"] * 60)

        self.assertEqual(self._呼び出し回数(youtube), 1)

    def test_動画IDをキーにした辞書が返る(self):
        youtube = self._偽のyoutube([
            {"id": "abcdefghijk", "statistics": {"viewCount": "1234"}},
        ])

        details = fetch_video_details(youtube, ["abcdefghijk"])

        self.assertEqual(get_youtube_view_count(details, "abcdefghijk"), 1234)

    def test_API呼び出しが失敗しても落ちない(self):
        youtube = MagicMock()
        youtube.videos.return_value.list.return_value.execute.side_effect = Exception("API error")

        details = fetch_video_details(youtube, ["abcdefghijk"])

        self.assertEqual(details, {})

    def test_取得できなかった動画は再生数0になる(self):
        self.assertEqual(get_youtube_view_count({}, "abcdefghijk"), 0)

    def test_配信詳細が取得できなかったらNoneを返す(self):
        # 「配信していない」ではなく「取得失敗」なので、前回の値を残すためNoneを返す
        self.assertIsNone(get_youtube_live_details({}, "abcdefghijk"))

    def _配信の詳細(self, broadcast_content):
        return {
            "abcdefghijk": {
                "snippet": {
                    "title": "テスト配信タイトル",
                    "thumbnails": {"high": {"url": "https://example.com/live.jpg"}},
                    "liveBroadcastContent": broadcast_content,
                },
                "liveStreamingDetails": {"concurrentViewers": "567"},
            }
        }

    def test_配信詳細から同時接続者数を取り出せる(self):
        live = get_youtube_live_details(self._配信の詳細("live"), "abcdefghijk")

        self.assertTrue(live["is_live"])
        self.assertEqual(live["viewer_count"], 567)
        self.assertEqual(live["title"], "テスト配信タイトル")
        self.assertEqual(live["thumbnail"], "https://example.com/live.jpg")

    def test_配信待機所は配信中として扱わない(self):
        # 開始前の待機所ページも配信中と同じHTMLになるので、APIの値で弾く必要がある
        live = get_youtube_live_details(self._配信の詳細("upcoming"), "abcdefghijk")

        self.assertFalse(live["is_live"])
        self.assertEqual(live["viewer_count"], 0)


def make_game_live_html(streams):
    items = []
    for s in streams:
        items.append({"gridVideoRenderer": {
            "videoId": s["video_id"],
            "title": {"runs": [{"text": s["title"]}]},
            "shortBylineText": {"runs": [{
                "text": s["channel_name"],
                "navigationEndpoint": {"browseEndpoint": {"browseId": s["channel_id"]}},
            }]},
            "viewCountText": {"runs": [{"text": s["viewers"]}, {"text": " 人が視聴中"}]},
            "badges": [{"metadataBadgeRenderer": {"style": s.get("badge", "BADGE_STYLE_TYPE_LIVE_NOW")}}],
        }})
    data = {"contents": {"gridRenderer": {"items": items}}}
    return "<script>var ytInitialData = " + json.dumps(data, ensure_ascii=False) + ";</script>"


class GameLiveParseTests(TestCase):
    def test_配信中の配信を取り出せる(self):
        html = make_game_live_html([
            {"video_id": "aaaaaaaaaaa", "title": "スプラ配信", "channel_id": "UCa", "channel_name": "A", "viewers": "2,383"},
        ])
        streams = parse_game_live(html)
        self.assertEqual(len(streams), 1)
        self.assertEqual(streams[0]["channel_id"], "UCa")
        self.assertEqual(streams[0]["viewer_count"], 2383)

    def test_配信中でないものは取り出さない(self):
        html = make_game_live_html([
            {"video_id": "aaaaaaaaaaa", "title": "アーカイブ", "channel_id": "UCa", "channel_name": "A", "viewers": "10", "badge": "OTHER"},
        ])
        self.assertEqual(parse_game_live(html), [])

    def test_同じチャンネルは1件にまとめる(self):
        html = make_game_live_html([
            {"video_id": "aaaaaaaaaaa", "title": "1つ目", "channel_id": "UCa", "channel_name": "A", "viewers": "50"},
            {"video_id": "bbbbbbbbbbb", "title": "2つ目", "channel_id": "UCa", "channel_name": "A", "viewers": "40"},
        ])
        streams = parse_game_live(html)
        self.assertEqual(len(streams), 1)
        self.assertEqual(streams[0]["video_id"], "aaaaaaaaaaa")

    def test_ページの形が違うときは空になる(self):
        self.assertEqual(parse_game_live("<html></html>"), [])


class RecordSightingsTests(TestCase):
    def stream(self, title="スプラ配信"):
        return {"platform": "youtube", "video_id": "aaaaaaaaaaa", "title": title, "channel_id": "UCa", "channel_name": "A", "viewer_count": 10}

    def test_同じ日に何回出ても1日と数える(self):
        today = datetime(2026, 12, 10).date()
        record_sightings([self.stream()], today)
        record_sightings([self.stream()], today)
        self.assertEqual(DiscoveredChannel.objects.get(channel_id="UCa").days_seen, 1)

    def test_違う日に出たら日数が増える(self):
        record_sightings([self.stream()], datetime(2026, 12, 10).date())
        record_sightings([self.stream()], datetime(2026, 12, 11).date())
        self.assertEqual(DiscoveredChannel.objects.get(channel_id="UCa").days_seen, 2)

    def test_日本語のタイトルかどうかを記録する(self):
        record_sightings([self.stream(title="Splatoon 3 ranked")], datetime(2026, 12, 10).date())
        self.assertFalse(DiscoveredChannel.objects.get(channel_id="UCa").has_japanese_title)
        record_sightings([self.stream(title="スプラ配信")], datetime(2026, 12, 10).date())
        self.assertTrue(DiscoveredChannel.objects.get(channel_id="UCa").has_japanese_title)


class GameLiveViewTests(TestCase):
    def add_stream(self, channel_id, name, viewers, title="スプラ配信", excluded=False, platform="youtube"):
        channel = DiscoveredChannel.objects.create(
            channel_id=channel_id, channel_name=name, last_seen_date=datetime(2026, 12, 10).date(),
            excluded=excluded, platform=platform,
        )
        return GameLiveStream.objects.create(channel=channel, video_id="aaaaaaaaaaa", title=title, viewer_count=viewers)

    def test_30人以上の配信が配信中に出る(self):
        self.add_stream("UCa", "ゲームページの配信者", 30)
        self.assertContains(self.client.get("/"), "ゲームページの配信者")

    def test_30人未満の配信は出ない(self):
        self.add_stream("UCa", "少ない配信者", 29)
        self.assertNotContains(self.client.get("/"), "少ない配信者")

    def test_除外したチャンネルは出ない(self):
        self.add_stream("UCa", "除外した配信者", 100, excluded=True)
        self.assertNotContains(self.client.get("/"), "除外した配信者")

    def test_日本語でないタイトルは出ない(self):
        self.add_stream("UCa", "海外の配信者", 100, title="Splatoon 3 ranked")
        self.assertNotContains(self.client.get("/"), "海外の配信者")

    def test_登録済みのチャンネルは二重に出ない(self):
        RegisteredChannel.objects.create(channel_id="UCa", channel_name="登録済み", channel_icon="https://example.com/a.png")
        self.add_stream("UCa", "ゲームページ側の名前", 100)
        self.assertNotContains(self.client.get("/"), "ゲームページ側の名前")

    def test_古いデータは出ない(self):
        stream = self.add_stream("UCa", "古い配信者", 100)
        GameLiveStream.objects.filter(pk=stream.pk).update(fetched_at=django_timezone.now() - timedelta(minutes=31))
        self.assertNotContains(self.client.get("/"), "古い配信者")

    def test_最大20件まで(self):
        for i in range(25):
            self.add_stream(f"UC{i}", f"配信者{i:02d}番", 100 + i)
        content = self.client.get("/").content.decode()
        self.assertEqual(sum(1 for i in range(25) if f"配信者{i:02d}番" in content), 20)

    def test_登録チャンネルと合わせて人数順に並ぶ(self):
        channel = RegisteredChannel.objects.create(channel_id="UCreg", channel_name="登録した配信者", channel_icon="https://example.com/a.png")
        ChannelStatus.objects.create(which_channel=channel, is_live=True, new_video_exist=False, viewer_count=50)
        self.add_stream("UCa", "ゲームページの配信者", 500)
        content = self.client.get("/").content.decode()
        self.assertLess(content.index("ゲームページの配信者"), content.index("登録した配信者"))


    def test_Twitchの配信は紫のカードで出る(self):
        self.add_stream("twitchuser", "Twitchの配信者", 50, platform="twitch")
        content = self.client.get("/").content.decode()
        self.assertIn("Twitchの配信者", content)
        self.assertIn("live-card twitch", content)
        self.assertIn("https://twitch.tv/twitchuser", content)

    def test_Twitchの配信はかながなくても出る(self):
        self.add_stream("twitchuser", "英語タイトルの配信者", 50, title="Splatoon 3 ranked", platform="twitch")
        self.assertContains(self.client.get("/"), "英語タイトルの配信者")

    def test_登録したTwitchの配信も紫になる(self):
        channel = RegisteredChannel.objects.create(
            channel_id="registered", channel_name="登録したTwitch", channel_icon="https://example.com/a.png", platform="twitch",
        )
        ChannelStatus.objects.create(which_channel=channel, is_live=True, new_video_exist=False, viewer_count=10)
        self.assertContains(self.client.get("/"), "live-card twitch")


class SplatoonOnlyTests(TestCase):
    def twitch_stream(self, game_id):
        resp = MagicMock()
        resp.json.return_value = {"data": [{
            "game_id": game_id, "viewer_count": 10, "title": "配信", "thumbnail_url": "https://example.com/{width}x{height}.jpg",
        }]}
        with patch("streams.management.commands.check_status.requests.get", return_value=resp):
            return get_twitch_stream("tw", "id", "token")

    def test_Twitchでスプラ以外なら配信していない扱いにする(self):
        self.assertFalse(self.twitch_stream("509658")["is_live"])

    def test_Twitchでスプラなら配信中にする(self):
        self.assertTrue(self.twitch_stream("1158884259")["is_live"])

    def stream(self, video_id):
        return {"platform": "youtube", "video_id": video_id, "title": "配信", "channel_id": "UC" + video_id, "channel_name": "A", "viewer_count": 10}

    def test_別の配信でスプラをしていれば配信中にする(self):
        channel = RegisteredChannel.objects.create(channel_id="UCreg", channel_name="登録", channel_icon="https://example.com/a.png")
        with patch("streams.management.commands.check_status.check_youtube_live", return_value=(False, None)):
            result = fetch_live_data(channel, "id", "token", {"UCreg": "splaaaaaaaa"})
        self.assertEqual(result["live_video_id"], "splaaaaaaaa")

    def test_スプラの配信がなければ配信していない(self):
        channel = RegisteredChannel.objects.create(channel_id="UCreg", channel_name="登録", channel_icon="https://example.com/a.png")
        with patch("streams.management.commands.check_status.check_youtube_live", return_value=(False, None)):
            result = fetch_live_data(channel, "id", "token", {})
        self.assertIsNone(result["live_video_id"])

    def test_ゲームページでスプラ以外の配信を外す(self):
        streams = [self.stream("splaaaaaaaa"), self.stream("zatsudanaaa")]
        with patch("streams.management.commands.collect_game_live.is_splatoon_stream", side_effect=lambda v: v == "splaaaaaaaa"):
            kept = keep_splatoon_streams(streams)
        self.assertEqual([s["video_id"] for s in kept], ["splaaaaaaaa"])

    def test_前回確かめた配信はもう一度見に行かない(self):
        channel = DiscoveredChannel.objects.create(channel_id="UCa", channel_name="A", last_seen_date=datetime(2026, 12, 20).date())
        GameLiveStream.objects.create(channel=channel, video_id="checkedaaaa", title="スプラ", viewer_count=10)
        with patch("streams.management.commands.collect_game_live.is_splatoon_stream", return_value=False) as check:
            kept = keep_splatoon_streams([self.stream("checkedaaaa")])
        self.assertEqual(len(kept), 1)
        check.assert_not_called()


class TwitchCollectTests(TestCase):
    def test_Twitchの配信を取り出せる(self):
        resp = MagicMock()
        resp.json.return_value = {"data": [{
            "id": "123456789012", "user_login": "samnig_hito", "user_name": "サム", "title": "サーモンラン", "viewer_count": 43,
        }]}
        with patch("streams.management.commands.collect_game_live.requests.get", return_value=resp):
            streams = fetch_twitch_streams({})
        self.assertEqual(streams[0]["platform"], "twitch")
        self.assertEqual(streams[0]["channel_id"], "samnig_hito")
        self.assertEqual(streams[0]["viewer_count"], 43)

    def test_Twitchの取得に失敗したらNoneを返す(self):
        with patch("streams.management.commands.collect_game_live.requests.get", side_effect=Exception("timeout")):
            self.assertIsNone(fetch_twitch_streams({}))

    def test_Twitchの配信者は日本語として記録する(self):
        stream = {"platform": "twitch", "video_id": "1", "title": "Splatoon 3", "channel_id": "tw", "channel_name": "T", "viewer_count": 5}
        record_sightings([stream], datetime(2026, 12, 11).date())
        channel = DiscoveredChannel.objects.get(channel_id="tw")
        self.assertEqual(channel.platform, "twitch")
        self.assertTrue(channel.has_japanese_title)

    def test_YouTubeとTwitchは別々に入れ替える(self):
        yt = DiscoveredChannel.objects.create(channel_id="UCa", channel_name="Y", last_seen_date=datetime(2026, 12, 11).date())
        GameLiveStream.objects.create(channel=yt, video_id="aaaaaaaaaaa", title="スプラ", viewer_count=10)
        tw = record_sightings([{"platform": "twitch", "video_id": "1", "title": "t", "channel_id": "tw", "channel_name": "T", "viewer_count": 5}], datetime(2026, 12, 11).date())
        save_streams("twitch", [{"platform": "twitch", "video_id": "1", "title": "t", "channel_id": "tw", "channel_name": "T", "viewer_count": 5}], tw)
        self.assertEqual(GameLiveStream.objects.count(), 2)


class CheckGameLiveTests(TestCase):
    def test_データがないと異常(self):
        self.assertIsNotNone(check_game_live())

    def test_Twitchのデータだけでは正常にならない(self):
        channel = DiscoveredChannel.objects.create(channel_id="tw", channel_name="T", platform="twitch", last_seen_date=datetime(2026, 12, 11).date())
        GameLiveStream.objects.create(channel=channel, video_id="1", title="t", viewer_count=10)
        self.assertIsNotNone(check_game_live())

    def test_新しいデータがあれば正常(self):
        channel = DiscoveredChannel.objects.create(channel_id="UCa", channel_name="A", last_seen_date=datetime(2026, 12, 10).date())
        GameLiveStream.objects.create(channel=channel, video_id="aaaaaaaaaaa", title="スプラ", viewer_count=10)
        self.assertIsNone(check_game_live())


class RecommendTests(TestCase):
    def _チャンネル(self, name, scores, **status):
        channel = RegisteredChannel.objects.create(
            channel_id=f"UC{name}", channel_name=name, channel_icon="https://example.com/icon.png",
        )
        axes = ["entertainment", "explanation", "skill", "unusual", "calmness"]
        ChannelProfile.objects.create(which_channel=channel, **dict(zip(axes, scores)))
        defaults = {"is_live": False}
        defaults.update(status)
        ChannelStatus.objects.create(which_channel=channel, **defaults)
        return channel

    def test_形がおかしいクリック履歴は捨てる(self):
        clicks = parse_clicks("5:live,abc:video,7:unknown,,9:short")
        self.assertEqual(clicks, [(5, "live"), (9, "short")])

    def test_特徴が同じなら類似度は1(self):
        self.assertEqual(similarity([0.5, 0.2], [0.5, 0.2]), 1)
        self.assertEqual(similarity([0, 0], [1, 1]), 0)

    def test_よくタップする形式ほど重くなる(self):
        weights = kind_weights([(1, "live"), (2, "live"), (3, "video")])
        self.assertGreater(weights["live"], weights["video"])
        self.assertGreater(weights["short"], 0)

    def test_クリック履歴がなければ何も返さない(self):
        self._チャンネル("A", [5] * 5, is_live=True, live_title="配信")
        self.assertEqual(recommend([]), [])

    def test_好みに近いチャンネルが上に来る(self):
        clicked = self._チャンネル("クリック済み", [9, 0, 5, 2, 0])
        near = self._チャンネル("近い", [8, 1, 5, 2, 1], new_video_exist=True, latest_video_id="near0000000")
        far = self._チャンネル("遠い", [1, 9, 9, 1, 9], new_video_exist=True, latest_video_id="far00000000")

        items = recommend([(clicked.id, "video")])
        names = [item["channel_name"] for item in items]
        self.assertLess(names.index("近い"), names.index("遠い"))

    def test_よくタップする形式が上に来る(self):
        clicked = self._チャンネル("クリック済み", [5] * 5)
        self._チャンネル("配信", [5] * 5, is_live=True, live_title="配信")
        self._チャンネル("動画", [5] * 5, new_video_exist=True, latest_video_id="video000000")

        items = recommend([(clicked.id, "live"), (clicked.id, "live")])
        self.assertEqual(items[0]["kind"], "live")

    def test_点数はレスポンスに含めない(self):
        clicked = self._チャンネル("クリック済み", [5] * 5, is_live=True, live_title="配信")
        item = recommend([(clicked.id, "live")])[0]
        self.assertNotIn("entertainment", item)
        self.assertNotIn("score", item)

    def test_AIの分類がないチャンネルは出さない(self):
        clicked = self._チャンネル("クリック済み", [5] * 5)
        twitch = RegisteredChannel.objects.create(
            channel_id="twitchuser", channel_name="Twitch", channel_icon="https://example.com/icon.png",
            platform="twitch",
        )
        ChannelStatus.objects.create(which_channel=twitch, is_live=True, live_title="配信")

        names = [item["channel_name"] for item in recommend([(clicked.id, "live")])]
        self.assertNotIn("Twitch", names)

    def test_おすすめAPIはJSONを返す(self):
        clicked = self._チャンネル("クリック済み", [5] * 5, is_live=True, live_title="配信")
        resp = self.client.get("/recommend/", {"clicks": f"{clicked.id}:live"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["items"][0]["channel_name"], "クリック済み")


class GachaTests(TestCase):
    def test_登録者数でレア度が決まる(self):
        self.assertEqual(rarity_of(0), "C")
        self.assertEqual(rarity_of(9_999), "C")
        self.assertEqual(rarity_of(10_000), "B")
        self.assertEqual(rarity_of(20_000), "A")
        self.assertEqual(rarity_of(50_000), "S")
        self.assertEqual(rarity_of(150_000), "S+")
        self.assertEqual(rarity_of(299_999), "S+")
        self.assertEqual(rarity_of(300_000), "X")

    def test_チャンネルがないときはNoneを返す(self):
        self.assertIsNone(draw())

    def test_いないレア度は出ない(self):
        GachaChannel.objects.create(
            channel_id="UCcxxxxxxxxxxxxxxxxxxx", channel_name="C実況者", channel_icon="https://example.com/a.png", subscriber_count=500,
        )
        for _ in range(30):
            channel, rarity = draw()
            self.assertEqual(rarity, "C")
            self.assertEqual(channel.channel_name, "C実況者")

    def test_トップページにガチャのボタンがある(self):
        response = self.client.get("/")
        self.assertContains(response, 'id="gachaOpen"')

    def test_ガチャを回すとチャンネルが返ってくる(self):
        GachaChannel.objects.create(
            channel_id="UCsxxxxxxxxxxxxxxxxxxx", channel_name="S実況者", channel_icon="https://example.com/a.png", subscriber_count=60_000,
        )
        response = self.client.get("/gacha/draw/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["channel_name"], "S実況者")
        self.assertEqual(response.json()["rarity"], "S")
        self.assertEqual(response.json()["subscriber_count"], 60_000)

    def test_チャンネルがないときは404(self):
        response = self.client.get("/gacha/draw/")
        self.assertEqual(response.status_code, 404)

    def test_ランクごとの人数を数える(self):
        GachaChannel.objects.create(channel_id="UCx", channel_name="X実況者", channel_icon="https://example.com/x.png", subscriber_count=300_000)
        GachaChannel.objects.create(channel_id="UCc", channel_name="C実況者", channel_icon="https://example.com/c.png", subscriber_count=500)
        totals = rank_totals()
        self.assertEqual(totals["X"], 1)
        self.assertEqual(totals["C"], 1)
        self.assertEqual(totals["S"], 0)

    def test_シェア用のページに結果の画像が出る(self):
        GachaChannel.objects.create(channel_id="UCs", channel_name="S実況者", channel_icon="https://example.com/s.png", subscriber_count=60_000)
        response = self.client.get("/gacha/share/UCs/")
        self.assertContains(response, 'content="https://splive-jp.com/gacha/card/UCs.png"')
        self.assertContains(response, "summary_large_image")
        self.assertContains(response, "S実況者")
        self.assertContains(response, "Sランク")

    def test_結果の画像を作れる(self):
        GachaChannel.objects.create(channel_id="UCimg", channel_name="絵文字🍮の実況者", channel_icon="https://example.com/i.png", subscriber_count=60_000)
        with patch("streams.gacha_card.requests.get", side_effect=Exception("offline")):
            response = self.client.get("/gacha/card/UCimg.png")
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG"))

    def test_いない実況者の画像は404(self):
        self.assertEqual(self.client.get("/gacha/card/UCnone.png").status_code, 404)

    def test_いない実況者のシェアページはガチャに飛ばす(self):
        response = self.client.get("/gacha/share/UCnone/")
        self.assertRedirects(response, "/?gacha", fetch_redirect_response=False)


class GachaCandidateTests(TestCase):
    def discover(self, channel_id, days, japanese=True, excluded=False, platform="youtube"):
        return DiscoveredChannel.objects.create(
            channel_id=channel_id, channel_name=channel_id, platform=platform, days_seen=days,
            has_japanese_title=japanese, excluded=excluded, last_seen_date=datetime(2026, 12, 11).date(),
        )

    def test_5日以上見つかった人が入る(self):
        self.discover("UCfive", 5)
        self.discover("UCfour", 4)
        candidates = gacha_candidates()
        self.assertIn("UCfive", candidates)
        self.assertNotIn("UCfour", candidates)

    def test_日本語でない人と除外した人は入らない(self):
        self.discover("UCenglish", 10, japanese=False)
        self.discover("UCexcluded", 10, excluded=True)
        candidates = gacha_candidates()
        self.assertNotIn("UCenglish", candidates)
        self.assertNotIn("UCexcluded", candidates)

    def test_自動で見つけた人は登録者100人未満なら入らない(self):
        fetched = [
            ("youtube", {"channel_id": "UCsmall", "subscriber_count": 99}),
            ("youtube", {"channel_id": "UCok", "subscriber_count": 100}),
        ]
        kept = keep_channels(fetched, set())
        self.assertEqual([c["channel_id"] for _, c in kept], ["UCok"])

    def test_登録したチャンネルは100人未満でも入る(self):
        fetched = [("youtube", {"channel_id": "UCreg", "subscriber_count": 50})]
        self.assertEqual(len(keep_channels(fetched, {"UCreg"})), 1)

    def test_ガチャだけに入れたチャンネルも入る(self):
        GachaExtraChannel.objects.create(channel_id="UCextra", memo="昔の実況者")
        self.assertEqual(gacha_candidates()["UCextra"], "youtube")

    def test_登録したチャンネルは日数に関係なく入る(self):
        RegisteredChannel.objects.create(channel_id="UCreg", channel_name="登録", channel_icon="https://example.com/a.png")
        RegisteredChannel.objects.create(channel_id="twitchreg", channel_name="登録T", channel_icon="https://example.com/a.png", platform="twitch")
        candidates = gacha_candidates()
        self.assertEqual(candidates["UCreg"], "youtube")
        self.assertEqual(candidates["twitchreg"], "twitch")

    def test_登録していても除外したら入らない(self):
        RegisteredChannel.objects.create(channel_id="UCreg", channel_name="登録", channel_icon="https://example.com/a.png")
        self.discover("UCreg", 1, excluded=True)
        self.assertNotIn("UCreg", gacha_candidates())

    def test_Twitchの人も入る(self):
        self.discover("twitchuser", 5, platform="twitch")
        self.assertEqual(gacha_candidates()["twitchuser"], "twitch")

    def test_ガチャの結果にプラットフォームが入る(self):
        GachaChannel.objects.create(
            channel_id="twitchuser", channel_name="T", channel_icon="https://example.com/a.png", platform="twitch", subscriber_count=100,
        )
        self.assertEqual(self.client.get("/gacha/draw/").json()["platform"], "twitch")
