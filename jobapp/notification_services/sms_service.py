from __future__ import annotations

import logging


logger = logging.getLogger(__name__)


class SMSService:
    @staticmethod
    def send(user, message: str) -> bool:
        """
        Placeholder SMS dispatcher.

        Keeps notification flow stable in environments where an external
        SMS provider is not configured yet.
        """
        phone = getattr(user, "phone", None)
        if not phone:
            logger.info("SMSService: user %s has no phone number.", getattr(user, "id", "unknown"))
            return False

        logger.info("SMSService: SMS queued for user %s (%s).", user.id, phone)
        return True
