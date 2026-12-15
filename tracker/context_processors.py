from .models import Friendship, Notification, StudyRoomInvite


def notifications_context(request):
    if request.user.is_authenticated:
        unread_count = Notification.objects.filter(
            recipient=request.user, is_read=False
        ).count()
        pending_friend_requests_count = Friendship.objects.filter(
            to_user=request.user, status='pending'
        ).count()
        pending_room_invites_count = StudyRoomInvite.objects.filter(
            recipient=request.user, status='pending', room__is_active=True
        ).count()
        return {
            'unread_notifications_count': unread_count,
            'pending_friend_requests_count': pending_friend_requests_count,
            'pending_room_invites_count': pending_room_invites_count,
        }
    return {
        'unread_notifications_count': 0,
        'pending_friend_requests_count': 0,
        'pending_room_invites_count': 0,
    }
