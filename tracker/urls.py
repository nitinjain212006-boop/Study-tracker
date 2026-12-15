from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path('', views.landing_view, name='landing'),
    path('register/', views.register_view, name='register'),
    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='registration/login.html',
            redirect_authenticated_user=True,
        ),
        name='login',
    ),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

    # Core app pages
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('pomodoro/', views.pomodoro_view, name='pomodoro'),
    path('targets/', views.targets_view, name='targets'),
    path('history/', views.history_view, name='history'),
    path('community/', views.community_view, name='community'),
    path('friends/', views.friends_view, name='friends'),
    path('notifications/', views.notifications_view, name='notifications'),
    path('profile/', views.profile_view, name='profile'),
    path('settings/', views.settings_view, name='settings'),

    # Pomodoro & Task actions
    path('api/timer/status/', views.api_timer_status, name='api_timer_status'),
    path('api/timer/session/', views.api_log_session, name='api_log_session'),
    path('api/timer/settings/', views.api_timer_settings, name='api_timer_settings'),
    path('tasks/create/', views.task_create_view, name='task_create'),
    path('tasks/<int:task_id>/action/', views.task_action_view, name='task_action'),

    # Community actions
    path('community/<int:post_id>/encourage/', views.encourage_post_view, name='encourage_post'),
    path('community/<int:post_id>/comment/', views.comment_post_view, name='comment_post'),

    # Friends, Nudges & Notifications actions
    path('friends/request/<int:user_id>/', views.friend_request_view, name='friend_request'),
    path('friends/respond/<int:friendship_id>/', views.friend_respond_view, name='friend_respond'),
    path('friends/remove/<int:user_id>/', views.friend_remove_view, name='friend_remove'),
    path('friends/nudge/<int:user_id>/', views.send_nudge_view, name='send_nudge'),
    path('notifications/read/', views.notifications_mark_read_view, name='notifications_mark_read'),
]
