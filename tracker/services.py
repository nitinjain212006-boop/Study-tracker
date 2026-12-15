from datetime import timedelta
from django.db.models import Q, Sum
from django.utils import timezone

from .models import Friendship, StudyGoal, StudySession


def get_period_bounds(now=None):
    now = now or timezone.localtime()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=today_start.weekday())  # Monday
    month_start = today_start.replace(day=1)
    return today_start, week_start, month_start


def get_user_study_metrics(user):
    """Compute today, weekly, monthly, and 7-day breakdown metrics for a user."""
    now = timezone.localtime()
    today_start, week_start, month_start = get_period_bounds(now)

    completed_focus = StudySession.objects.filter(
        user=user, session_type='focus', status='completed'
    )

    today_minutes = (
        completed_focus.filter(completed_at__gte=today_start)
        .aggregate(total=Sum('duration_minutes'))['total']
        or 0
    )
    today_sessions_count = completed_focus.filter(completed_at__gte=today_start).count()

    week_minutes = (
        completed_focus.filter(completed_at__gte=week_start)
        .aggregate(total=Sum('duration_minutes'))['total']
        or 0
    )
    month_minutes = (
        completed_focus.filter(completed_at__gte=month_start)
        .aggregate(total=Sum('duration_minutes'))['total']
        or 0
    )

    weekly_goal, _ = StudyGoal.objects.get_or_create(
        user=user,
        period_type='weekly',
        defaults={'title': 'Weekly Focus Target', 'target_hours': 20.0},
    )
    monthly_goal, _ = StudyGoal.objects.get_or_create(
        user=user,
        period_type='monthly',
        defaults={'title': 'Monthly Focus Target', 'target_hours': 80.0},
    )

    week_hours = round(week_minutes / 60.0, 1)
    month_hours = round(month_minutes / 60.0, 1)

    weekly_pct = min(100, int((week_hours / weekly_goal.target_hours) * 100)) if weekly_goal.target_hours else 0
    monthly_pct = min(100, int((month_hours / monthly_goal.target_hours) * 100)) if monthly_goal.target_hours else 0

    # Last 7 days bar series
    daily_series = []
    max_day_min = 60
    raw_days = []
    for offset in range(6, -1, -1):
        day_start = today_start - timedelta(days=offset)
        day_end = day_start + timedelta(days=1)
        mins = (
            completed_focus.filter(completed_at__gte=day_start, completed_at__lt=day_end)
            .aggregate(total=Sum('duration_minutes'))['total']
            or 0
        )
        max_day_min = max(max_day_min, mins)
        raw_days.append((day_start.strftime('%a'), mins))

    for label, mins in raw_days:
        daily_series.append({
            'label': label,
            'minutes': mins,
            'hours': round(mins / 60.0, 1),
            'height_pct': int((mins / max_day_min) * 100) if max_day_min else 0,
        })

    return {
        'today_minutes': today_minutes,
        'today_hours_fmt': f'{today_minutes // 60}h {today_minutes % 60}m',
        'today_sessions_count': today_sessions_count,
        'week_minutes': week_minutes,
        'week_hours': week_hours,
        'weekly_goal': weekly_goal,
        'weekly_remaining_hours': round(max(0.0, weekly_goal.target_hours - week_hours), 1),
        'weekly_pct': weekly_pct,
        'month_minutes': month_minutes,
        'month_hours': month_hours,
        'monthly_goal': monthly_goal,
        'monthly_remaining_hours': round(max(0.0, monthly_goal.target_hours - month_hours), 1),
        'monthly_pct': monthly_pct,
        'daily_series': daily_series,
    }


def get_friends_for_user(user):
    """Return list of accepted friend User objects and their today's study minutes."""
    friendships = Friendship.objects.filter(
        Q(from_user=user) | Q(to_user=user),
        status='accepted',
    ).select_related('from_user__profile', 'to_user__profile')

    friends = []
    today_start, _, _ = get_period_bounds()
    for f in friendships:
        friend_user = f.to_user if f.from_user_id == user.id else f.from_user
        today_mins = (
            StudySession.objects.filter(
                user=friend_user,
                session_type='focus',
                status='completed',
                completed_at__gte=today_start,
            ).aggregate(total=Sum('duration_minutes'))['total']
            or 0
        )
        daily_goal = friend_user.profile.daily_goal_minutes or 120
        last_session = StudySession.objects.filter(user=friend_user, status='completed').first()
        friends.append({
            'user': friend_user,
            'profile': friend_user.profile,
            'today_minutes': today_mins,
            'daily_goal_minutes': daily_goal,
            'daily_pct': min(100, int((today_mins / daily_goal) * 100)),
            'last_session': last_session,
        })

    # Sort active studying friends first
    friends.sort(key=lambda item: (not item['profile'].is_studying, -item['today_minutes']))
    return friends
