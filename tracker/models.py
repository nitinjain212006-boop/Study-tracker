from datetime import timedelta
import secrets
import string
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_in
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


class UserProfile(models.Model):
    """Extended profile, timer preferences, streak metrics, and live status for a student."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    bio = models.TextField(max_length=300, blank=True)
    major_or_goal = models.CharField(max_length=120, blank=True, default='General Studies')
    daily_goal_minutes = models.PositiveIntegerField(
        default=120,
        validators=[MinValueValidator(15), MaxValueValidator(720)],
    )

    # Pomodoro timer settings (in minutes)
    focus_duration = models.PositiveIntegerField(
        default=25,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    short_break_duration = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(45)],
    )
    long_break_duration = models.PositiveIntegerField(
        default=15,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    sound_enabled = models.BooleanField(default=True)
    auto_start_breaks = models.BooleanField(default=False)
    auto_start_focus = models.BooleanField(default=False)

    # Live study status
    LIVE_STATUS_CHOICES = [
        ('offline', 'Offline'),
        ('studying', 'Studying'),
        ('break', 'On Break'),
    ]
    is_studying = models.BooleanField(default=False)
    live_status = models.CharField(max_length=12, choices=LIVE_STATUS_CHOICES, default='offline')
    study_started_at = models.DateTimeField(null=True, blank=True)
    current_subject = models.CharField(max_length=120, blank=True)
    last_active_at = models.DateTimeField(auto_now=True)

    # Streak tracking
    current_streak = models.PositiveIntegerField(default=0)
    longest_streak = models.PositiveIntegerField(default=0)
    last_study_date = models.DateField(null=True, blank=True)

    avatar_color = models.CharField(max_length=7, default='#191918')

    def __str__(self):
        return f'{self.user.username} Profile'

    def initials(self):
        name = self.user.get_full_name().strip() or self.user.username
        parts = name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[1][0]).upper()
        return name[:2].upper()

    def current_study_minutes(self):
        if not self.is_studying or not self.study_started_at:
            return 0
        delta = timezone.now() - self.study_started_at
        return max(1, int(delta.total_seconds() // 60))

    def is_recently_active(self, now=None):
        if not self.last_active_at:
            return False
        now = now or timezone.now()
        return (now - self.last_active_at).total_seconds() <= 120

    def effective_live_status(self, now=None):
        if self.is_studying or self.live_status == 'studying':
            return 'studying'
        if self.live_status == 'break':
            return 'break'
        if self.is_recently_active(now=now):
            return 'idle'
        return 'offline'

    def record_study_day(self, study_date=None):
        """Update current and longest study streak when a focus session completes."""
        today = study_date or timezone.localdate()
        if self.last_study_date == today:
            return
        if self.last_study_date == today - timedelta(days=1):
            self.current_streak += 1
        else:
            self.current_streak = 1
        if self.current_streak > self.longest_streak:
            self.longest_streak = self.current_streak
        self.last_study_date = today
        self.save(update_fields=['current_streak', 'longest_streak', 'last_study_date'])


class StudyGoal(models.Model):
    """Weekly and monthly study-hour targets for a user."""

    PERIOD_CHOICES = [
        ('weekly', 'Weekly'),
        ('monthly', 'Monthly'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='study_goals')
    period_type = models.CharField(max_length=10, choices=PERIOD_CHOICES)
    title = models.CharField(max_length=120, default='Study Target')
    target_hours = models.FloatField(
        default=20.0,
        validators=[MinValueValidator(1.0), MaxValueValidator(500.0)],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'period_type')
        ordering = ['period_type']

    def __str__(self):
        return f'{self.user.username} - {self.period_type} ({self.target_hours}h)'


class Task(models.Model):
    """Pomodoro task item with estimated and completed session counts."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tasks')
    title = models.CharField(max_length=200)
    subject = models.CharField(max_length=100, blank=True)
    estimated_pomodoros = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
    )
    completed_pomodoros = models.PositiveIntegerField(default=0)
    is_completed = models.BooleanField(default=False)
    is_selected = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['is_completed', '-is_selected', '-created_at']

    def __str__(self):
        return f'{self.title} ({self.completed_pomodoros}/{self.estimated_pomodoros})'


class StudySession(models.Model):
    """Logged Pomodoro or break session."""

    TYPE_CHOICES = [
        ('focus', 'Focus'),
        ('short_break', 'Short Break'),
        ('long_break', 'Long Break'),
    ]
    STATUS_CHOICES = [
        ('completed', 'Completed'),
        ('skipped', 'Skipped'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='study_sessions')
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True, blank=True, related_name='sessions')
    session_type = models.CharField(max_length=15, choices=TYPE_CHOICES, default='focus')
    duration_minutes = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(240)],
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='completed')
    subject = models.CharField(max_length=120, blank=True)
    completed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-completed_at']

    def __str__(self):
        return f'{self.user.username} {self.session_type} ({self.duration_minutes}m - {self.status})'


class CommunityPost(models.Model):
    """Student study update shared in the Study Community feed."""

    author = models.ForeignKey(User, on_delete=models.CASCADE, related_name='community_posts')
    content = models.TextField(max_length=1000)
    study_tag = models.CharField(max_length=60, blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    encouragements = models.ManyToManyField(User, related_name='encouraged_posts', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.author.username}: {self.content[:40]}'


class Comment(models.Model):
    """Comment on a community post."""

    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(User, on_delete=models.CASCADE, related_name='post_comments')
    content = models.TextField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'Comment by {self.author.username} on #{self.post_id}'


class Friendship(models.Model):
    """Directional friend request / accepted friendship between two students."""

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
    ]

    from_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_friendships')
    to_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='received_friendships')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('from_user', 'to_user')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.from_user.username} -> {self.to_user.username} ({self.status})'


class Notification(models.Model):
    """Motivational nudges, friend activity, room invites, and system alerts."""

    TYPE_CHOICES = [
        ('nudge', 'Nudge'),
        ('friend_request', 'Friend Request'),
        ('friend_accept', 'Friend Accepted'),
        ('room_invite', 'Study Room Invite'),
        ('encourage', 'Encouragement'),
        ('comment', 'Comment'),
        ('system', 'System'),
    ]

    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    sender = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_notifications',
    )
    notification_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='nudge')
    message = models.CharField(max_length=280)
    target_url = models.CharField(max_length=200, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'To {self.recipient.username}: {self.message[:40]}'


def generate_room_code():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(8))


class StudyRoom(models.Model):
    """Shared Pomodoro study room with optional host-synced or independent member timers."""

    TIMER_STYLE_CHOICES = [
        ('individual', 'Individual Timers (YPT)'),
        ('synced', 'Host-Synced Timer'),
    ]
    MODE_CHOICES = [
        ('focus', 'Focus'),
        ('short_break', 'Short Break'),
        ('long_break', 'Long Break'),
    ]
    STATUS_CHOICES = [
        ('idle', 'Idle'),
        ('running', 'Running'),
        ('paused', 'Paused'),
    ]

    code = models.CharField(max_length=12, unique=True, default=generate_room_code)
    name = models.CharField(max_length=100)
    subject = models.CharField(max_length=120, blank=True)
    host = models.ForeignKey(User, on_delete=models.CASCADE, related_name='hosted_rooms')
    is_active = models.BooleanField(default=True)
    timer_style = models.CharField(max_length=15, choices=TIMER_STYLE_CHOICES, default='synced')

    timer_mode = models.CharField(max_length=15, choices=MODE_CHOICES, default='focus')
    focus_duration = models.PositiveIntegerField(
        default=25,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    short_break_duration = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(45)],
    )
    long_break_duration = models.PositiveIntegerField(
        default=15,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    timer_status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='idle')
    timer_started_at = models.DateTimeField(null=True, blank=True)
    remaining_seconds_at_pause = models.PositiveIntegerField(default=25 * 60)
    round_number = models.PositiveIntegerField(default=1)
    last_completed_round = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.code})'

    def duration_minutes_for_mode(self, mode=None):
        m = mode or self.timer_mode
        if m == 'short_break':
            return self.short_break_duration
        if m == 'long_break':
            return self.long_break_duration
        return self.focus_duration

    def duration_seconds_for_mode(self, mode=None):
        return self.duration_minutes_for_mode(mode) * 60

    def get_remaining_seconds(self, now=None):
        if self.timer_status == 'running' and self.timer_started_at:
            now = now or timezone.now()
            elapsed = max(0, int((now - self.timer_started_at).total_seconds()))
            return max(0, self.remaining_seconds_at_pause - elapsed)
        if self.timer_status == 'paused':
            return self.remaining_seconds_at_pause
        return self.duration_seconds_for_mode()

    def sync_timer_if_finished(self, now=None):
        """Transition a running timer to idle when its countdown reaches 0."""
        if self.timer_status != 'running' or not self.timer_started_at:
            return False
        now = now or timezone.now()
        remaining = self.get_remaining_seconds(now=now)
        if remaining > 0:
            return False

        completed_mode = self.timer_mode
        if completed_mode == 'focus':
            self.last_completed_round = self.round_number
        self.timer_status = 'idle'
        self.timer_started_at = None
        self.remaining_seconds_at_pause = self.duration_seconds_for_mode(completed_mode)
        self.save(
            update_fields=[
                'last_completed_round',
                'timer_status',
                'timer_started_at',
                'remaining_seconds_at_pause',
            ]
        )
        return True


class StudyRoomMember(models.Model):
    """Active participant inside a shared StudyRoom with an optional independent YPT timer."""

    MODE_CHOICES = [
        ('focus', 'Focus'),
        ('short_break', 'Short Break'),
        ('long_break', 'Long Break'),
        ('stopwatch', 'Stopwatch'),
    ]
    STATUS_CHOICES = [
        ('idle', 'Idle'),
        ('running', 'Running'),
        ('paused', 'Paused'),
    ]

    room = models.ForeignKey(StudyRoom, on_delete=models.CASCADE, related_name='members')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='room_memberships')
    current_task = models.CharField(max_length=160, blank=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    last_logged_round = models.PositiveIntegerField(default=0)
    joined_at = models.DateTimeField(auto_now_add=True)

    # Independent member timer state (YPT mode)
    timer_mode = models.CharField(max_length=15, choices=MODE_CHOICES, default='focus')
    timer_status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='idle')
    timer_started_at = models.DateTimeField(null=True, blank=True)
    remaining_seconds_at_pause = models.PositiveIntegerField(default=25 * 60)
    elapsed_seconds_at_pause = models.PositiveIntegerField(default=0)
    focus_duration = models.PositiveIntegerField(
        default=25,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    short_break_duration = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(45)],
    )
    long_break_duration = models.PositiveIntegerField(
        default=15,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )

    class Meta:
        unique_together = ('room', 'user')
        ordering = ['joined_at']

    def is_online(self, now=None):
        now = now or timezone.now()
        return (now - self.last_seen_at).total_seconds() <= 35

    def duration_minutes_for_mode(self, mode=None):
        m = mode or self.timer_mode
        if m == 'short_break':
            return self.short_break_duration
        if m == 'long_break':
            return self.long_break_duration
        if m == 'stopwatch':
            return 0
        return self.focus_duration

    def duration_seconds_for_mode(self, mode=None):
        return self.duration_minutes_for_mode(mode) * 60

    def get_timer_seconds(self, now=None):
        """Return remaining seconds for countdown modes, or elapsed seconds for stopwatch mode."""
        now = now or timezone.now()
        if self.timer_mode == 'stopwatch':
            if self.timer_status == 'running' and self.timer_started_at:
                elapsed = max(0, int((now - self.timer_started_at).total_seconds()))
                return self.elapsed_seconds_at_pause + elapsed
            return self.elapsed_seconds_at_pause

        if self.timer_status == 'running' and self.timer_started_at:
            elapsed = max(0, int((now - self.timer_started_at).total_seconds()))
            return max(0, self.remaining_seconds_at_pause - elapsed)
        if self.timer_status == 'paused':
            return self.remaining_seconds_at_pause
        return self.duration_seconds_for_mode()

    def sync_timer_if_finished(self, now=None):
        """Auto-log and reset when an independent countdown timer reaches 0."""
        if self.timer_mode == 'stopwatch' or self.timer_status != 'running' or not self.timer_started_at:
            return False
        now = now or timezone.now()
        if self.get_timer_seconds(now=now) > 0:
            return False

        completed_mode = self.timer_mode
        duration_mins = max(1, self.duration_minutes_for_mode(completed_mode))
        if completed_mode == 'focus':
            subject = (self.current_task or self.room.subject or self.room.name)[:120]
            StudySession.objects.create(
                user=self.user,
                session_type='focus',
                duration_minutes=duration_mins,
                status='completed',
                subject=subject,
            )
            self.user.profile.record_study_day()

        self.timer_status = 'idle'
        self.timer_started_at = None
        self.remaining_seconds_at_pause = self.duration_seconds_for_mode(completed_mode)
        self.save(update_fields=['timer_status', 'timer_started_at', 'remaining_seconds_at_pause'])

        prof = self.user.profile
        prof.is_studying = False
        prof.live_status = 'offline'
        prof.study_started_at = None
        prof.save(update_fields=['is_studying', 'live_status', 'study_started_at', 'last_active_at'])
        return True

    def __str__(self):
        return f'{self.user.username} in {self.room.code}'


class StudyRoomInvite(models.Model):
    """Invitation sent from one friend to another to join a StudyRoom."""

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('declined', 'Declined'),
    ]

    room = models.ForeignKey(StudyRoom, on_delete=models.CASCADE, related_name='invites')
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sent_room_invites')
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='received_room_invites')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.sender.username} -> {self.recipient.username} ({self.room.code})'


class StudyRoomMessage(models.Model):
    """Chat messages, quick reactions, and timer events in a StudyRoom."""

    TYPE_CHOICES = [
        ('chat', 'Chat'),
        ('reaction', 'Reaction'),
        ('system', 'System'),
    ]

    room = models.ForeignKey(StudyRoom, on_delete=models.CASCADE, related_name='messages')
    sender = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='room_messages',
    )
    message_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default='chat')
    content = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'[{self.room.code}] {self.content[:40]}'


@receiver(post_save, sender=User)
def create_user_defaults(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)
        StudyGoal.objects.get_or_create(
            user=instance,
            period_type='weekly',
            defaults={'title': 'Weekly Focus Target', 'target_hours': 20.0},
        )
        StudyGoal.objects.get_or_create(
            user=instance,
            period_type='monthly',
            defaults={'title': 'Monthly Focus Target', 'target_hours': 80.0},
        )


@receiver(user_logged_in)
def touch_profile_on_login(sender, user, request, **kwargs):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.last_active_at = timezone.now()
    profile.save(update_fields=['last_active_at'])
