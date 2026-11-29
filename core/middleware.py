from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect


class ActiveUserMiddleware:
    """End the session of a user who was deactivated while logged in."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not user.is_active:
            logout(request)
            messages.error(request, "Your account has been deactivated. Please contact the administrator.")
            return redirect("accounts:login")
        return self.get_response(request)
