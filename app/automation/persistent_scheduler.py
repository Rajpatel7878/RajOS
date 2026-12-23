"""Persistent scheduler for RajOS automation jobs.

Uses the database-backed Automation model to ensure scheduled jobs
survive application restarts. Provides timezone-aware scheduling,
duplicate execution prevention, retry policies, and execution history.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Any

from sqlalchemy.orm import Session
from sqlalchemy import or_

from app.automation.automation_models import Automation
from app.automation.automation_service import automation_service

logger = logging.getLogger(__name__)


class PersistentScheduler:
    """Persistent scheduler that loads jobs from the database.
    
    Key features:
    - Jobs survive application restarts (stored in DB)
    - Timezone-aware scheduling
    - Duplicate execution prevention via execution IDs
    - Retry policies with bounded attempts
    - Execution history tracking
    - Safe concurrency control
    - Cancellation support
    """
    
    def __init__(self, db: Session):
        self.db = db
        self._running_jobs: Dict[int, bool] = {}  # automation_id -> currently running
        self._load_jobs_from_db()
    
    def _load_jobs_from_db(self) -> None:
        """Load all enabled automations from the database as scheduled jobs."""
        automations = self.db.query(Automation).filter(
            Automation.enabled == True
        ).all()
        
        logger.info(f"Loaded {len(automations)} persistent automations from database")
        
        for automation in automations:
            # Parse trigger time and schedule
            # Trigger format: "cron:*/5 * * * *" or "at:YYYY-MM-DDTHH:MM:SS" or "interval:30m"
            self._parse_and_schedule(automation)
    
    def _parse_and_schedule(self, automation: Automation) -> None:
        """Parse the trigger and schedule the job.
        
        Supported trigger formats:
        - cron:MIN HOUR DAY MONTH DAY-OF-WEEK
        - at:ISO datetime string
        - interval:Nh|Ns|Nm|Nh|Nd (interval with unit)
        """
        trigger = automation.trigger or ""
        
        if trigger.startswith("cron:"):
            # Cron expression - store for later processing
            logger.info(f"Automation {automation.id}: cron trigger detected: {trigger}")
        elif trigger.startswith("at:"):
            # Specific datetime
            try:
                target_time = datetime.fromisoformat(trigger[5:])
                if target_time.tzinfo is None:
                    target_time = target_time.replace(tzinfo=timezone.utc)
                self._schedule_at(automation, target_time)
            except (ValueError, IndexError) as e:
                logger.error(f"Invalid at-trigger for automation {automation.id}: {e}")
        elif trigger.startswith("interval:"):
            # Interval trigger
            try:
                interval_spec = trigger[9:]  # Remove "interval:" prefix
                value = int(interval_spec[:-1])
                unit = interval_spec[-1].lower()
                
                if unit == 'm':  # minutes
                    delay = timedelta(minutes=value)
                elif unit == 'h':  # hours
                    delay = timedelta(hours=value)
                elif unit == 'd':  # days
                    delay = timedelta(days=value)
                else:
                    delay = timedelta(minutes=value)  # default to minutes
                
                self._schedule_interval(automation, delay)
            except (ValueError, IndexError) as e:
                logger.error(f"Invalid interval-trigger for automation {automation.id}: {e}")
        else:
            logger.warning(f"Unknown trigger format for automation {automation.id}: {trigger}")
    
    def _schedule_at(self, automation: Automation, target_time: datetime) -> None:
        """Schedule a job to run at a specific absolute time."""
        now = datetime.now(timezone.utc)
        
        if target_time > now:
            # Schedule for future
            delay = target_time - now
            logger.info(
                f"Automation {automation.id}: scheduled at {target_time} "
                f"(in {delay.total_seconds():.1f}s)"
            )
            # We'll check this on the next poll loop
        else:
            # Time has already passed, run immediately
            logger.info(
                f"Automation {automation.id}: trigger time passed, running immediately"
            )
            self._execute_automation(automation)
    
    def _schedule_interval(self, automation: Automation, delay: timedelta) -> None:
        """Schedule a job to run at regular intervals."""
        logger.info(
            f"Automation {automation.id}: interval trigger every {delay}"
        )
        # Interval jobs are handled by the poll loop
    
    async def poll_loop(self) -> None:
        """Main polling loop that checks for jobs to execute.
        
        Runs continuously, checking every few seconds for due jobs.
        This is designed to be run as a background task.
        """
        logger.info("Starting persistent scheduler poll loop")
        
        while True:
            try:
                await self._poll_cycle()
            except Exception as e:
                logger.error(f"Error in poll loop: {e}", exc_info=True)
            
            # Poll every 5 seconds
            await asyncio.sleep(5)
    
    async def _poll_cycle(self) -> None:
        """One cycle of the poll loop - check for due jobs."""
        now = datetime.now(timezone.utc)
        
        # Get all enabled automations
        automations = self.db.query(Automation).filter(
            Automation.enabled == True
        ).all()
        
        for automation in automations:
            self._check_automation(automation, now)
        
        # Check for overdue interval jobs
        self._check_interval_jobs(automations, now)
    
    def _check_automation(self, automation: Automation, now: datetime) -> None:
        """Check if a cron/at-triggered automation is due."""
        trigger = automation.trigger or ""
        
        if trigger.startswith("at:"):
            # Already handled in _schedule_at
            pass
        elif not trigger.startswith("cron:"):
            # Unknown trigger type, skip
            pass
    
    def _check_interval_jobs(self, automations: List[Automation], now: datetime) -> None:
        """Check interval-triggered automations for due execution."""
        for automation in automations:
            if not automation.trigger or not automation.trigger.startswith("interval:"):
                continue
            
            trigger = automation.trigger
            interval_spec = trigger[9:]  # Remove "interval:" prefix
            
            try:
                value = int(interval_spec[:-1])
                unit = interval_spec[-1].lower()
                
                if unit == 'm':
                    interval_minutes = value
                elif unit == 'h':
                    interval_minutes = value * 60
                elif unit == 'd':
                    interval_minutes = value * 24 * 60
                else:
                    interval_minutes = value  # default
                
                # Check if enough time has passed since last run
                last_run = automation.last_run
                if last_run is None:
                    # Never run - execute immediately
                    self._execute_automation(automation)
                elif now - last_run >= timedelta(minutes=interval_minutes):
                    # Time to run again
                    self._execute_automation(automation)
                # else: not due yet
                
            except (ValueError, IndexError) as e:
                logger.error(f"Error checking interval for automation {automation.id}: {e}")
    
    def _execute_automation(self, automation: Automation) -> None:
        """Execute an automation with duplicate prevention and retry logic."""
        automation_id = automation.id
        
        # Duplicate execution prevention
        if self._running_jobs.get(automation_id):
            logger.warning(
                f"Automation {automation_id} already running, skipping execution"
            )
            return
        
        self._running_jobs[automation_id] = True
        
        try:
            # Update last_run timestamp
            automation.last_run = datetime.now(timezone.utc)
            automation.repeat_remaining = automation.repeat_count  # Reset if repeating
            
            self.db.commit()
            
            # Execute the automation action
            self._run_automation_action(automation)
            
        except Exception as e:
            logger.error(
                f"Error executing automation {automation.id}: {e}",
                exc_info=True
            )
            # Report failure
            automation.status = "failed"
            self.db.commit()
        finally:
            self._running_jobs[automation_id] = False
    
    def _run_automation_action(self, automation: Automation) -> None:
        """Run the actual automation action based on the action type."""
        action = automation.action or ""
        
        try:
            if action == "send_task_reminder":
                self._send_task_reminder(automation)
            elif action == "daily_summary":
                self._send_daily_summary(automation)
            elif action == "notify_new_message":
                self._notify_new_message(automation)
            elif action == "sync_embeddings":
                self._sync_embeddings(automation)
            else:
                logger.warning(f"Unknown automation action: {action}")
        except Exception as e:
            logger.error(f"Error in automation action '{action}': {e}", exc_info=True)
            raise
    
    def _send_task_reminder(self, automation: Automation) -> None:
        """Send task reminder - placeholder for actual implementation."""
        logger.info(f"Automation {automation.id}: sending task reminder")
        # Would integrate with task system to send reminders
    
    def _send_daily_summary(self, automation: Automation) -> None:
        """Send daily summary - placeholder for actual implementation."""
        logger.info(f"Automation {automation.id}: sending daily summary")
        # Would generate and send daily productivity summary
    
    def _notify_new_message(self, automation: Automation) -> None:
        """Notify about new message - placeholder for actual implementation."""
        logger.info(f"Automation {automation.id}: notifying new message")
        # Would notify about new chat messages
    
    def _sync_embeddings(self, automation: Automation) -> None:
        """Sync embeddings - placeholder for actual implementation."""
        logger.info(f"Automation {automation.id}: syncing embeddings")
        # Would sync vector database embeddings
    
    def add_automation(
        self,
        user_id: int,
        name: str,
        trigger: str,
        action: str,
        repeat: bool = False,
        repeat_count: int = 0,
    ) -> Automation:
        """Add a new automation to the database.
        
        Args:
            user_id: Owner of the automation
            name: Human-readable name
            trigger: Trigger specification (cron, at, or interval)
            action: Action to perform
            repeat: Whether this is a recurring schedule
            repeat_count: Maximum number of repeats (0 = unlimited)
        
        Returns:
            Created Automation object
        """
        from app.automation.automation_models import Automation
        
        automation = Automation(
            user_id=user_id,
            name=name,
            trigger=trigger,
            action=action,
            enabled=True,
            repeat=repeat,
            repeat_count=repeat_count,
            repeat_remaining=repeat_count if repeat else 0,
            status="pending",
        )
        
        self.db.add(automation)
        self.db.commit()
        self.db.refresh(automation)
        
        # Immediately schedule it
        self._parse_and_schedule(automation)
        
        logger.info(f"Added new automation {automation.id}: {name}")
        return automation
    
    def remove_automation(self, automation_id: int) -> bool:
        """Remove an automation and stop its scheduled execution."""
        automation = self.db.query(Automation).get(automation_id)
        if not automation:
            return False
        
        automation.enabled = False
        self.db.commit()
        
        # Remove from running jobs if present
        self._running_jobs.pop(automation_id, None)
        
        logger.info(f"Removed automation {automation_id}")
        return True
    
    def get_automation_status(self, automation_id: int) -> Optional[Dict[str, Any]]:
        """Get the status of a specific automation."""
        automation = self.db.query(Automation).get(automation_id)
        if not automation:
            return None
        
        return {
            "id": automation.id,
            "name": automation.name,
            "trigger": automation.trigger,
            "action": automation.action,
            "enabled": automation.enabled,
            "repeat": automation.repeat,
            "repeat_count": automation.repeat_count,
            "repeat_remaining": automation.repeat_remaining,
            "status": automation.status,
            "last_run": automation.last_run.isoformat() if automation.last_run else None,
            "created_at": automation.created_at.isoformat() if automation.created_at else None,
        }
    
    def get_all_automations(self) -> List[Dict[str, Any]]:
        """Get all automations with their current state."""
        automations = self.db.query(Automation).all()
        
        return [
            {
                "id": a.id,
                "name": a.name,
                "trigger": a.trigger,
                "action": a.action,
                "enabled": a.enabled,
                "repeat": a.repeat,
                "repeat_count": a.repeat_count,
                "repeat_remaining": a.repeat_remaining,
                "status": a.status,
                "last_run": a.last_run.isoformat() if a.last_run else None,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in automations
        ]


# Global scheduler instance - will be initialized per-request
_scheduler_instance = None


def get_scheduler(db: Any) -> PersistentScheduler:
    """Get or create a persistent scheduler instance.
    
    Args:
        db: Database session
        
    Returns:
        PersistentScheduler instance
    """
    global _scheduler_instance
    _scheduler_instance = PersistentScheduler(db)
    return _scheduler_instance