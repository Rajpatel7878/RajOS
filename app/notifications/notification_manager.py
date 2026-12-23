from app.notifications.push_service import PushService


class NotificationManager:
    """Legacy notification helper.

    SMS delivery was removed. Reminders are delivered as local Android
    notifications (with optional local TextToSpeech) and by push/FCM.
    """

    def __init__(self):
        self.push = PushService()

    def send_task_reminder(self, user, message):
        if not getattr(user, "notifications_enabled", False):
            return {"status": "notifications disabled"}
        return {
            "push": self.push.send_notification(
                getattr(user, "device_id", None),
                message
            )
        }
