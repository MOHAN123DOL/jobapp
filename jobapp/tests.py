from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from jobapp.models import Notification, NotificationChannelSettings, NotificationConfig
from jobapp.notification_services.notification_service import AdminNotificationService


User = get_user_model()


class AdminNotificationServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="admin_user",
            email="admin@example.com",
            user_type="admin",
            password="Test@12345",
        )

        NotificationChannelSettings.objects.create(
            pk=1,
            email_notif=True,
            inapp_notif=True,
            sms_notif=False,
            push_notif=False,
        )

        NotificationConfig.objects.create(
            category="general",
            in_app=True,
            email=True,
            sms=False,
            push=False,
        )

    @patch("jobapp.notification_services.notification_service._dispatch_email")
    @patch("jobapp.notification_services.notification_service._is_quiet_hours", return_value=False)
    def test_send_creates_in_app_and_email_when_enabled(self, _mock_quiet_hours, mock_dispatch_email):
        result = AdminNotificationService.send(
            user=self.user,
            message="Test notification message",
            category="general",
            notification_type="system",
            related_object_id=10,
        )

        mock_dispatch_email.assert_called_once_with(
            user=self.user,
            message="Test notification message",
            subject=None,
        )

        self.assertEqual(Notification.objects.count(), 1)
        notification = Notification.objects.first()
        self.assertEqual(notification.user, self.user)
        self.assertEqual(notification.message, "Test notification message")
        self.assertEqual(notification.notification_type, "system")
        self.assertEqual(notification.related_object_id, 10)

        self.assertEqual(result["sent"], ["in_app", "email"])
        self.assertEqual(set(result["blocked"]), {"sms", "push"})
        self.assertEqual(result["reason"]["sms"], "master_switch")
        self.assertEqual(result["reason"]["push"], "master_switch")

    @patch("jobapp.notification_services.notification_service._dispatch_email")
    @patch("jobapp.notification_services.notification_service._is_quiet_hours", return_value=True)
    def test_send_blocks_email_during_quiet_hours(self, _mock_quiet_hours, mock_dispatch_email):
        result = AdminNotificationService.send(
            user=self.user,
            message="Quiet hours test message",
            category="general",
        )

        mock_dispatch_email.assert_not_called()

        self.assertEqual(Notification.objects.count(), 1)
        self.assertIn("in_app", result["sent"])
        self.assertIn("email", result["blocked"])
        self.assertEqual(result["reason"]["email"], "quiet_hours")

    @patch("jobapp.notification_services.notification_service._route_channel")
    def test_send_force_channels_bypasses_master_and_category_switches(self, mock_route_channel):
        NotificationChannelSettings.objects.filter(pk=1).update(
            email_notif=False,
            inapp_notif=False,
        )
        NotificationConfig.objects.filter(category="general").update(
            email=False,
            in_app=False,
        )

        result = AdminNotificationService.send(
            user=self.user,
            message="Force channel message",
            category="general",
            force_channels=["email", "in_app"],
        )

        self.assertEqual(result["sent"], ["email", "in_app"])
        self.assertEqual(result["blocked"], [])
        self.assertEqual(result["reason"], {})
        self.assertEqual(mock_route_channel.call_count, 2)
