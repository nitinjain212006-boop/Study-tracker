from datetime import timedelta
from django.db.models import Q, Sum
from django.utils import timezone

from .models import Friendship, StudyGoal, StudyRoomMessage, StudySession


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
    """Return list of accepted friend data with YPT live status, running clock, and ranking."""
    friendships = Friendship.objects.filter(
        Q(from_user=user) | Q(to_user=user),
        status='accepted',
    ).select_related('from_user__profile', 'to_user__profile')

    friends = []
    now = timezone.now()
    today_start, _, _ = get_period_bounds(timezone.localtime(now))
    status_priority = {'studying': 0, 'break': 1, 'idle': 2, 'offline': 3}

    for f in friendships:
        friend_user = f.to_user if f.from_user_id == user.id else f.from_user
        profile = friend_user.profile
        today_mins = (
            StudySession.objects.filter(
                user=friend_user,
                session_type='focus',
                status='completed',
                completed_at__gte=today_start,
            ).aggregate(total=Sum('duration_minutes'))['total']
            or 0
        )
        live_status = profile.effective_live_status(now=now)
        current_study_seconds = 0
        if live_status == 'studying' and profile.study_started_at:
            current_study_seconds = max(0, int((now - profile.study_started_at).total_seconds()))

        daily_goal = profile.daily_goal_minutes or 120
        today_base_seconds = today_mins * 60
        today_total_seconds = today_base_seconds + current_study_seconds
        last_session = StudySession.objects.filter(user=friend_user, status='completed').first()
        friends.append({
            'user': friend_user,
            'profile': profile,
            'live_status': live_status,
            'current_study_seconds': current_study_seconds,
            'study_started_at_iso': (
                profile.study_started_at.isoformat()
                if profile.study_started_at and live_status in ('studying', 'break')
                else ''
            ),
            'today_minutes': today_mins,
            'today_base_seconds': today_base_seconds,
            'today_total_seconds': today_total_seconds,
            'daily_goal_minutes': daily_goal,
            'daily_pct': min(100, int((today_mins / daily_goal) * 100)),
            'last_session': last_session,
        })

    # YPT-style sort: Studying first, then On Break, Idle, Offline; within group by total study time today
    friends.sort(
        key=lambda item: (
            status_priority.get(item['live_status'], 3),
            -item['today_total_seconds'],
            item['user'].username.lower(),
        )
    )
    for idx, item in enumerate(friends, start=1):
        item['rank'] = idx
    return friends


def are_friends(user_a, user_b):
    """Return True when two users have an accepted Friendship."""
    if not user_a or not user_b or user_a.id == user_b.id:
        return False
    return Friendship.objects.filter(
        Q(from_user=user_a, to_user=user_b) | Q(from_user=user_b, to_user=user_a),
        status='accepted',
    ).exists()


def serialize_room_state(room, current_user, after_id=0):
    """Build a JSON-serializable snapshot of a StudyRoom's timers, members, and feed."""
    now = timezone.now()
    just_finished = room.sync_timer_if_finished(now=now)
    if just_finished:
        msg_text = (
            f'Focus round #{room.last_completed_round} finished!'
            if room.timer_mode == 'focus'
            else f'{room.get_timer_mode_display()} finished!'
        )
        StudyRoomMessage.objects.create(
            room=room,
            sender=None,
            message_type='system',
            content=msg_text,
        )
        # Clear studying/break flag for online members when a synced room timer finishes
        for m in room.members.select_related('user__profile'):
            prof = m.user.profile
            if prof.is_studying or prof.live_status != 'offline':
                prof.is_studying = False
                prof.live_status = 'offline'
                prof.study_started_at = None
                prof.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    remaining_seconds = room.get_remaining_seconds(now=now)
    total_seconds = room.duration_seconds_for_mode()

    members_qs = room.members.select_related('user__profile').all()
    today_start, _, _ = get_period_bounds(timezone.localtime(now))
    members_data = []
    current_member_logged_round = 0
    my_timer_payload = None
    for m in members_qs:
        m.sync_timer_if_finished(now=now)
        if m.user_id == current_user.id:
            current_member_logged_round = m.last_logged_round
            my_timer_payload = {
                'timer_mode': m.timer_mode,
                'timer_status': m.timer_status,
                'timer_seconds': m.get_timer_seconds(now=now),
                'total_seconds': m.duration_seconds_for_mode(),
                'focus_duration': m.focus_duration,
                'short_break_duration': m.short_break_duration,
                'long_break_duration': m.long_break_duration,
                'timer_started_at_iso': m.timer_started_at.isoformat() if m.timer_started_at else '',
                'elapsed_seconds_at_pause': m.elapsed_seconds_at_pause,
                'current_task': m.current_task,
            }

        today_mins = (
            StudySession.objects.filter(
                user=m.user,
                session_type='focus',
                status='completed',
                completed_at__gte=today_start,
            ).aggregate(total=Sum('duration_minutes'))['total']
            or 0
        )
        member_timer_secs = m.get_timer_seconds(now=now)
        prof = m.user.profile
        if m.timer_status == 'running':
            m_live_status = 'break' if m.timer_mode in ('short_break', 'long_break') else 'studying'
        elif room.timer_style == 'synced' and room.timer_status == 'running' and m.is_online(now=now):
            m_live_status = 'focus' if room.timer_mode == 'focus' else 'break'
            if m_live_status == 'focus':
                m_live_status = 'studying'
        else:
            m_live_status = prof.effective_live_status(now=now)

        members_data.append({
            'user_id': m.user_id,
            'username': m.user.username,
            'display_name': m.user.get_full_name() or m.user.username,
            'initials': prof.initials(),
            'is_host': m.user_id == room.host_id,
            'is_online': m.is_online(now=now),
            'live_status': m_live_status,
            'current_task': m.current_task,
            'today_minutes': today_mins,
            'member_timer_mode': m.timer_mode,
            'member_timer_status': m.timer_status,
            'member_timer_seconds': member_timer_secs,
            'member_timer_started_at': (
                m.timer_started_at.isoformat()
                if m.timer_status == 'running' and m.timer_started_at
                else ''
            ),
            'member_elapsed_at_pause': m.elapsed_seconds_at_pause,
        })

    # Studying first, then break, then online, then host
    priority = {'studying': 0, 'break': 1, 'idle': 2, 'offline': 3}
    members_data.sort(
        key=lambda item: (
            priority.get(item['live_status'], 3),
            not item['is_online'],
            not item['is_host'],
            item['display_name'].lower(),
        )
    )

    if after_id:
        msgs_qs = room.messages.select_related('sender').filter(id__gt=after_id)[:50]
    else:
        recent_ids = list(room.messages.order_by('-id').values_list('id', flat=True)[:40])
        msgs_qs = room.messages.select_related('sender').filter(id__in=recent_ids).order_by('id')

    messages_data = [
        {
            'id': msg.id,
            'message_type': msg.message_type,
            'sender_username': msg.sender.username if msg.sender else '',
            'sender_name': (msg.sender.get_full_name() or msg.sender.username) if msg.sender else 'System',
            'content': msg.content,
            'created_at': timezone.localtime(msg.created_at).strftime('%I:%M %p').lstrip('0'),
        }
        for msg in msgs_qs
    ]

    return {
        'ok': True,
        'room': {
            'code': room.code,
            'name': room.name,
            'subject': room.subject,
            'is_active': room.is_active,
            'timer_style': room.timer_style,
            'is_host': room.host_id == current_user.id,
            'host_username': room.host.username,
            'timer_mode': room.timer_mode,
            'timer_status': room.timer_status,
            'remaining_seconds': remaining_seconds,
            'total_seconds': total_seconds,
            'focus_duration': room.focus_duration,
            'short_break_duration': room.short_break_duration,
            'long_break_duration': room.long_break_duration,
            'round_number': room.round_number,
            'last_completed_round': room.last_completed_round,
            'needs_session_log': (
                room.timer_style == 'synced'
                and room.last_completed_round > 0
                and current_member_logged_round < room.last_completed_round
            ),
        },
        'my_timer': my_timer_payload,
        'members': members_data,
        'messages': messages_data,
    }
