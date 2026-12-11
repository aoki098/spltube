from django.urls import path
from . import views

urlpatterns = [
    path('', views.channel_list, name='channel_list'),
    path('recommend/', views.recommend_list, name='recommend_list'),
    path('gacha/draw/', views.gacha_draw, name='gacha_draw'),
]
