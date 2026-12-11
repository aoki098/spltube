from django.contrib import admin
from .models import RegisteredChannel, DiscoveredChannel, GachaChannel, GachaExtraChannel

admin.site.register(RegisteredChannel)


@admin.register(DiscoveredChannel)
class DiscoveredChannelAdmin(admin.ModelAdmin):
    list_display = ("channel_name", "days_seen", "has_japanese_title", "excluded", "last_seen_date")
    list_editable = ("excluded",)
    list_filter = ("excluded", "has_japanese_title")
    search_fields = ("channel_name", "channel_id")
    ordering = ("-days_seen",)


admin.site.register(GachaChannel)


@admin.register(GachaExtraChannel)
class GachaExtraChannelAdmin(admin.ModelAdmin):
    list_display = ("memo", "channel_id", "platform")
