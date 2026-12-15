import json
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import (
    CommentForm,
    CommunityPostForm,
    ProfileUpdateForm,
    RegisterForm,
    SettingsForm,
    StudyRoomForm,
    TargetUpdateForm,
    TaskForm,
)
from .models import (
    Comment,
    CommunityPost,
    Friendship,
    Notification,
    StudyGoal,
    StudyRoom,
    StudyRoomInvite,
    StudyRoomMember,
    StudyRoomMessage,
    StudySession,
    Task,
)
from .services import (
    are_friends,
    get_friends_for_user,
    get_user_study_metrics,
    serialize_room_state,
)

PRESET_NUDGES = [
    'Come back to studying!',
    'Your study partner is waiting.',
    'Time to complete your daily goal!',
    "Don't break your streak!",
]


def landing_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'landing.html')


def register_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    next_url = request.POST.get('next') or request.GET.get('next', '')
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    user = form.save()
                    major = form.cleaned_data.get('major_or_goal', '').strip()
                    profile = user.profile
                    if major:
                        profile.major_or_goal = major
                    profile.last_active_at = timezone.now()
                    profile.save(update_fields=['major_or_goal', 'last_active_at'])
                    Notification.objects.create(
                        recipient=user,
                        notification_type='system',
                        message='Welcome to Study Tracker! Set your weekly target and start your first Focus session.',
                    )
            except IntegrityError:
                form.add_error(None, 'This username or email was just registered. Please sign in instead.')
            else:
                login(request, user)
                messages.success(request, 'Account created! Welcome to Study Tracker.')
                if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                    return redirect(next_url)
                return redirect('dashboard')
    else:
        form = RegisterForm()
    return render(request, 'registration/register.html', {'form': form, 'next': next_url})


@login_required
def dashboard_view(request):
    metrics = get_user_study_metrics(request.user)
    friends = get_friends_for_user(request.user)
    studying_friends = [f for f in friends if f['live_status'] == 'studying']
    recent_sessions = StudySession.objects.filter(user=request.user).select_related('task')[:5]
    recent_notifications = Notification.objects.filter(recipient=request.user)[:4]
    active_tasks = Task.objects.filter(user=request.user, is_completed=False)[:4]

    context = {
        'active_nav': 'dashboard',
        'metrics': metrics,
        'friends': friends[:5],
        'studying_friends': studying_friends,
        'recent_sessions': recent_sessions,
        'recent_notifications': recent_notifications,
        'active_tasks': active_tasks,
    }
    return render(request, 'tracker/dashboard.html', context)


@login_required
def pomodoro_view(request):
    profile = request.user.profile
    metrics = get_user_study_metrics(request.user)
    tasks = Task.objects.filter(user=request.user)
    sessions = StudySession.objects.filter(user=request.user).select_related('task')[:12]

    timer_config = {
        'focusDuration': profile.focus_duration,
        'shortBreakDuration': profile.short_break_duration,
        'longBreakDuration': profile.long_break_duration,
        'soundEnabled': profile.sound_enabled,
        'autoStartBreaks': profile.auto_start_breaks,
        'autoStartFocus': profile.auto_start_focus,
        'todaySessionsCount': metrics['today_sessions_count'],
        'todayMinutes': metrics['today_minutes'],
        'isStudying': profile.is_studying,
    }

    context = {
        'active_nav': 'pomodoro',
        'profile': profile,
        'metrics': metrics,
        'tasks': tasks,
        'sessions': sessions,
        'timer_config_json': json.dumps(timer_config),
        'task_form': TaskForm(),
    }
    return render(request, 'tracker/pomodoro.html', context)


@login_required
@require_POST
def api_timer_status(request):
    """Toggle user's live studying/break status when timer starts/pauses/stops."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    mode = str(payload.get('mode', 'focus')).strip()
    is_studying = bool(payload.get('is_studying', False))
    is_break = bool(payload.get('is_break', False)) or (
        bool(payload.get('is_active', False)) and mode in {'short_break', 'long_break'}
    )
    subject = str(payload.get('subject', '')).strip()[:120]
    profile = request.user.profile

    if is_studying:
        profile.is_studying = True
        profile.live_status = 'studying'
        profile.study_started_at = timezone.now()
        if subject:
            profile.current_subject = subject
    elif is_break:
        profile.is_studying = False
        profile.live_status = 'break'
        profile.study_started_at = timezone.now()
    else:
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        if not subject:
            profile.current_subject = ''

    profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'current_subject', 'last_active_at'])
    return JsonResponse({'ok': True, 'is_studying': profile.is_studying, 'live_status': profile.live_status})


@login_required
@require_POST
def api_log_session(request):
    """Log a completed or skipped Pomodoro/break session and update task & streak."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    session_type = payload.get('session_type', 'focus')
    status = payload.get('status', 'completed')
    duration_minutes = int(payload.get('duration_minutes', 25))
    task_id = payload.get('task_id')
    subject = str(payload.get('subject', '')).strip()[:120]

    if session_type not in {'focus', 'short_break', 'long_break'}:
        return JsonResponse({'error': 'Invalid session_type'}, status=400)
    if status not in {'completed', 'skipped'}:
        return JsonResponse({'error': 'Invalid status'}, status=400)
    duration_minutes = max(1, min(240, duration_minutes))

    task = None
    if task_id:
        task = Task.objects.filter(id=task_id, user=request.user).first()
        if task and not subject:
            subject = task.subject or task.title[:120]

    session = StudySession.objects.create(
        user=request.user,
        task=task,
        session_type=session_type,
        duration_minutes=duration_minutes,
        status=status,
        subject=subject,
    )

    profile = request.user.profile
    if session_type == 'focus' and status == 'completed':
        profile.record_study_day()
        if task:
            task.completed_pomodoros += 1
            task.save(update_fields=['completed_pomodoros'])

    profile.is_studying = False
    profile.live_status = 'offline'
    profile.study_started_at = None
    profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    metrics = get_user_study_metrics(request.user)
    return JsonResponse({
        'ok': True,
        'session': {
            'id': session.id,
            'session_type': session.get_session_type_display(),
            'duration_minutes': session.duration_minutes,
            'status': session.get_status_display(),
            'completed_at': timezone.localtime(session.completed_at).strftime('%b %d, %I:%M %p'),
            'subject': session.subject,
        },
        'today_minutes': metrics['today_minutes'],
        'today_hours_fmt': metrics['today_hours_fmt'],
        'today_sessions_count': metrics['today_sessions_count'],
        'weekly_pct': metrics['weekly_pct'],
        'week_hours': metrics['week_hours'],
        'current_streak': profile.current_streak,
    })


@login_required
@require_POST
def api_timer_settings(request):
    """Save Pomodoro timer settings directly from the Timer Settings modal."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    profile = request.user.profile
    try:
        focus = max(1, min(120, int(payload.get('focus_duration', profile.focus_duration))))
        short_b = max(1, min(45, int(payload.get('short_break_duration', profile.short_break_duration))))
        long_b = max(1, min(60, int(payload.get('long_break_duration', profile.long_break_duration))))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Durations must be numbers.'}, status=400)

    profile.focus_duration = focus
    profile.short_break_duration = short_b
    profile.long_break_duration = long_b
    profile.sound_enabled = bool(payload.get('sound_enabled', profile.sound_enabled))
    profile.auto_start_breaks = bool(payload.get('auto_start_breaks', profile.auto_start_breaks))
    profile.auto_start_focus = bool(payload.get('auto_start_focus', profile.auto_start_focus))
    profile.save()

    return JsonResponse({
        'ok': True,
        'focusDuration': profile.focus_duration,
        'shortBreakDuration': profile.short_break_duration,
        'longBreakDuration': profile.long_break_duration,
        'soundEnabled': profile.sound_enabled,
        'autoStartBreaks': profile.auto_start_breaks,
        'autoStartFocus': profile.auto_start_focus,
    })


@login_required
@require_POST
def task_create_view(request):
    form = TaskForm(request.POST)
    if form.is_valid():
        task = form.save(commit=False)
        task.user = request.user
        # Auto-select if it's the first active task
        if not Task.objects.filter(user=request.user, is_completed=False, is_selected=True).exists():
            task.is_selected = True
        task.save()
        messages.success(request, f'Task "{task.title}" added.')
    else:
        messages.error(request, 'Please provide a valid task title and estimate.')
    return redirect('pomodoro')


@login_required
@require_POST
def task_action_view(request, task_id):
    task = get_object_or_404(Task, id=task_id, user=request.user)
    action = request.POST.get('action')
    if action == 'select':
        Task.objects.filter(user=request.user).update(is_selected=False)
        task.is_selected = True
        task.save(update_fields=['is_selected'])
    elif action == 'toggle_complete':
        task.is_completed = not task.is_completed
        task.completed_at = timezone.now() if task.is_completed else None
        if task.is_completed:
            task.is_selected = False
        task.save(update_fields=['is_completed', 'completed_at', 'is_selected'])
    elif action == 'edit':
        title = request.POST.get('title', '').strip()
        subject = request.POST.get('subject', '').strip()
        try:
            est = max(1, min(20, int(request.POST.get('estimated_pomodoros', task.estimated_pomodoros))))
        except ValueError:
            est = task.estimated_pomodoros
        if title:
            task.title = title[:200]
            task.subject = subject[:100]
            task.estimated_pomodoros = est
            task.save(update_fields=['title', 'subject', 'estimated_pomodoros'])
            messages.success(request, 'Task updated.')
    elif action == 'delete':
        task.delete()
        messages.success(request, 'Task deleted.')
    return redirect('pomodoro')


@login_required
def targets_view(request):
    metrics = get_user_study_metrics(request.user)
    if request.method == 'POST':
        form = TargetUpdateForm(request.POST)
        if form.is_valid():
            StudyGoal.objects.update_or_create(
                user=request.user,
                period_type='weekly',
                defaults={
                    'title': 'Weekly Focus Target',
                    'target_hours': form.cleaned_data['weekly_target_hours'],
                },
            )
            StudyGoal.objects.update_or_create(
                user=request.user,
                period_type='monthly',
                defaults={
                    'title': 'Monthly Focus Target',
                    'target_hours': form.cleaned_data['monthly_target_hours'],
                },
            )
            messages.success(request, 'Study targets updated.')
            return redirect('targets')
    else:
        form = TargetUpdateForm(
            initial={
                'weekly_target_hours': metrics['weekly_goal'].target_hours,
                'monthly_target_hours': metrics['monthly_goal'].target_hours,
            }
        )
    return render(
        request,
        'tracker/targets.html',
        {'active_nav': 'targets', 'metrics': metrics, 'form': form},
    )


@login_required
def history_view(request):
    session_filter = request.GET.get('type', 'all')
    sessions = StudySession.objects.filter(user=request.user).select_related('task')
    if session_filter in {'focus', 'short_break', 'long_break'}:
        sessions = sessions.filter(session_type=session_filter)
    metrics = get_user_study_metrics(request.user)
    return render(
        request,
        'tracker/history.html',
        {
            'active_nav': 'history',
            'sessions': sessions[:60],
            'session_filter': session_filter,
            'metrics': metrics,
        },
    )


@login_required
def community_view(request):
    if request.method == 'POST':
        form = CommunityPostForm(request.POST)
        if form.is_valid():
            post = form.save(commit=False)
            post.author = request.user
            post.save()
            messages.success(request, 'Study update posted to the community.')
            return redirect('community')
    else:
        form = CommunityPostForm()

    posts = (
        CommunityPost.objects.select_related('author__profile')
        .prefetch_related('comments__author__profile', 'encouragements')
        .all()[:40]
    )
    return render(
        request,
        'tracker/community.html',
        {
            'active_nav': 'community',
            'form': form,
            'comment_form': CommentForm(),
            'posts': posts,
        },
    )


@login_required
@require_POST
def encourage_post_view(request, post_id):
    post = get_object_or_404(CommunityPost, id=post_id)
    if post.encouragements.filter(id=request.user.id).exists():
        post.encouragements.remove(request.user)
    else:
        post.encouragements.add(request.user)
        if post.author_id != request.user.id:
            Notification.objects.create(
                recipient=post.author,
                sender=request.user,
                notification_type='encourage',
                message=f'{request.user.get_full_name() or request.user.username} encouraged your study update!',
            )
    return redirect('community')


@login_required
@require_POST
def comment_post_view(request, post_id):
    post = get_object_or_404(CommunityPost, id=post_id)
    form = CommentForm(request.POST)
    if form.is_valid():
        comment = form.save(commit=False)
        comment.post = post
        comment.author = request.user
        comment.save()
        if post.author_id != request.user.id:
            Notification.objects.create(
                recipient=post.author,
                sender=request.user,
                notification_type='comment',
                message=f'{request.user.get_full_name() or request.user.username} commented on your post.',
            )
        messages.success(request, 'Comment added.')
    return redirect('community')


@login_required
def friends_view(request):
    query = request.GET.get('q', '').strip()
    friends = get_friends_for_user(request.user)
    friend_ids = {f['user'].id for f in friends}

    incoming_requests = Friendship.objects.filter(
        to_user=request.user, status='pending'
    ).select_related('from_user__profile')

    outgoing_requests = Friendship.objects.filter(
        from_user=request.user, status='pending'
    ).select_related('to_user__profile')

    outgoing_ids = {req.to_user_id for req in outgoing_requests}
    incoming_ids = {req.from_user_id for req in incoming_requests}

    excluded_ids = friend_ids | outgoing_ids | incoming_ids | {request.user.id}
    all_discover_qs = (
        User.objects.exclude(id__in=excluded_ids)
        .select_related('profile')
        .order_by('-profile__last_active_at', '-last_login', '-date_joined')
    )
    discover_total_count = all_discover_qs.count()
    suggestions = all_discover_qs
    if query:
        suggestions = suggestions.filter(
            Q(username__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(profile__major_or_goal__icontains=query)
        )

    studying_count = sum(1 for f in friends if f['live_status'] == 'studying')
    invite_url = request.build_absolute_uri(reverse('friend_connect', args=[request.user.username]))

    return render(
        request,
        'tracker/friends.html',
        {
            'active_nav': 'friends',
            'friends': friends,
            'studying_count': studying_count,
            'incoming_requests': incoming_requests,
            'outgoing_requests': outgoing_requests,
            'suggestions': list(suggestions),
            'discover_total_count': discover_total_count,
            'query': query,
            'preset_nudges': PRESET_NUDGES,
            'invite_url': invite_url,
        },
    )


@login_required
@require_POST
def friend_request_view(request, user_id):
    target = get_object_or_404(User, id=user_id)
    if target.id == request.user.id:
        return redirect('friends')

    existing = Friendship.objects.filter(
        Q(from_user=request.user, to_user=target) | Q(from_user=target, to_user=request.user)
    ).first()
    if not existing:
        Friendship.objects.create(from_user=request.user, to_user=target, status='pending')
        Notification.objects.create(
            recipient=target,
            sender=request.user,
            notification_type='friend_request',
            message=f'{request.user.get_full_name() or request.user.username} sent you a friend request.',
            target_url=reverse('friends'),
        )
        messages.success(request, f'Friend request sent to @{target.username}.')
    elif existing.status == 'pending' and existing.from_user_id == target.id:
        existing.status = 'accepted'
        existing.save(update_fields=['status'])
        Notification.objects.create(
            recipient=target,
            sender=request.user,
            notification_type='friend_accept',
            message=f'{request.user.get_full_name() or request.user.username} accepted your friend request!',
            target_url=reverse('friends'),
        )
        messages.success(request, f'You are now friends with @{target.username}.')
    elif existing.status == 'pending':
        messages.info(request, f'Friend request to @{target.username} is already pending.')
    else:
        messages.info(request, f'You are already friends with @{target.username}.')
    return redirect('friends')


@login_required
@require_POST
def friend_respond_view(request, friendship_id):
    friendship = get_object_or_404(Friendship, id=friendship_id, to_user=request.user, status='pending')
    decision = request.POST.get('decision')
    if decision == 'accept':
        friendship.status = 'accepted'
        friendship.save(update_fields=['status'])
        Notification.objects.create(
            recipient=friendship.from_user,
            sender=request.user,
            notification_type='friend_accept',
            message=f'{request.user.get_full_name() or request.user.username} accepted your friend request!',
            target_url=reverse('friends'),
        )
        messages.success(request, f'You are now friends with @{friendship.from_user.username}.')
    elif decision == 'decline':
        friendship.delete()
        messages.info(request, 'Friend request declined.')
    return redirect('friends')


@login_required
@require_POST
def friend_cancel_view(request, friendship_id):
    friendship = get_object_or_404(Friendship, id=friendship_id, from_user=request.user, status='pending')
    target_username = friendship.to_user.username
    friendship.delete()
    messages.info(request, f'Cancelled friend request to @{target_username}.')
    return redirect('friends')


@login_required
def friend_connect_view(request, username):
    target = get_object_or_404(User, username=username)
    if target.id == request.user.id:
        messages.info(request, 'Share this invite link with your friends so they can connect with you.')
        return redirect('friends')

    existing = Friendship.objects.filter(
        Q(from_user=request.user, to_user=target) | Q(from_user=target, to_user=request.user)
    ).first()

    if request.method == 'POST':
        if not existing:
            Friendship.objects.create(from_user=request.user, to_user=target, status='pending')
            Notification.objects.create(
                recipient=target,
                sender=request.user,
                notification_type='friend_request',
                message=f'{request.user.get_full_name() or request.user.username} sent you a friend request.',
                target_url=reverse('friends'),
            )
            messages.success(request, f'Friend request sent to @{target.username}.')
        elif existing.status == 'pending' and existing.from_user_id == target.id:
            existing.status = 'accepted'
            existing.save(update_fields=['status'])
            Notification.objects.create(
                recipient=target,
                sender=request.user,
                notification_type='friend_accept',
                message=f'{request.user.get_full_name() or request.user.username} accepted your friend request!',
                target_url=reverse('friends'),
            )
            messages.success(request, f'You are now friends with @{target.username}!')
        return redirect('friends')

    if existing and existing.status == 'accepted':
        messages.info(request, f'You are already friends with @{target.username}.')
        return redirect('friends')

    return render(
        request,
        'tracker/friend_connect.html',
        {
            'active_nav': 'friends',
            'target': target,
            'existing': existing,
        },
    )


@login_required
@require_POST
def friend_remove_view(request, user_id):
    Friendship.objects.filter(
        Q(from_user=request.user, to_user_id=user_id) | Q(from_user_id=user_id, to_user=request.user),
        status='accepted',
    ).delete()
    messages.info(request, 'Friend removed.')
    return redirect('friends')


@login_required
@require_POST
def send_nudge_view(request, user_id):
    target = get_object_or_404(User, id=user_id)
    wants_json = request.headers.get('Accept', '').startswith('application/json') or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not are_friends(request.user, target):
        if wants_json:
            return JsonResponse({'ok': False, 'error': 'You can only nudge accepted friends.'}, status=403)
        messages.error(request, 'You can only nudge accepted friends.')
        return redirect('friends')

    custom_msg = request.POST.get('message', '').strip()
    nudge_text = custom_msg if custom_msg else PRESET_NUDGES[0]
    sender_name = request.user.get_full_name() or request.user.username
    Notification.objects.create(
        recipient=target,
        sender=request.user,
        notification_type='nudge',
        message=f'{sender_name} nudged you: "{nudge_text[:180]}"',
        target_url=reverse('friends'),
    )
    if wants_json:
        return JsonResponse({'ok': True, 'message': f'Sent to @{target.username}!'})
    messages.success(request, f'Nudge sent to @{target.username}!')
    next_url = request.POST.get('next') or 'friends'
    return redirect(next_url)


@login_required
def api_live_summary(request):
    """Lightweight global polling endpoint for unread notifications & live alerts."""
    unread_qs = Notification.objects.filter(recipient=request.user, is_read=False)
    unread_count = unread_qs.count()
    latest = unread_qs.select_related('sender').first()
    pending_friend_requests = Friendship.objects.filter(to_user=request.user, status='pending').count()
    pending_room_invites = StudyRoomInvite.objects.filter(
        recipient=request.user, status='pending', room__is_active=True
    ).count()

    latest_payload = None
    if latest:
        latest_payload = {
            'id': latest.id,
            'type': latest.notification_type,
            'type_label': latest.get_notification_type_display(),
            'message': latest.message,
            'target_url': latest.target_url or reverse('notifications'),
        }

    return JsonResponse({
        'ok': True,
        'unread_notifications_count': unread_count,
        'pending_friend_requests_count': pending_friend_requests,
        'pending_room_invites_count': pending_room_invites,
        'latest_notification': latest_payload,
    })


@login_required
def api_friends_live(request):
    """Live YPT snapshot of friends' studying/break status, running clock, and discovery count."""
    friends = get_friends_for_user(request.user)
    friend_ids = {f['user'].id for f in friends}
    incoming_qs = Friendship.objects.filter(to_user=request.user, status='pending')
    outgoing_qs = Friendship.objects.filter(from_user=request.user, status='pending')
    incoming_count = incoming_qs.count()
    outgoing_count = outgoing_qs.count()
    excluded_ids = (
        friend_ids
        | set(outgoing_qs.values_list('to_user_id', flat=True))
        | set(incoming_qs.values_list('from_user_id', flat=True))
        | {request.user.id}
    )
    discover_count = User.objects.exclude(id__in=excluded_ids).count()

    return JsonResponse({
        'ok': True,
        'incoming_count': incoming_count,
        'outgoing_count': outgoing_count,
        'discover_count': discover_count,
        'friends': [
            {
                'user_id': f['user'].id,
                'rank': f['rank'],
                'live_status': f['live_status'],
                'is_studying': f['live_status'] == 'studying',
                'study_started_at': f['study_started_at_iso'],
                'current_study_minutes': max(1, f['current_study_seconds'] // 60) if f['live_status'] == 'studying' else 0,
                'current_study_seconds': f['current_study_seconds'],
                'current_subject': f['profile'].current_subject,
                'today_minutes': f['today_minutes'],
                'today_base_seconds': f['today_base_seconds'],
                'daily_goal_minutes': f['daily_goal_minutes'],
                'daily_pct': f['daily_pct'],
                'current_streak': f['profile'].current_streak,
            }
            for f in friends
        ],
    })


# ---------------------------------------------------------------------------
# Shared Study Rooms ("Study With Friends")
# ---------------------------------------------------------------------------

def _get_or_create_room_member(room, user):
    profile = user.profile
    member, created = StudyRoomMember.objects.get_or_create(
        room=room,
        user=user,
        defaults={
            'last_seen_at': timezone.now(),
            'focus_duration': profile.focus_duration,
            'short_break_duration': profile.short_break_duration,
            'long_break_duration': profile.long_break_duration,
            'remaining_seconds_at_pause': profile.focus_duration * 60,
        },
    )
    return member, created


@login_required
def rooms_view(request):
    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        if action == 'join':
            code = request.POST.get('code', '').strip().upper()
            room = StudyRoom.objects.filter(code=code, is_active=True).first()
            if not room:
                messages.error(request, f'No active study room found with code "{code}".')
                return redirect('rooms')
            _, created = _get_or_create_room_member(room, request.user)
            if created:
                StudyRoomMessage.objects.create(
                    room=room,
                    sender=request.user,
                    message_type='system',
                    content=f'{request.user.get_full_name() or request.user.username} joined the room.',
                )
            return redirect('room_detail', code=room.code)

        form = StudyRoomForm(request.POST)
        if form.is_valid():
            room = form.save(commit=False)
            room.host = request.user
            room.timer_style = form.cleaned_data.get('timer_style') or 'synced'
            room.remaining_seconds_at_pause = room.focus_duration * 60
            room.save()
            _get_or_create_room_member(room, request.user)
            StudyRoomMessage.objects.create(
                room=room,
                sender=request.user,
                message_type='system',
                content=f'{request.user.get_full_name() or request.user.username} opened the study room.',
            )
            messages.success(request, f'Study room "{room.name}" created!')
            return redirect('room_detail', code=room.code)
    else:
        profile = request.user.profile
        form = StudyRoomForm(
            initial={
                'timer_style': 'individual',
                'focus_duration': profile.focus_duration,
                'short_break_duration': profile.short_break_duration,
                'long_break_duration': profile.long_break_duration,
            }
        )

    pending_invites = StudyRoomInvite.objects.filter(
        recipient=request.user,
        status='pending',
        room__is_active=True,
    ).select_related('room__host__profile', 'sender__profile')

    my_rooms = (
        StudyRoom.objects.filter(is_active=True, members__user=request.user)
        .select_related('host__profile')
        .prefetch_related('members__user__profile')
        .distinct()
    )

    friend_users = [f['user'] for f in get_friends_for_user(request.user)]
    friend_rooms = (
        StudyRoom.objects.filter(is_active=True, members__user__in=friend_users)
        .exclude(members__user=request.user)
        .select_related('host__profile')
        .prefetch_related('members__user__profile')
        .distinct()
    )

    return render(
        request,
        'tracker/rooms.html',
        {
            'active_nav': 'rooms',
            'form': form,
            'pending_invites': pending_invites,
            'my_rooms': my_rooms,
            'friend_rooms': friend_rooms,
        },
    )


@login_required
@require_POST
def room_respond_invite_view(request, invite_id):
    invite = get_object_or_404(
        StudyRoomInvite,
        id=invite_id,
        recipient=request.user,
        status='pending',
    )
    decision = request.POST.get('decision')
    if decision == 'accept' and invite.room.is_active:
        invite.status = 'accepted'
        invite.save(update_fields=['status'])
        _, created = _get_or_create_room_member(invite.room, request.user)
        if created:
            StudyRoomMessage.objects.create(
                room=invite.room,
                sender=request.user,
                message_type='system',
                content=f'{request.user.get_full_name() or request.user.username} joined via invite.',
            )
        return redirect('room_detail', code=invite.room.code)

    invite.status = 'declined'
    invite.save(update_fields=['status'])
    messages.info(request, 'Room invite declined.')
    return redirect('rooms')


@login_required
def room_detail_view(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    member, created = _get_or_create_room_member(room, request.user)
    if not created:
        member.last_seen_at = timezone.now()
        member.save(update_fields=['last_seen_at'])
    else:
        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content=f'{request.user.get_full_name() or request.user.username} joined the room.',
        )

    # Auto-accept any pending invite to this room when user opens it
    StudyRoomInvite.objects.filter(
        room=room, recipient=request.user, status='pending'
    ).update(status='accepted')

    friends = get_friends_for_user(request.user)
    initial_state = serialize_room_state(room, request.user, after_id=0)
    room_share_url = request.build_absolute_uri(reverse('room_detail', args=[room.code]))

    return render(
        request,
        'tracker/room_detail.html',
        {
            'active_nav': 'rooms',
            'room': room,
            'member': member,
            'friends': friends,
            'room_share_url': room_share_url,
            'initial_state_json': json.dumps(initial_state),
        },
    )


@login_required
def api_room_state(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper())
    if not room.is_active:
        return JsonResponse({'ok': False, 'closed': True, 'room_name': room.name})

    member, _ = _get_or_create_room_member(room, request.user)
    member.last_seen_at = timezone.now()
    member.save(update_fields=['last_seen_at'])

    try:
        after_id = max(0, int(request.GET.get('after_id', 0)))
    except ValueError:
        after_id = 0

    return JsonResponse(serialize_room_state(room, request.user, after_id=after_id))


@login_required
@require_POST
def api_room_timer(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    if room.host_id != request.user.id:
        return JsonResponse({'error': 'Only the room host can control the shared timer.'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    action = payload.get('action')
    now = timezone.now()

    if action == 'start':
        if room.timer_status == 'idle':
            if room.timer_mode == 'focus' and room.last_completed_round == room.round_number:
                room.round_number += 1
            room.remaining_seconds_at_pause = room.duration_seconds_for_mode()
        room.timer_status = 'running'
        room.timer_started_at = now
        room.save(update_fields=['round_number', 'remaining_seconds_at_pause', 'timer_status', 'timer_started_at'])

        is_focus = room.timer_mode == 'focus'
        for m in room.members.select_related('user__profile'):
            if m.is_online(now=now) or m.user_id == request.user.id:
                prof = m.user.profile
                prof.is_studying = is_focus
                prof.live_status = 'studying' if is_focus else 'break'
                prof.study_started_at = now
                if is_focus:
                    prof.current_subject = (m.current_task or room.subject or room.name)[:120]
                prof.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'current_subject', 'last_active_at'])

        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content=f'Started {room.get_timer_mode_display()} timer.',
        )

    elif action == 'pause':
        remaining = room.get_remaining_seconds(now=now)
        room.timer_status = 'paused'
        room.timer_started_at = None
        room.remaining_seconds_at_pause = remaining
        room.save(update_fields=['timer_status', 'timer_started_at', 'remaining_seconds_at_pause'])
        for m in room.members.select_related('user__profile'):
            if m.user.profile.is_studying or m.user.profile.live_status != 'offline':
                m.user.profile.is_studying = False
                m.user.profile.live_status = 'offline'
                m.user.profile.study_started_at = None
                m.user.profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])
        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content='Paused the timer.',
        )

    elif action == 'reset':
        room.timer_status = 'idle'
        room.timer_started_at = None
        room.remaining_seconds_at_pause = room.duration_seconds_for_mode()
        room.save(update_fields=['timer_status', 'timer_started_at', 'remaining_seconds_at_pause'])
        for m in room.members.select_related('user__profile'):
            if m.user.profile.is_studying or m.user.profile.live_status != 'offline':
                m.user.profile.is_studying = False
                m.user.profile.live_status = 'offline'
                m.user.profile.study_started_at = None
                m.user.profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])
        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content='Reset the timer.',
        )

    elif action == 'switch_mode':
        mode = payload.get('mode', 'focus')
        if mode not in {'focus', 'short_break', 'long_break'}:
            return JsonResponse({'error': 'Invalid mode'}, status=400)
        room.timer_mode = mode
        room.timer_status = 'idle'
        room.timer_started_at = None
        room.remaining_seconds_at_pause = room.duration_seconds_for_mode(mode)
        room.save(update_fields=['timer_mode', 'timer_status', 'timer_started_at', 'remaining_seconds_at_pause'])
        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content=f'Switched mode to {room.get_timer_mode_display()}.',
        )
    else:
        return JsonResponse({'error': 'Invalid action'}, status=400)

    return JsonResponse(serialize_room_state(room, request.user))


@login_required
@require_POST
def api_room_member_timer(request, code):
    """Independent YPT-style personal timer controls for any member inside a StudyRoom."""
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    member, _ = _get_or_create_room_member(room, request.user)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    action = payload.get('action')
    now = timezone.now()
    profile = request.user.profile
    member.last_seen_at = now

    if action == 'start':
        if member.timer_status == 'idle':
            if member.timer_mode == 'stopwatch':
                member.elapsed_seconds_at_pause = 0
            else:
                member.remaining_seconds_at_pause = member.duration_seconds_for_mode()
        member.timer_status = 'running'
        member.timer_started_at = now
        member.save(
            update_fields=[
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
                'elapsed_seconds_at_pause',
                'last_seen_at',
            ]
        )

        is_focus = member.timer_mode in {'focus', 'stopwatch'}
        profile.is_studying = is_focus
        profile.live_status = 'studying' if is_focus else 'break'
        profile.study_started_at = now
        if is_focus:
            profile.current_subject = (member.current_task or room.subject or room.name)[:120]
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'current_subject', 'last_active_at'])

    elif action == 'pause':
        secs = member.get_timer_seconds(now=now)
        member.timer_status = 'paused'
        member.timer_started_at = None
        if member.timer_mode == 'stopwatch':
            member.elapsed_seconds_at_pause = secs
        else:
            member.remaining_seconds_at_pause = secs
        member.save(
            update_fields=[
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
                'elapsed_seconds_at_pause',
                'last_seen_at',
            ]
        )
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    elif action == 'reset':
        member.timer_status = 'idle'
        member.timer_started_at = None
        member.elapsed_seconds_at_pause = 0
        member.remaining_seconds_at_pause = member.duration_seconds_for_mode()
        member.save(
            update_fields=[
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
                'elapsed_seconds_at_pause',
                'last_seen_at',
            ]
        )
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    elif action == 'switch_mode':
        mode = payload.get('mode', 'focus')
        if mode not in {'focus', 'short_break', 'long_break', 'stopwatch'}:
            return JsonResponse({'error': 'Invalid mode'}, status=400)
        member.timer_mode = mode
        member.timer_status = 'idle'
        member.timer_started_at = None
        member.elapsed_seconds_at_pause = 0
        member.remaining_seconds_at_pause = member.duration_seconds_for_mode(mode)
        member.save(
            update_fields=[
                'timer_mode',
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
                'elapsed_seconds_at_pause',
                'last_seen_at',
            ]
        )
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    elif action == 'complete':
        secs = member.get_timer_seconds(now=now)
        logged = False
        if member.timer_mode == 'stopwatch':
            if secs >= 10:
                mins = max(1, round(secs / 60))
                subject = (member.current_task or room.subject or room.name)[:120]
                StudySession.objects.create(
                    user=request.user,
                    session_type='focus',
                    duration_minutes=mins,
                    status='completed',
                    subject=subject,
                )
                profile.record_study_day()
                logged = True
        elif member.timer_mode == 'focus':
            planned = member.duration_seconds_for_mode('focus')
            elapsed = max(0, planned - secs) if member.timer_status != 'idle' else planned
            if elapsed >= 10 or secs == 0:
                mins = max(1, round(elapsed / 60)) if secs > 0 else member.focus_duration
                subject = (member.current_task or room.subject or room.name)[:120]
                StudySession.objects.create(
                    user=request.user,
                    session_type='focus',
                    duration_minutes=mins,
                    status='completed',
                    subject=subject,
                )
                profile.record_study_day()
                logged = True
        else:
            planned = member.duration_seconds_for_mode(member.timer_mode)
            if secs == 0 or (planned - secs) >= 10:
                StudySession.objects.create(
                    user=request.user,
                    session_type=member.timer_mode,
                    duration_minutes=member.duration_minutes_for_mode(member.timer_mode),
                    status='completed',
                    subject=(member.current_task or room.subject or room.name)[:120],
                )
                logged = True

        member.timer_status = 'idle'
        member.timer_started_at = None
        member.elapsed_seconds_at_pause = 0
        member.remaining_seconds_at_pause = member.duration_seconds_for_mode()
        member.save(
            update_fields=[
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
                'elapsed_seconds_at_pause',
                'last_seen_at',
            ]
        )
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

        state = serialize_room_state(room, request.user)
        state['logged'] = logged
        return JsonResponse(state)
    else:
        return JsonResponse({'error': 'Invalid action'}, status=400)

    return JsonResponse(serialize_room_state(room, request.user))


@login_required
@require_POST
def api_room_task(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    member = get_object_or_404(StudyRoomMember, room=room, user=request.user)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    task_text = str(payload.get('current_task', '')).strip()[:160]
    member.current_task = task_text
    member.last_seen_at = timezone.now()
    member.save(update_fields=['current_task', 'last_seen_at'])

    if (room.timer_status == 'running' and room.timer_mode == 'focus') or (
        member.timer_status == 'running' and member.timer_mode in {'focus', 'stopwatch'}
    ):
        request.user.profile.current_subject = (task_text or room.subject or room.name)[:120]
        request.user.profile.save(update_fields=['current_subject', 'last_active_at'])

    return JsonResponse({'ok': True, 'current_task': member.current_task})


@login_required
@require_POST
def api_room_invite(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    get_object_or_404(StudyRoomMember, room=room, user=request.user)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    target_id = payload.get('user_id')
    target = get_object_or_404(User, id=target_id)
    if not are_friends(request.user, target):
        return JsonResponse({'error': 'You can only invite accepted friends.'}, status=403)

    if StudyRoomMember.objects.filter(room=room, user=target).exists():
        return JsonResponse({'ok': True, 'already_member': True, 'message': f'@{target.username} is already in this room.'})

    invite, created = StudyRoomInvite.objects.get_or_create(
        room=room,
        recipient=target,
        status='pending',
        defaults={'sender': request.user},
    )
    if created:
        sender_name = request.user.get_full_name() or request.user.username
        Notification.objects.create(
            recipient=target,
            sender=request.user,
            notification_type='room_invite',
            message=f'{sender_name} invited you to study in "{room.name}" ({room.code}).',
            target_url=reverse('room_detail', args=[room.code]),
        )
        return JsonResponse({'ok': True, 'message': f'Invited @{target.username} to {room.name}!'})

    return JsonResponse({'ok': True, 'already_invited': True, 'message': f'Invite already pending for @{target.username}.'})


@login_required
@require_POST
def api_room_message(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    member = get_object_or_404(StudyRoomMember, room=room, user=request.user)
    member.last_seen_at = timezone.now()
    member.save(update_fields=['last_seen_at'])

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    msg_type = payload.get('message_type', 'chat')
    if msg_type not in {'chat', 'reaction'}:
        msg_type = 'chat'
    content = str(payload.get('content', '')).strip()[:300]
    if not content:
        return JsonResponse({'error': 'Message cannot be empty'}, status=400)

    msg = StudyRoomMessage.objects.create(
        room=room,
        sender=request.user,
        message_type=msg_type,
        content=content,
    )
    return JsonResponse({
        'ok': True,
        'message': {
            'id': msg.id,
            'message_type': msg.message_type,
            'sender_username': request.user.username,
            'sender_name': request.user.get_full_name() or request.user.username,
            'content': msg.content,
            'created_at': timezone.localtime(msg.created_at).strftime('%I:%M %p').lstrip('0'),
        },
    })


@login_required
@require_POST
def api_room_complete(request, code):
    """Idempotently log a completed room focus round into the user's StudySession history."""
    room = get_object_or_404(StudyRoom, code=code.upper(), is_active=True)
    member = get_object_or_404(StudyRoomMember, room=room, user=request.user)
    room.sync_timer_if_finished()

    if room.last_completed_round <= 0 or member.last_logged_round >= room.last_completed_round:
        return JsonResponse({'ok': True, 'logged': False})

    subject = (member.current_task or room.subject or room.name)[:120]
    StudySession.objects.create(
        user=request.user,
        session_type='focus',
        duration_minutes=room.focus_duration,
        status='completed',
        subject=subject,
    )
    profile = request.user.profile
    profile.record_study_day()
    profile.is_studying = False
    profile.live_status = 'offline'
    profile.study_started_at = None
    profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])

    member.last_logged_round = room.last_completed_round
    member.save(update_fields=['last_logged_round'])

    metrics = get_user_study_metrics(request.user)
    return JsonResponse({
        'ok': True,
        'logged': True,
        'round': room.last_completed_round,
        'today_hours_fmt': metrics['today_hours_fmt'],
        'current_streak': profile.current_streak,
    })


@login_required
@require_POST
def room_leave_view(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper())
    StudyRoomMember.objects.filter(room=room, user=request.user).delete()
    profile = request.user.profile
    if profile.is_studying or profile.live_status != 'offline':
        profile.is_studying = False
        profile.live_status = 'offline'
        profile.study_started_at = None
        profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])
    if room.is_active:
        StudyRoomMessage.objects.create(
            room=room,
            sender=request.user,
            message_type='system',
            content=f'{request.user.get_full_name() or request.user.username} left the room.',
        )
    messages.info(request, f'Left "{room.name}".')
    return redirect('rooms')


@login_required
@require_POST
def room_close_view(request, code):
    room = get_object_or_404(StudyRoom, code=code.upper(), host=request.user)
    room.is_active = False
    room.timer_status = 'idle'
    room.timer_started_at = None
    room.save(update_fields=['is_active', 'timer_status', 'timer_started_at'])
    for m in room.members.select_related('user__profile'):
        if m.user.profile.is_studying or m.user.profile.live_status != 'offline':
            m.user.profile.is_studying = False
            m.user.profile.live_status = 'offline'
            m.user.profile.study_started_at = None
            m.user.profile.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])
    messages.info(request, f'Closed study room "{room.name}".')
    return redirect('rooms')


@login_required
def notifications_view(request):
    notifications = Notification.objects.filter(recipient=request.user).select_related('sender__profile')
    return render(
        request,
        'tracker/notifications.html',
        {'active_nav': 'notifications', 'notifications': notifications[:50]},
    )


@login_required
@require_POST
def notifications_mark_read_view(request):
    notif_id = request.POST.get('notification_id')
    if notif_id:
        Notification.objects.filter(id=notif_id, recipient=request.user).update(is_read=True)
    else:
        Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
        messages.success(request, 'All notifications marked as read.')
    return redirect('notifications')


@login_required
def profile_view(request):
    profile = request.user.profile
    metrics = get_user_study_metrics(request.user)
    if request.method == 'POST':
        form = ProfileUpdateForm(request.POST)
        if form.is_valid():
            request.user.first_name = form.cleaned_data['first_name']
            request.user.last_name = form.cleaned_data['last_name']
            request.user.email = form.cleaned_data['email']
            request.user.save(update_fields=['first_name', 'last_name', 'email'])
            profile.major_or_goal = form.cleaned_data['major_or_goal']
            profile.bio = form.cleaned_data['bio']
            profile.save(update_fields=['major_or_goal', 'bio'])
            messages.success(request, 'Profile updated.')
            return redirect('profile')
    else:
        form = ProfileUpdateForm(
            initial={
                'first_name': request.user.first_name,
                'last_name': request.user.last_name,
                'email': request.user.email,
                'major_or_goal': profile.major_or_goal,
                'bio': profile.bio,
            }
        )
    return render(
        request,
        'tracker/profile.html',
        {'active_nav': 'profile', 'form': form, 'profile': profile, 'metrics': metrics},
    )


@login_required
def settings_view(request):
    profile = request.user.profile
    if request.method == 'POST':
        form = SettingsForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, 'Settings saved.')
            return redirect('settings')
    else:
        form = SettingsForm(instance=profile)
    return render(
        request,
        'tracker/settings.html',
        {'active_nav': 'settings', 'form': form, 'profile': profile},
    )
