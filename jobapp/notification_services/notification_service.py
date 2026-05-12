from __future__ import annotations

import logging
from typing import Optional

import pytz

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.utils import timezone

from jobapp.models import (
    Notification,
    NotificationChannelSettings,
    NotificationConfig,
    AdminQuietHours,
)

from .push_service import PushService
from .sms_service import SMSService


User = get_user_model()

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# CATEGORY MAP
# ─────────────────────────────────────────────────────────────

CATEGORY_MAP = {
    "user_mgmt": "user_mgmt",
    "job_mgmt": "job_mgmt",
    "apps": "apps",
    "companies": "companies",
    "reports": "reports",
    "general": "general",
}


# ─────────────────────────────────────────────────────────────
# MASTER SETTINGS
# ─────────────────────────────────────────────────────────────

def _get_channel_settings():

    settings_obj, created = (
        NotificationChannelSettings.objects.get_or_create(
            pk=1,
            defaults={
                "email_notif": True,
                "inapp_notif": True,
                "sms_notif": False,
                "push_notif": False,
            }
        )
    )

    return settings_obj


# ─────────────────────────────────────────────────────────────
# CATEGORY SETTINGS
# ─────────────────────────────────────────────────────────────

def _get_category_config(category: str):

    config, created = NotificationConfig.objects.get_or_create(
        category=category,
        defaults={
            "in_app": True,
            "email": True,
            "sms": False,
            "push": False,
        }
    )

    return config


# ─────────────────────────────────────────────────────────────
# ADMIN QUIET HOURS
# ─────────────────────────────────────────────────────────────

def _is_quiet_hours(user) -> bool:

    # Quiet hours apply only for admins
    if getattr(user, "user_type", "") != "admin":
        return False

    try:

        quiet_hours = AdminQuietHours.objects.get(
            admin=user
        )

    except AdminQuietHours.DoesNotExist:

        return False

    if not quiet_hours.enabled:
        return False

    active_days = quiet_hours.active_days or []

    if not active_days:
        return False

    try:

        tz = pytz.timezone(
            quiet_hours.timezone or "UTC"
        )

    except pytz.UnknownTimeZoneError:

        tz = pytz.utc

    now_local = timezone.now().astimezone(tz)

    current_day = now_local.strftime("%a")

    if current_day not in active_days:
        return False

    current_time = now_local.time()

    start_time = quiet_hours.start_time

    end_time = quiet_hours.end_time

    # Example:
    # 22:00 → 07:00

    if start_time > end_time:

        return (
            current_time >= start_time
            or
            current_time <= end_time
        )

    return (
        start_time <= current_time <= end_time
    )


# ─────────────────────────────────────────────────────────────
# IN-APP NOTIFICATION
# ─────────────────────────────────────────────────────────────

def _dispatch_inapp(
    user,
    message,
    category,
    notification_type=None,
    related_object_id=None,
):

    try:

        Notification.objects.create(
            user=user,
            message=message,
            notification_type=notification_type or category,
            related_object_id=related_object_id,
        )

        logger.info(
            "In-app notification sent to user %s",
            user.id
        )

    except Exception as exc:

        logger.exception(
            "In-app notification failed for user %s: %s",
            user.id,
            exc
        )


# ─────────────────────────────────────────────────────────────
# EMAIL NOTIFICATION
# ─────────────────────────────────────────────────────────────

def _dispatch_email(
    user,
    message,
    subject=None,
):

    if not user.email:

        logger.warning(
            "User %s has no email",
            user.id
        )

        return

    try:

        send_mail(
            subject=subject or "New Notification",
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=True,
        )

        logger.info(
            "Email sent to %s",
            user.email
        )

    except Exception as exc:

        logger.exception(
            "Email failed for %s: %s",
            user.email,
            exc
        )


# ─────────────────────────────────────────────────────────────
# SMS NOTIFICATION
# ─────────────────────────────────────────────────────────────

def _dispatch_sms(user, message):

    SMSService.send(
        user=user,
        message=message,
    )


# ─────────────────────────────────────────────────────────────
# PUSH NOTIFICATION
# ─────────────────────────────────────────────────────────────

def _dispatch_push(
    user,
    title,
    message,
):

    PushService.send(
        user=user,
        title=title,
        body=message,
    )


# ─────────────────────────────────────────────────────────────
# MAIN NOTIFICATION SERVICE
# ─────────────────────────────────────────────────────────────

class AdminNotificationService:

    @staticmethod
    def send(
        user,
        message,
        category,
        title: Optional[str] = None,
        subject: Optional[str] = None,
        notification_type: Optional[str] = None,
        related_object_id: Optional[int] = None,
        skip_quiet_hours: bool = False,
        force_channels: Optional[list[str]] = None,
    ):

        # Normalize category
        category = CATEGORY_MAP.get(
            category,
            "general"
        )

        push_title = (
            title
            or
            category.replace("_", " ").title()
        )

        sent = []

        blocked = []

        reasons = {}

        # Force send specific channels
        if force_channels is not None:

            for channel in force_channels:

                _route_channel(
                    channel=channel,
                    user=user,
                    message=message,
                    push_title=push_title,
                    subject=subject,
                    category=category,
                    notification_type=notification_type,
                    related_object_id=related_object_id,
                )

                sent.append(channel)

            return {
                "sent": sent,
                "blocked": blocked,
                "reason": reasons,
            }

        # Step 1 → Global settings
        master = _get_channel_settings()

        # Step 2 → Category settings
        config = _get_category_config(
            category
        )

        # Step 3 → Quiet hours
        in_quiet_hours = (
            not skip_quiet_hours
            and
            _is_quiet_hours(user)
        )

        # ─────────────────────────────────────────
        # IN-APP
        # ─────────────────────────────────────────

        if ( master.inapp_notif and config.in_app):

            _dispatch_inapp(
                user=user,
                message=message,
                category=category,
                notification_type=notification_type,
                related_object_id=related_object_id,
            )

            sent.append("in_app")

        else:

            blocked.append("in_app")

            reasons["in_app"] = (
                "master_switch"
                if not master.inapp_notif
                else "category_config"
            )

        # ─────────────────────────────────────────
        # EMAIL
        # ─────────────────────────────────────────

        if (master.email_notif and config.email ):

            if not in_quiet_hours:

                _dispatch_email(
                    user=user,
                    message=message,
                    subject=subject,
                )

                sent.append("email")

            else:

                blocked.append("email")

                reasons["email"] = "quiet_hours"

        else:

            blocked.append("email")

            reasons["email"] = (
                "master_switch"
                if not master.email_notif
                else "category_config"
            )

        # ─────────────────────────────────────────
        # SMS
        # ─────────────────────────────────────────

        if (  master.sms_notif  and config.sms ):

            if not in_quiet_hours:

                _dispatch_sms(
                    user=user,
                    message=message,
                )

                sent.append("sms")

            else:

                blocked.append("sms")

                reasons["sms"] = "quiet_hours"

        else:

            blocked.append("sms")

            reasons["sms"] = (
                "master_switch"
                if not master.sms_notif
                else "category_config"
            )

        # ─────────────────────────────────────────
        # PUSH
        # ─────────────────────────────────────────

        if ( master.push_notif and config.push ):

            if not in_quiet_hours:

                _dispatch_push(
                    user=user,
                    title=push_title,
                    message=message,
                )

                sent.append("push")

            else:

                blocked.append("push")

                reasons["push"] = "quiet_hours"

        else:

            blocked.append("push")

            reasons["push"] = (
                "master_switch"
                if not master.push_notif
                else "category_config"
            )

        logger.info(
            (
                "NotificationService: "
                "user=%s "
                "category=%s "
                "sent=%s "
                "blocked=%s "
                "quiet=%s"
            ),
            user.id,
            category,
            sent,
            blocked,
            in_quiet_hours,
        )

        return {
            "sent": sent,
            "blocked": blocked,
            "reason": reasons,
        }

    # ─────────────────────────────────────────────
    # BULK SEND
    # ─────────────────────────────────────────────

    @staticmethod
    def send_bulk(
        users,
        message,
        category,
        **kwargs,
    ):

        for user in users:

            try:

                AdminNotificationService.send(
                    user=user,
                    message=message,
                    category=category,
                    **kwargs,
                )

            except Exception as exc:

                logger.exception(
                    (
                        "Bulk notification failed "
                        "for user %s: %s"
                    ),
                    user.id,
                    exc,
                )


# ─────────────────────────────────────────────────────────────
# CHANNEL ROUTER
# ─────────────────────────────────────────────────────────────

def _route_channel(
    channel,
    user,
    message,
    push_title,
    subject,
    category,
    notification_type,
    related_object_id,
):

    if channel == "in_app":

        _dispatch_inapp(
            user=user,
            message=message,
            category=category,
            notification_type=notification_type,
            related_object_id=related_object_id,
        )

    elif channel == "email":

        _dispatch_email(
            user=user,
            message=message,
            subject=subject,
        )

    elif channel == "sms":

        _dispatch_sms(
            user=user,
            message=message,
        )

    elif channel == "push":

        _dispatch_push(
            user=user,
            title=push_title,
            message=message,
        )

    else:

        logger.warning(
            "Unknown notification channel: %s",
            channel,
        )