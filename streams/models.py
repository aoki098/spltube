from django.db import models

class RegisteredChannel(models.Model):  # models「の中の」Modelという1つのクラスを継承
    channel_id = models.CharField(max_length=30,unique=True)
    channel_name = models.CharField(max_length=100)
    channel_icon = models.URLField()
    created_at = models.DateTimeField(auto_now_add=True)
    platform = models.CharField(max_length=10, choices=[("youtube", "YouTube"), ("twitch", "Twitch")], default="youtube")


class ChannelStatus(models.Model):
    which_channel = models.OneToOneField(RegisteredChannel, on_delete=models.CASCADE)
    is_live = models.BooleanField()
    new_video_exist = models.BooleanField(default=False)
    new_short_exist = models.BooleanField(default=False)
    latest_video_id = models.CharField(max_length=11, blank=True, default="")
    latest_video_title = models.CharField(max_length=200, blank=True, default="")
    latest_video_thumbnail = models.URLField(blank=True, default="")
    latest_video_view_count = models.IntegerField(default=0)
    latest_video_view_velocity = models.IntegerField(default=0)
    latest_short_id = models.CharField(max_length=11, blank=True, default="")
    latest_short_title = models.CharField(max_length=200, blank=True, default="")
    latest_short_thumbnail = models.URLField(blank=True, default="")
    latest_short_view_count = models.IntegerField(default=0)
    latest_short_view_velocity = models.IntegerField(default=0)
    live_title = models.CharField(max_length=200, blank=True, default="")
    live_thumbnail = models.URLField(blank=True, default="")
    viewer_count = models.IntegerField(default=0)
    checked_at = models.DateTimeField(auto_now=True)

class DiscoveredChannel(models.Model):
    channel_id = models.CharField(max_length=30, unique=True)
    channel_name = models.CharField(max_length=100)
    platform = models.CharField(max_length=10, choices=[("youtube", "YouTube"), ("twitch", "Twitch")], default="youtube")
    channel_icon = models.URLField(blank=True, default="")
    days_seen = models.IntegerField(default=1)
    last_seen_date = models.DateField()
    has_japanese_title = models.BooleanField(default=False)
    excluded = models.BooleanField(default=False)
    first_seen_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.channel_name


class GameLiveStream(models.Model):
    channel = models.ForeignKey(DiscoveredChannel, on_delete=models.CASCADE)
    video_id = models.CharField(max_length=30)
    title = models.CharField(max_length=200)
    viewer_count = models.IntegerField(default=0)
    fetched_at = models.DateTimeField(auto_now_add=True)


class ChannelProfile(models.Model):
    which_channel = models.OneToOneField(RegisteredChannel, on_delete=models.CASCADE)
    entertainment = models.PositiveSmallIntegerField()
    explanation = models.PositiveSmallIntegerField()
    skill = models.PositiveSmallIntegerField()
    unusual = models.PositiveSmallIntegerField()
    calmness = models.PositiveSmallIntegerField()
    reason = models.TextField(blank=True, default="")
    model_name = models.CharField(max_length=50, blank=True, default="")
    classified_at = models.DateTimeField(auto_now=True)


class GachaChannel(models.Model):
    channel_id = models.CharField(max_length=30, unique=True)
    channel_name = models.CharField(max_length=100)
    channel_icon = models.URLField()
    platform = models.CharField(max_length=10, choices=[("youtube", "YouTube"), ("twitch", "Twitch")], default="youtube")
    subscriber_count = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class GachaExtraChannel(models.Model):
    channel_id = models.CharField(max_length=30, unique=True)
    platform = models.CharField(max_length=10, choices=[("youtube", "YouTube"), ("twitch", "Twitch")], default="youtube")
    memo = models.CharField(max_length=100, blank=True, default="")

    def __str__(self):
        return self.memo or self.channel_id
