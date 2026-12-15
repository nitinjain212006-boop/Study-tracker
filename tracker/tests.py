import json
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import (
    CommunityPost,
    Friendship,
    Notification,
    StudyGoal,
    StudySession,
    Task,
)


class StudyTrackerAppTests(TestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            username='alice',
            first_name='Alice',
            email='alice@example.com',
            password='StrongPassword123!',
        )
        self.user_b = User.objects.create_user(
            username='bob',
            first_name='Bob',
            email='bob@example.com',
            password='StrongPassword123!',
        )

    def test_landing_and_protected_redirects(self):
        res = self.client.get(reverse('landing'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Stop Wasting Time.')
        self.assertContains(res, 'Start Building Your Future.')

        for url_name in [
            'dashboard',
            'pomodoro',
            'targets',
            'history',
            'community',
            'friends',
            'notifications',
            'profile',
            'settings',
        ]:
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/login/', resp.url)

    def test_registration_creates_profile_and_goals(self):
        res = self.client.post(
            reverse('register'),
            {
                'username': 'charlie',
                'first_name': 'Charlie',
                'last_name': 'Lee',
                'email': 'charlie@example.com',
                'major_or_goal': 'Physics',
                'password1': 'ComplexPass987!',
                'password2': 'ComplexPass987!',
            },
        )
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.url, reverse('dashboard'))
        user = User.objects.get(username='charlie')
        self.assertEqual(user.profile.major_or_goal, 'Physics')
        self.assertEqual(StudyGoal.objects.filter(user=user).count(), 2)

    def test_all_authenticated_pages_render(self):
        self.client.force_login(self.user_a)
        for url_name in [
            'dashboard',
            'pomodoro',
            'targets',
            'history',
            'community',
            'friends',
            'notifications',
            'profile',
            'settings',
        ]:
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f'{url_name} failed to render')

    def test_pomodoro_apis_and_task_flow(self):
        self.client.force_login(self.user_a)

        # Create task
        resp = self.client.post(
            reverse('task_create'),
            {'title': 'Read Chapter 3', 'subject': 'Biology', 'estimated_pomodoros': 3},
        )
        self.assertEqual(resp.status_code, 302)
        task = Task.objects.get(user=self.user_a, title='Read Chapter 3')
        self.assertTrue(task.is_selected)

        # Toggle live status
        status_resp = self.client.post(
            reverse('api_timer_status'),
            data=json.dumps({'is_studying': True, 'subject': 'Biology'}),
            content_type='application/json',
        )
        self.assertEqual(status_resp.status_code, 200)
        self.user_a.profile.refresh_from_db()
        self.assertTrue(self.user_a.profile.is_studying)

        # Log completed focus session
        log_resp = self.client.post(
            reverse('api_log_session'),
            data=json.dumps({
                'session_type': 'focus',
                'status': 'completed',
                'duration_minutes': 25,
                'task_id': task.id,
            }),
            content_type='application/json',
        )
        self.assertEqual(log_resp.status_code, 200)
        data = log_resp.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['today_sessions_count'], 1)
        self.assertEqual(data['current_streak'], 1)

        task.refresh_from_db()
        self.assertEqual(task.completed_pomodoros, 1)
        self.assertEqual(StudySession.objects.filter(user=self.user_a).count(), 1)

        # Update timer settings
        settings_resp = self.client.post(
            reverse('api_timer_settings'),
            data=json.dumps({
                'focus_duration': 30,
                'short_break_duration': 5,
                'long_break_duration': 20,
                'sound_enabled': False,
                'auto_start_breaks': True,
                'auto_start_focus': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(settings_resp.status_code, 200)
        self.user_a.profile.refresh_from_db()
        self.assertEqual(self.user_a.profile.focus_duration, 30)
        self.assertFalse(self.user_a.profile.sound_enabled)
        self.assertTrue(self.user_a.profile.auto_start_breaks)

    def test_private_task_isolation(self):
        task_a = Task.objects.create(user=self.user_a, title='Private Task', estimated_pomodoros=1)
        self.client.force_login(self.user_b)
        resp = self.client.post(
            reverse('task_action', args=[task_a.id]),
            {'action': 'delete'},
        )
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(Task.objects.filter(id=task_a.id).exists())

    def test_targets_update(self):
        self.client.force_login(self.user_a)
        resp = self.client.post(
            reverse('targets'),
            {'weekly_target_hours': 25.0, 'monthly_target_hours': 100.0},
        )
        self.assertEqual(resp.status_code, 302)
        weekly = StudyGoal.objects.get(user=self.user_a, period_type='weekly')
        self.assertEqual(weekly.target_hours, 25.0)

    def test_community_post_encourage_and_comment(self):
        self.client.force_login(self.user_a)
        self.client.post(
            reverse('community'),
            {'content': 'Finished 2 hours of calculus!', 'study_tag': 'Math', 'duration_minutes': 120},
        )
        post = CommunityPost.objects.get(author=self.user_a)

        self.client.force_login(self.user_b)
        self.client.post(reverse('encourage_post', args=[post.id]))
        self.assertTrue(post.encouragements.filter(id=self.user_b.id).exists())

        self.client.post(reverse('comment_post', args=[post.id]), {'content': 'Great job!'})
        self.assertEqual(post.comments.count(), 1)
        self.assertTrue(Notification.objects.filter(recipient=self.user_a, notification_type='encourage').exists())

    def test_friends_and_nudge_workflow(self):
        self.client.force_login(self.user_a)
        self.client.post(reverse('friend_request', args=[self.user_b.id]))
        friendship = Friendship.objects.get(from_user=self.user_a, to_user=self.user_b)
        self.assertEqual(friendship.status, 'pending')

        self.client.force_login(self.user_b)
        self.client.post(reverse('friend_respond', args=[friendship.id]), {'decision': 'accept'})
        friendship.refresh_from_db()
        self.assertEqual(friendship.status, 'accepted')

        # Bob nudges Alice
        self.client.post(
            reverse('send_nudge', args=[self.user_a.id]),
            {'message': "Don't break your streak!"},
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.user_a,
                sender=self.user_b,
                notification_type='nudge',
            ).exists()
        )
