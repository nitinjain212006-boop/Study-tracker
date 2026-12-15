from django.contrib import admin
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
    UserProfile,
)

admin.site.register(UserProfile)
admin.site.register(StudyGoal)
admin.site.register(Task)
admin.site.register(StudySession)
admin.site.register(CommunityPost)
admin.site.register(Comment)
admin.site.register(Friendship)
admin.site.register(Notification)
admin.site.register(StudyRoom)
admin.site.register(StudyRoomMember)
admin.site.register(StudyRoomInvite)
admin.site.register(StudyRoomMessage)
