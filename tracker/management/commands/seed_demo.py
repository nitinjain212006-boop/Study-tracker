from datetime import timedelta
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from tracker.models import (
    Comment,
    CommunityPost,
    Friendship,
    Notification,
    StudySession,
    Task,
)


class Command(BaseCommand):
    help = 'Seed demo students, community posts, friendships, and sample sessions.'

    def handle(self, *args, **options):
        now = timezone.now()

        demo_users = [
            ('demo', 'Alex', 'Rivera', 'Computer Science', True, 'Algorithms — Dynamic Programming', 7),
            ('maya_k', 'Maya', 'Kapoor', 'Pre-Med / MCAT', True, 'Organic Chemistry Ch. 4', 12),
            ('aarav_m', 'Aarav', 'Mehta', 'Electrical Engineering', False, '', 5),
            ('liam_r', 'Liam', 'Ross', 'Data Science', True, 'Linear Algebra Proofs', 4),
        ]

        created_users = {}
        for username, first, last, major, studying, subject, streak in demo_users:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    'first_name': first,
                    'last_name': last,
                    'email': f'{username}@studytracker.local',
                },
            )
            if created:
                user.set_password('StudyDemo123!')
                user.save()
            profile = user.profile
            profile.major_or_goal = major
            profile.is_studying = studying
            profile.current_subject = subject
            profile.study_started_at = now - timedelta(minutes=24) if studying else None
            profile.current_streak = streak
            profile.longest_streak = max(streak, 14)
            profile.last_study_date = timezone.localdate()
            profile.save()
            created_users[username] = user

        demo = created_users['demo']
        maya = created_users['maya_k']
        aarav = created_users['aarav_m']
        liam = created_users['liam_r']

        # Friendships for demo user
        for peer in (maya, aarav, liam):
            Friendship.objects.get_or_create(
                from_user=demo,
                to_user=peer,
                defaults={'status': 'accepted'},
            )

        # Sample tasks & sessions for demo user if none exist
        if not Task.objects.filter(user=demo).exists():
            t1 = Task.objects.create(
                user=demo,
                title='Solve 5 Dynamic Programming problems',
                subject='Algorithms',
                estimated_pomodoros=4,
                completed_pomodoros=2,
                is_selected=True,
            )
            Task.objects.create(
                user=demo,
                title='Review Operating Systems Lecture 8',
                subject='Systems',
                estimated_pomodoros=2,
                completed_pomodoros=0,
            )
            for days_ago, mins in [(0, 25), (0, 25), (1, 50), (2, 75), (3, 50), (4, 25), (5, 100)]:
                StudySession.objects.create(
                    user=demo,
                    task=t1,
                    session_type='focus',
                    duration_minutes=mins,
                    status='completed',
                    subject='Algorithms',
                    completed_at=now - timedelta(days=days_ago, hours=1),
                )

        # Sample sessions for peers so live friends show daily progress
        for peer, mins in [(maya, 95), (aarav, 50), (liam, 45)]:
            if not StudySession.objects.filter(user=peer).exists():
                StudySession.objects.create(
                    user=peer,
                    session_type='focus',
                    duration_minutes=mins,
                    status='completed',
                    subject=peer.profile.current_subject or 'Deep Work',
                    completed_at=now - timedelta(hours=1),
                )

        # Sample community posts
        if not CommunityPost.objects.exists():
            p1 = CommunityPost.objects.create(
                author=maya,
                content='Just wrapped up 3 consecutive Pomodoro blocks on Organic Chemistry mechanisms. Consistency beats cramming every time.',
                study_tag='MCAT Prep',
                duration_minutes=75,
            )
            p1.encouragements.add(demo, liam)
            Comment.objects.create(
                post=p1,
                author=demo,
                content='Huge momentum Maya! Keep the streak alive.',
            )

            p2 = CommunityPost.objects.create(
                author=liam,
                content='Finally clicked on eigenvalues and spectral decomposition after two focused sessions.',
                study_tag='Linear Algebra',
                duration_minutes=50,
            )
            p2.encouragements.add(maya)

        # Sample nudge notification
        if not Notification.objects.filter(recipient=demo, notification_type='nudge').exists():
            Notification.objects.create(
                recipient=demo,
                sender=maya,
                notification_type='nudge',
                message='Maya Kapoor nudged you: "Don\'t break your streak!"',
            )

        self.stdout.write(self.style.SUCCESS('Demo data seeded successfully.'))
