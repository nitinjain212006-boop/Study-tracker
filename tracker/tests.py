import json
from datetime import timedelta
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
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

    def test_outgoing_friend_request_cancel_reverse_accept_and_connect_link(self):
        # Alice sends request to Bob and checks outgoing_requests + cancel
        self.client.force_login(self.user_a)
        self.client.post(reverse('friend_request', args=[self.user_b.id]))
        res = self.client.get(reverse('friends'))
        self.assertContains(res, 'Sent Friend Requests')
        friendship = Friendship.objects.get(from_user=self.user_a, to_user=self.user_b)

        cancel_res = self.client.post(reverse('friend_cancel', args=[friendship.id]))
        self.assertEqual(cancel_res.status_code, 302)
        self.assertFalse(Friendship.objects.filter(id=friendship.id).exists())

        # Alice sends again; Bob sends back -> auto-accepts
        self.client.post(reverse('friend_request', args=[self.user_b.id]))
        self.client.force_login(self.user_b)
        self.client.post(reverse('friend_request', args=[self.user_a.id]))
        friendship = Friendship.objects.get(from_user=self.user_a, to_user=self.user_b)
        self.assertEqual(friendship.status, 'accepted')

        # Charlie registers with ?next=/friends/connect/alice/ and connects
        self.client.logout()
        charlie_reg = self.client.post(
            reverse('register'),
            {
                'username': 'charlie2',
                'first_name': 'Charlie',
                'last_name': 'Park',
                'email': 'charlie2@example.com',
                'password1': 'ComplexPass987!',
                'password2': 'ComplexPass987!',
                'next': reverse('friend_connect', args=['alice']),
            },
        )
        self.assertEqual(charlie_reg.status_code, 302)
        self.assertEqual(charlie_reg.url, reverse('friend_connect', args=['alice']))
        connect_post = self.client.post(reverse('friend_connect', args=['alice']))
        self.assertEqual(connect_post.status_code, 302)
        self.assertTrue(
            Friendship.objects.filter(
                from_user__username='charlie2', to_user=self.user_a, status='pending'
            ).exists()
        )

    def test_live_polling_and_shared_study_room_lifecycle(self):
        # Become friends first
        Friendship.objects.create(from_user=self.user_a, to_user=self.user_b, status='accepted')

        # Alice creates a Study Room
        self.client.force_login(self.user_a)
        create_res = self.client.post(
            reverse('rooms'),
            {
                'action': 'create',
                'name': 'Finals Crunch',
                'subject': 'Algorithms',
                'focus_duration': 25,
                'short_break_duration': 5,
                'long_break_duration': 15,
            },
        )
        self.assertEqual(create_res.status_code, 302)
        room = StudyRoom.objects.get(host=self.user_a, name='Finals Crunch')
        self.assertTrue(StudyRoomMember.objects.filter(room=room, user=self.user_a).exists())

        # Alice invites Bob
        inv_res = self.client.post(
            reverse('api_room_invite', args=[room.code]),
            data=json.dumps({'user_id': self.user_b.id}),
            content_type='application/json',
        )
        self.assertEqual(inv_res.status_code, 200)
        self.assertTrue(inv_res.json()['ok'])
        invite = StudyRoomInvite.objects.get(room=room, recipient=self.user_b, status='pending')
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.user_b, notification_type='room_invite'
            ).exists()
        )

        # Bob sees live summary & friends live API, then accepts invite
        self.client.force_login(self.user_b)
        summary_res = self.client.get(reverse('api_live_summary'))
        self.assertEqual(summary_res.status_code, 200)
        self.assertEqual(summary_res.json()['pending_room_invites_count'], 1)

        friends_live = self.client.get(reverse('api_friends_live'))
        self.assertEqual(friends_live.status_code, 200)
        self.assertEqual(len(friends_live.json()['friends']), 1)

        accept_res = self.client.post(
            reverse('room_respond_invite', args=[invite.id]),
            {'decision': 'accept'},
        )
        self.assertEqual(accept_res.status_code, 302)
        self.assertTrue(StudyRoomMember.objects.filter(room=room, user=self.user_b).exists())

        # Bob cannot control host timer (403)
        non_host_timer = self.client.post(
            reverse('api_room_timer', args=[room.code]),
            data=json.dumps({'action': 'start'}),
            content_type='application/json',
        )
        self.assertEqual(non_host_timer.status_code, 403)

        # Bob updates task and sends a reaction
        task_res = self.client.post(
            reverse('api_room_task', args=[room.code]),
            data=json.dumps({'current_task': 'Dynamic Programming'}),
            content_type='application/json',
        )
        self.assertEqual(task_res.status_code, 200)
        msg_res = self.client.post(
            reverse('api_room_message', args=[room.code]),
            data=json.dumps({'message_type': 'reaction', 'content': '🔥 Keep going!'}),
            content_type='application/json',
        )
        self.assertEqual(msg_res.status_code, 200)
        self.assertTrue(StudyRoomMessage.objects.filter(room=room, sender=self.user_b).exists())

        # Alice starts timer -> simulates completion -> both users log session idempotently
        self.client.force_login(self.user_a)
        start_res = self.client.post(
            reverse('api_room_timer', args=[room.code]),
            data=json.dumps({'action': 'start'}),
            content_type='application/json',
        )
        self.assertEqual(start_res.status_code, 200)
        self.assertEqual(start_res.json()['room']['timer_status'], 'running')

        # Simulate elapsed 26 minutes
        room.refresh_from_db()
        room.timer_started_at = timezone.now() - timedelta(minutes=26)
        room.save(update_fields=['timer_started_at'])

        state_res = self.client.get(reverse('api_room_state', args=[room.code]))
        self.assertEqual(state_res.status_code, 200)
        self.assertEqual(state_res.json()['room']['timer_status'], 'idle')
        self.assertTrue(state_res.json()['room']['needs_session_log'])

        log1 = self.client.post(reverse('api_room_complete', args=[room.code]))
        self.assertTrue(log1.json()['logged'])
        log2 = self.client.post(reverse('api_room_complete', args=[room.code]))
        self.assertFalse(log2.json()['logged'])
        self.assertEqual(StudySession.objects.filter(user=self.user_a).count(), 1)

        # Alice closes room
        close_res = self.client.post(reverse('room_close', args=[room.code]))
        self.assertEqual(close_res.status_code, 302)
        room.refresh_from_db()
        self.assertFalse(room.is_active)

    def test_case_insensitive_username_and_email_login_and_registration(self):
        # Case-insensitive + whitespace-trimmed username login
        res = self.client.post(
            reverse('login'),
            {'username': '  ALICE  ', 'password': 'StrongPassword123!'},
        )
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.url, reverse('dashboard'))
        self.client.logout()

        # Case-insensitive email login
        email_res = self.client.post(
            reverse('login'),
            {'username': 'Alice@Example.com ', 'password': 'StrongPassword123!'},
        )
        self.assertEqual(email_res.status_code, 302)
        self.assertEqual(email_res.url, reverse('dashboard'))
        self.client.logout()

        # Case-insensitive duplicate username blocked on register
        dup_res = self.client.post(
            reverse('register'),
            {
                'username': 'Alice',
                'first_name': 'Alice',
                'last_name': 'Two',
                'email': 'alice2@example.com',
                'password1': 'ComplexPass987!',
                'password2': 'ComplexPass987!',
            },
        )
        self.assertEqual(dup_res.status_code, 200)
        self.assertContains(dup_res, 'A user with that username already exists.')

    def test_friends_discovery_shows_all_new_users_and_ypt_live_status(self):
        created_users = []
        for i in range(12):
            u = User.objects.create_user(
                username=f'student_{i}',
                first_name=f'Student{i}',
                email=f'student_{i}@example.com',
                password='StrongPassword123!',
            )
            created_users.append(u)

        self.client.force_login(self.user_a)
        resp = self.client.get(reverse('friends'))
        self.assertEqual(resp.status_code, 200)
        # All 12 new users + user_b should be visible (no 10-user cutoff)
        for u in created_users:
            self.assertContains(resp, f'@{u.username}')

        # Make Bob a friend and put Bob on Break, then Studying
        Friendship.objects.create(from_user=self.user_a, to_user=self.user_b, status='accepted')
        self.client.force_login(self.user_b)
        break_resp = self.client.post(
            reverse('api_timer_status'),
            data=json.dumps({'is_studying': False, 'is_active': True, 'mode': 'short_break'}),
            content_type='application/json',
        )
        self.assertEqual(break_resp.status_code, 200)
        self.assertEqual(break_resp.json()['live_status'], 'break')

        self.client.force_login(self.user_a)
        live_res = self.client.get(reverse('api_friends_live'))
        self.assertEqual(live_res.status_code, 200)
        live_data = live_res.json()
        self.assertEqual(live_data['friends'][0]['live_status'], 'break')
        self.assertEqual(live_data['discover_count'], 12)

        # AJAX nudge returns JSON
        nudge_res = self.client.post(
            reverse('send_nudge', args=[self.user_b.id]),
            {'message': 'Come back to studying!'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(nudge_res.status_code, 200)
        self.assertTrue(nudge_res.json()['ok'])

    def test_individual_timers_in_study_room(self):
        self.client.force_login(self.user_a)
        create_res = self.client.post(
            reverse('rooms'),
            {
                'action': 'create',
                'name': 'YPT Quiet Group',
                'subject': 'Physics',
                'timer_style': 'individual',
                'focus_duration': 25,
                'short_break_duration': 5,
                'long_break_duration': 15,
            },
        )
        self.assertEqual(create_res.status_code, 302)
        room = StudyRoom.objects.get(host=self.user_a, name='YPT Quiet Group')
        self.assertEqual(room.timer_style, 'individual')

        # Bob joins and starts his own stopwatch timer while Alice runs her own focus timer
        self.client.force_login(self.user_b)
        self.client.get(reverse('room_detail', args=[room.code]))
        sw_res = self.client.post(
            reverse('api_room_member_timer', args=[room.code]),
            data=json.dumps({'action': 'switch_mode', 'mode': 'stopwatch'}),
            content_type='application/json',
        )
        self.assertEqual(sw_res.status_code, 200)
        self.assertEqual(sw_res.json()['my_timer']['timer_mode'], 'stopwatch')

        start_bob = self.client.post(
            reverse('api_room_member_timer', args=[room.code]),
            data=json.dumps({'action': 'start'}),
            content_type='application/json',
        )
        self.assertEqual(start_bob.status_code, 200)
        self.assertEqual(start_bob.json()['my_timer']['timer_status'], 'running')

        # Alice is still idle on her own timer while seeing Bob studying in members
        self.client.force_login(self.user_a)
        state_a = self.client.get(reverse('api_room_state', args=[room.code])).json()
        self.assertEqual(state_a['my_timer']['timer_status'], 'idle')
        bob_entry = [m for m in state_a['members'] if m['username'] == 'bob'][0]
        self.assertEqual(bob_entry['live_status'], 'studying')
        self.assertEqual(bob_entry['member_timer_mode'], 'stopwatch')

        # Simulate 5 minutes elapsed on Bob's stopwatch and complete/log it
        self.client.force_login(self.user_b)
        bob_member = StudyRoomMember.objects.get(room=room, user=self.user_b)
        bob_member.timer_started_at = timezone.now() - timedelta(minutes=5)
        bob_member.save(update_fields=['timer_started_at'])

        comp_res = self.client.post(
            reverse('api_room_member_timer', args=[room.code]),
            data=json.dumps({'action': 'complete'}),
            content_type='application/json',
        )
        self.assertEqual(comp_res.status_code, 200)
        self.assertTrue(comp_res.json()['logged'])
        self.assertEqual(StudySession.objects.filter(user=self.user_b, duration_minutes=5).count(), 1)
