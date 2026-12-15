from datetime import timedelta
from django.conf import settings
from django.contrib.auth.models import User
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
    is_studying = models.BooleanField(default=False)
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
    """Motivational nudges, friend activity, and system alerts."""

    TYPE_CHOICES = [
        ('nudge', 'Nudge'),
        ('friend_request', 'Friend Request'),
        ('friend_accept', 'Friend Accepted'),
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
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'To {self.recipient.username}: {self.message[:40]}'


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
