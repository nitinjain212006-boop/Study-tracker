from django.contrib import admin
from .models import (
    Comment,
    CommunityPost,
    Friendship,
    Notification,
    StudyGoal,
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
