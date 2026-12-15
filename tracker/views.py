import json
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    CommentForm,
    CommunityPostForm,
    ProfileUpdateForm,
    RegisterForm,
    SettingsForm,
    TargetUpdateForm,
    TaskForm,
)
from .models import (
    Comment,
    CommunityPost,
    Friendship,
    Notification,
    StudyGoal,
    StudySession,
    Task,
)
from .services import get_friends_for_user, get_user_study_metrics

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
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            major = form.cleaned_data.get('major_or_goal', '').strip()
            if major:
                user.profile.major_or_goal = major
                user.profile.save(update_fields=['major_or_goal'])
            Notification.objects.create(
                recipient=user,
                notification_type='system',
                message='Welcome to Study Tracker! Set your weekly target and start your first Focus session.',
            )
            login(request, user)
            messages.success(request, 'Account created! Welcome to Study Tracker.')
            return redirect('dashboard')
    else:
        form = RegisterForm()
    return render(request, 'registration/register.html', {'form': form})


@login_required
def dashboard_view(request):
    metrics = get_user_study_metrics(request.user)
    friends = get_friends_for_user(request.user)
    studying_friends = [f for f in friends if f['profile'].is_studying]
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
    """Toggle user's live studying status when timer starts/pauses/stops."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    is_studying = bool(payload.get('is_studying', False))
    subject = str(payload.get('subject', '')).strip()[:120]
    profile = request.user.profile
    profile.is_studying = is_studying
    profile.study_started_at = timezone.now() if is_studying else None
    if subject:
        profile.current_subject = subject
    elif not is_studying:
        profile.current_subject = ''
    profile.save(update_fields=['is_studying', 'study_started_at', 'current_subject', 'last_active_at'])
    return JsonResponse({'ok': True, 'is_studying': profile.is_studying})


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
    profile.study_started_at = None
    profile.save(update_fields=['is_studying', 'study_started_at', 'last_active_at'])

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

    outgoing_ids = set(
        Friendship.objects.filter(from_user=request.user, status='pending').values_list('to_user_id', flat=True)
    )
    incoming_ids = set(incoming_requests.values_list('from_user_id', flat=True))

    excluded_ids = friend_ids | outgoing_ids | incoming_ids | {request.user.id}
    suggestions = User.objects.exclude(id__in=excluded_ids).select_related('profile')
    if query:
        suggestions = suggestions.filter(
            Q(username__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
        )

    return render(
        request,
        'tracker/friends.html',
        {
            'active_nav': 'friends',
            'friends': friends,
            'incoming_requests': incoming_requests,
            'suggestions': suggestions[:10],
            'query': query,
            'preset_nudges': PRESET_NUDGES,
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
        )
        messages.success(request, f'Friend request sent to @{target.username}.')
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
        )
        messages.success(request, f'You are now friends with @{friendship.from_user.username}.')
    elif decision == 'decline':
        friendship.delete()
        messages.info(request, 'Friend request declined.')
    return redirect('friends')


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
    is_friend = Friendship.objects.filter(
        Q(from_user=request.user, to_user=target) | Q(from_user=target, to_user=request.user),
        status='accepted',
    ).exists()
    if not is_friend:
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
    )
    messages.success(request, f'Nudge sent to @{target.username}!')
    next_url = request.POST.get('next') or 'friends'
    return redirect(next_url)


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
