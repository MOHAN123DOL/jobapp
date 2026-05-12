"""
services/push_service.py
━━━━━━━━━━━━━━━━━━━━━━━
Firebase Cloud Messaging (FCM) push notification service.

Setup
-----
1.  pip install firebase-admin
2.  Download your Firebase service account JSON from:
    Firebase Console → Project Settings → Service Accounts → Generate new private key
3.  Add to settings.py:

        FCM_CREDENTIALS_PATH = BASE_DIR / 'firebase-credentials.json'
        FCM_ENABLED = True                    # set False to mute pushes globally

4.  Store the user's FCM registration token in a model field.
    This file assumes a UserDevice model (see models snippet at the bottom).
    If you already have another field (e.g. user.fcm_token), adjust
    _get_tokens() accordingly.

Usage (called internally by AdminNotificationService)
-----------------------------------------------------
    from .services.push_service import PushService
    PushService.send(user, title="Hello", body="You have a new update")
"""
from __future__ import annotations

import logging
from typing import Optional

from django.conf import settings

logger = logging.getLogger(__name__)

# ── Lazy-load firebase_admin so the import doesn't crash if the package is
#    absent in development / test environments ──────────────────────────────

_fcm_app = None


def _get_fcm_app():
    """Initialise and return the Firebase app (singleton)."""
    global _fcm_app

    if _fcm_app is not None:
        return _fcm_app

    if not getattr(settings, "FCM_ENABLED", False):
        return None

    try:
        import firebase_admin
        from firebase_admin import credentials

        cred_path = getattr(settings, "FCM_CREDENTIALS_PATH", None)
        if not cred_path:
            logger.warning("PushService: FCM_CREDENTIALS_PATH not set in settings.")
            return None

        cred = credentials.Certificate(str(cred_path))
        _fcm_app = firebase_admin.initialize_app(cred)
        logger.info("PushService: Firebase app initialised.")
        return _fcm_app

    except ImportError:
        logger.warning(
            "PushService: firebase-admin package not installed. "
            "Run: pip install firebase-admin"
        )
        return None
    except Exception as exc:
        logger.exception("PushService: Firebase initialisation failed: %s", exc)
        return None


def _get_tokens(user) -> list[str]:
    """
    Return all active FCM registration tokens for *user*.

    """
    # ── Option A: UserDevice model ────────────────────────────────────────
    try:
        from jobapp.models import UserDevice  
        return list(
            UserDevice.objects.filter(user=user, isactive=True)
            .values_list("fcm_token", flat=True)
        )
    except Exception:
        pass
    


class PushService:
    """
    Stateless helper for sending FCM push notifications.
    """

    @staticmethod
    def send(
        user,
        title: str,
        body: str,
        data: Optional[dict] = None,
    ) -> bool:
        """
        Send a push notification to all devices registered for *user*.

        Parameters
        ----------
        user  : User instance
        title : notification title shown on device
        body  : notification body text
        data  : optional key-value payload delivered alongside the visual notification

        Returns
        -------
        True if at least one message was dispatched successfully, False otherwise.
        """
        app = _get_fcm_app()
        if app is None:
            logger.info(
                "PushService [disabled/unavailable] → user %s | %s", user.id, body[:60]
            )
            return False

        tokens = _get_tokens(user)
        if not tokens:
            logger.debug("PushService: no FCM tokens for user %s – skipping.", user.id)
            return False

        try:
            from firebase_admin import messaging

            messages = [
                messaging.Message(
                    notification=messaging.Notification(title=title, body=body),
                    data=data or {},
                    token=token,
                )
                for token in tokens
            ]

            batch_response = messaging.send_each(messages)

            success_count = batch_response.success_count
            failure_count = batch_response.failure_count

            if failure_count:
                # Remove stale/invalid tokens automatically
                for idx, resp in enumerate(batch_response.responses):
                    if not resp.success:
                        PushService._handle_failed_token(user, tokens[idx], resp.exception)

            logger.info(
                "PushService: user=%s sent=%d failed=%d",
                user.id, success_count, failure_count,
            )
            return success_count > 0

        except Exception as exc:
            logger.exception("PushService: unexpected error for user %s: %s", user.id, exc)
            return False

    @staticmethod
    def send_multicast(users, title: str, body: str, data: Optional[dict] = None) -> None:
        """Send the same push to multiple users (iterates PushService.send)."""
        for user in users:
            PushService.send(user, title=title, body=body, data=data)

    @staticmethod
    def _handle_failed_token(user, token: str, exception) -> None:
        """
        Deactivate or remove invalid/expired FCM tokens from the DB so we stop
        sending to dead registrations.
        """
        error_code = getattr(exception, "code", "")

        if error_code in (
            "registration-token-not-registered",
            "invalid-registration-token",
        ):
            logger.warning(
                "PushService: deactivating stale token for user %s", user.id
            )
            try:
                from jobapp.models import UserDevice
                UserDevice.objects.filter(user=user, fcm_token=token).update(is_active=False)
            except Exception:
                pass  
        else:
            logger.warning(
                "PushService: token failure for user %s – %s", user.id, exception
            )


# ─────────────────────────────────────────────────────────────────────────────
# Recommended UserDevice model – add this to your models.py
# ─────────────────────────────────────────────────────────────────────────────
#
# class UserDevice(models.Model):
#     PLATFORM_CHOICES = [
#         ('web',     'Web Browser'),
#         ('android', 'Android'),
#         ('ios',     'iOS'),
#     ]
#     user       = models.ForeignKey(settings.AUTH_USER_MODEL,
#                                    on_delete=models.CASCADE,
#                                    related_name='devices')
#     fcm_token  = models.TextField(unique=True)
#     platform   = models.CharField(max_length=10, choices=PLATFORM_CHOICES, default='web')
#     is_active  = models.BooleanField(default=True)
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)
#
#     def __str__(self):
#         return f"{self.user.email} [{self.platform}]"
#
# ─────────────────────────────────────────────────────────────────────────────
# API endpoint to register device tokens (add to views.py)
# ─────────────────────────────────────────────────────────────────────────────
#
# class RegisterDeviceTokenView(APIView):
#     permission_classes = [IsAuthenticated]
#
#     def post(self, request):
#         token    = request.data.get('fcm_token')
#         platform = request.data.get('platform', 'web')
#         if not token:
#             return Response({'error': 'fcm_token is required'}, status=400)
#         from .models import UserDevice
#         UserDevice.objects.update_or_create(
#             fcm_token=token,
#             defaults={'user': request.user, 'platform': platform, 'is_active': True},
#         )
#         return Response({'status': 'token registered'})