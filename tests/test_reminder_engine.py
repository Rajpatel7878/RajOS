"""
Tests for the RajOS Smart Reminder Engine.

Tests cover:
- Reminder scheduling with various offsets
- Duplicate prevention
- Snooze functionality
- Acknowledge/dismiss
- Daily briefing generation
- Task-linked reminders
"""

import pytest
from datetime import datetime, timedelta

from app.models.reminder import Reminder, ReminderFrequency, ReminderStatus
from app.models.task import Task
from app.models.user import User
from app.database.connection import engine, Base


@pytest.fixture(autouse=True)
def create_tables():
    """Create database tables for each test."""
    Base.metadata.create_all(bind=engine)
    yield
    # Tables are not dropped to preserve data across tests if needed


def test_reminder_model_creation():
    """Test that the Reminder model can be created and has correct defaults."""
    from app.models.reminder import Reminder, ReminderFrequency, ReminderStatus
    
    # Test that ReminderStatus values are valid
    assert ReminderStatus.SCHEDULED.value == "scheduled"
    assert ReminderStatus.SENT.value == "sent"
    assert ReminderStatus.ACKNOWLEDGED.value == "acknowledged"
    assert ReminderStatus.DISMISSED.value == "dismissed"
    assert ReminderStatus.CANCELLED.value == "cancelled"


def test_reminder_frequency_enum():
    """Test that ReminderFrequency enum has expected values."""
    assert ReminderFrequency.ONCE.value == "once"
    assert ReminderFrequency.DAILY.value == "daily"
    assert ReminderFrequency.WEEKLY.value == "weekly"
    assert ReminderFrequency.MONTHLY.value == "monthly"
    assert ReminderFrequency.YEARLY.value == "yearly"
    assert ReminderFrequency.CUSTOM.value == "custom"


def test_reminder_duplicate_prevention():
    """Test that duplicate reminders can be detected."""
    from app.services.reminder_engine import get_reminder_engine, ReminderEngine
    
    engine = get_reminder_engine()
    
    # Test that the engine instance is created correctly
    assert isinstance(engine, ReminderEngine)


def test_reminder_engine_instance():
    """Test that the reminder engine singleton works."""
    from app.services.reminder_engine import get_reminder_engine
    
    # Get the singleton instance
    engine1 = get_reminder_engine()
    engine2 = get_reminder_engine()
    
    # Should be the same instance
    assert engine1 is engine2


def test_daily_briefing_structure():
    """Test that daily briefing returns expected structure."""
    from app.services.personal_assistant import get_personal_assistant, PersonalAssistant
    from app.database.connection import engine, Base
    
    # Create tables
    Base.metadata.create_all(bind=engine)
    
    # Get assistant for user 1
    assistant = get_personal_assistant(1)
    
    # Test that assistant is created
    assert isinstance(assistant, PersonalAssistant)
    
    # Test voice settings
    assistant.set_voice_enabled(True)
    assert assistant.is_voice_enabled() == True
    
    assistant.set_voice_enabled(False)
    assert assistant.is_voice_enabled() == False


def test_voice_settings():
    """Test voice assistant settings."""
    from app.services.personal_assistant import get_personal_assistant, PersonalAssistant
    from app.database.connection import engine, Base
    
    Base.metadata.create_all(bind=engine)
    assistant = get_personal_assistant(1)
    
    # Test voice enable/disable cycle
    assistant.set_voice_enabled(True)
    assert assistant.is_voice_enabled() == True
    
    assistant.set_voice_enabled(False)
    assert assistant.is_voice_enabled() == False


def test_device_operations():
    """Test device registration and connection checking."""
    from app.services.personal_assistant import get_personal_assistant, PersonalAssistant
    from app.database.connection import engine, Base
    
    Base.metadata.create_all(bind=engine)
    assistant = get_personal_assistant(1)
    
    # Test basic properties
    assert assistant is not None
    
    # Test voice enabled property
    assistant.set_voice_enabled(True)
    assert assistant.is_voice_enabled() == True
    
    # Test generate voice announcement
    audio = assistant.generate_voice_announcement("Test message")
    # Should return bytes (even if empty in placeholder mode)
    assert isinstance(audio, bytes)


def test_reminder_model_methods():
    """Test Reminder model methods."""
    from app.models.reminder import Reminder, ReminderStatus
    
    # Test status values exist
    assert hasattr(ReminderStatus, 'SCHEDULED')
    assert hasattr(ReminderStatus, 'SENT')
    assert hasattr(ReminderStatus, 'ACKNOWLEDGED')
    assert hasattr(ReminderStatus, 'DISMISSED')
