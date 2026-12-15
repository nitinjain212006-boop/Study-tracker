from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Comment, CommunityPost, StudyRoom, Task, UserProfile


class RegisterForm(UserCreationForm):
    first_name = forms.CharField(max_length=60, required=True)
    last_name = forms.CharField(max_length=60, required=False)
    email = forms.EmailField(required=True)
    major_or_goal = forms.CharField(
        max_length=120,
        required=False,
        help_text='Optional: e.g. Computer Science, MCAT Prep, Finals',
    )

    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'password1', 'password2')

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email


class ProfileUpdateForm(forms.Form):
    first_name = forms.CharField(max_length=60, required=True)
    last_name = forms.CharField(max_length=60, required=False)
    email = forms.EmailField(required=True)
    major_or_goal = forms.CharField(max_length=120, required=False)
    bio = forms.CharField(max_length=300, required=False, widget=forms.Textarea(attrs={'rows': 3}))


class SettingsForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = (
            'daily_goal_minutes',
            'focus_duration',
            'short_break_duration',
            'long_break_duration',
            'sound_enabled',
            'auto_start_breaks',
            'auto_start_focus',
        )


class TargetUpdateForm(forms.Form):
    weekly_target_hours = forms.FloatField(min_value=1.0, max_value=168.0)
    monthly_target_hours = forms.FloatField(min_value=1.0, max_value=744.0)


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ('title', 'subject', 'estimated_pomodoros')


class CommunityPostForm(forms.ModelForm):
    class Meta:
        model = CommunityPost
        fields = ('content', 'study_tag', 'duration_minutes')
        widgets = {
            'content': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Share a study milestone, tip, or session update...'}),
        }


class CommentForm(forms.ModelForm):
    class Meta:
        model = Comment
        fields = ('content',)
        widgets = {
            'content': forms.TextInput(attrs={'placeholder': 'Write an encouraging comment...'}),
        }


class StudyRoomForm(forms.ModelForm):
    class Meta:
        model = StudyRoom
        fields = ('name', 'subject', 'focus_duration', 'short_break_duration', 'long_break_duration')
