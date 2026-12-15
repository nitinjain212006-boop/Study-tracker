from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User

from .models import Comment, CommunityPost, StudyRoom, Task, UserProfile


class EmailOrUsernameAuthenticationForm(AuthenticationForm):
    """Allow students to sign in with either their username or email (case-insensitive)."""

    username = forms.CharField(
        label='Username or Email',
        max_length=254,
        widget=forms.TextInput(
            attrs={
                'autofocus': True,
                'autocapitalize': 'none',
                'autocorrect': 'off',
                'spellcheck': 'false',
                'autocomplete': 'username',
                'placeholder': 'username or email@example.com',
            }
        ),
    )

    error_messages = {
        'invalid_login': 'Invalid username/email or password. Please check your spelling and try again.',
        'inactive': 'This account is inactive.',
    }

    def clean(self):
        identifier = (self.cleaned_data.get('username') or '').strip()
        password = self.cleaned_data.get('password')

        if identifier and password:
            resolved_username = identifier
            exact_user = User.objects.filter(username__iexact=identifier).first()
            if exact_user:
                resolved_username = exact_user.username
            elif '@' in identifier:
                email_matches = list(User.objects.filter(email__iexact=identifier)[:5])
                for candidate in email_matches:
                    if candidate.check_password(password):
                        resolved_username = candidate.username
                        break
                else:
                    if email_matches:
                        resolved_username = email_matches[0].username
            self.cleaned_data['username'] = resolved_username

        return super().clean()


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

    def clean_username(self):
        username = (self.cleaned_data.get('username') or '').strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('A user with that username already exists.')
        return username

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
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
    timer_style = forms.ChoiceField(
        choices=StudyRoom.TIMER_STYLE_CHOICES,
        required=False,
        initial='individual',
    )

    class Meta:
        model = StudyRoom
        fields = ('name', 'subject', 'timer_style', 'focus_duration', 'short_break_duration', 'long_break_duration')

    def clean_timer_style(self):
        return self.cleaned_data.get('timer_style') or 'synced'
