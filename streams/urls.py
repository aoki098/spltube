from django.urls import path
from . import views

urlpatterns = [
    path('', views.channel_list, name='channel_list'),
    path('recommend/', views.recommend_list, name='recommend_list'),
    path('gacha/draw/', views.gacha_draw, name='gacha_draw'),
    path('gacha/share/<str:channel_id>/', views.gacha_share, name='gacha_share'),
    path('gacha/card/<str:channel_id>.png', views.gacha_card, name='gacha_card'),
]
