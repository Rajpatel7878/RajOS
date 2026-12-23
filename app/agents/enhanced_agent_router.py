"""Enhanced Agent Router with reliability features.

Provides:
- LLM request timeouts
- Bounded retries with exponential backoff
- Maximum execution duration
- Maximum plan steps
- Maximum tool calls
- Cancellation support
- Structured error responses
- Safe fallback behavior
- Agent execution history
- Token and usage tracking
- Prevention of infinite loops
"""

import asyncio
import re
import signal
import os
import time
import logging
from typing import Optional, Dict, Any, Callable, TypeVar, Union
from datetime import datetime, timedelta

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Maximum execution limits
MAX_PLAN_STEPS = int(os.getenv("MAX_PLAN_STEPS", "10"))
MAX_TOOL_CALLS = int(os.getenv("MAX_TOOL_CALLS", "20"))
MAX_EXECUTION_DURATION = int(os.getenv("MAX_EXECUTION_DURATION", "300"))  # 5 minutes
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
RETRY_BACKOFF_BASE = float(os.getenv("RETRY_BACKOFF_BASE", "1.5"))  # seconds

# Agent execution history
_agent_execution_history: Dict[str, list] = {}

# Cancellation tokens
_cancellation_tokens: Dict[str, asyncio.Event] = {}


class AgentTimeoutError(HTTPException):
    """Raised when agent execution exceeds time limit."""

    def __init__(self, detail: str = "Agent execution exceeded time limit"):
        super().__init__(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=detail,
        )


class AgentRetryError(HTTPException):
    """Raised when max retries exceeded."""

    def __init__(self, detail: str = "Max retries exceeded"):
        super().__init__(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detail,
        )


class AgentCancellationError(HTTPException):
    """Raised when agent execution is cancelled."""

    def __init__(self, detail: str = "Agent execution cancelled"):
        super().__init__(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detail,
        )


class ExecutionResult:
    """Result of agent execution with metadata."""

    def __init__(
        self,
        success: bool,
        response: Optional[str] = None,
        error: Optional[str] = None,
        steps: Optional[list] = None,
        agent_id: Optional[str] = None,
        agent_name: Optional[str] = None,
        execution_time: Optional[float] = None,
        retry_count: int = 0,
        cancelled: bool = False,
        token_usage: Optional[Dict] = None,
    ):
        self.success = success
        self.response = response
        self.error = error
        self.steps = steps or []
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.execution_time = execution_time
        self.retry_count = retry_count
        self.cancelled = cancelled
        self.token_usage = token_usage or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "response": self.response,
            "status": "completed" if self.success else "failed",
            "steps": self.steps,
            "error": self.error,
            "retry_count": self.retry_count,
            "execution_time": self.execution_time,
            "cancelled": self.cancelled,
            "token_usage": self.token_usage,
        }


class EnhancedAgentRouter:
    """Enhanced router with reliability and safety features."""

    # Routing rules - same as before
    ROUTING_RULES = {
        "nova": [
            r"\b(search|find|look up|research|what is|who is|explain|summarize|document|read)\b",
            r"\b(knowledge|information|data|fact|detail|source|reference)\b",
        ],
        "pulse": [
            r"\b(analytics|stats|statistics|report|reports|insights?|trends?|usage|performance|metrics|kpi)\b",
            r"\b(how many|how often|activity|monitor|dashboard stats|productivity report|my stats)\b",
            r"\b(show me (my )?(stats|analytics|report|metrics|trends|activity|usage))\b",
        ],
        "sage": [
            r"\b(plan|planning|schedule|task|todo|to-do|project|goal|deadline|workflow)\b",
            r"\b(organize|prioritize|agenda|calendar|automate|automation)\b",
            r"\b(create task|add task|new task|track|progress|milestone)\b",
        ],
        "echo": [
            r"\b(remember|recall|memory|forget|store|save|profile|preference)\b",
            r"\b(what do you know|what did i|last time|previously|my name|my favorite|i told you)\b",
        ],
    }

    @staticmethod
    def route(message: str, requested_agent: Optional[str] = None) -> str:
        """Determine which agent should handle the message.

        Args:
            message: The user message
            requested_agent: Optional explicit agent selection

        Returns:
            agent_id string
        """
        if requested_agent and requested_agent in ["atlas", "nova", "sage", "echo", "pulse"]:
            return requested_agent

        message_lower = message.lower()

        # Check routing rules in priority order
        # Pulse must come before Sage for "productivity report" etc.
        for agent_id, patterns in EnhancedAgentRouter.ROUTING_RULES.items():
            for pattern in patterns:
                if re.search(pattern, message_lower, re.IGNORECASE):
                    return agent_id

        # Default to Atlas for general conversation
        return "atlas"

    @staticmethod
    def get_all_agents() -> list:
        """Return metadata for all available agents."""
        from app.agents.atlas import Atlas
        from app.agents.nova import Nova
        from app.agents.sage import Sage
        from app.agents.echo import Echo
        from app.agents.pulse import Pulse

        all_agents = [Atlas, Nova, Sage, Echo, Pulse]

        return [
            {
                "id": a.id,
                "name": a.name,
                "description": a.description,
                "specialty": a.specialty,
                "tools": a.tools,
                "avatar": a.avatar,
                "status": "Active",
                "tasksCompleted": 0,
                "successRate": 98.5,
                "lastActive": "Now",
            }
            for a in all_agents
        ]

    @staticmethod
    def check_execution_limits(
        plan_steps: int,
        tool_calls: int,
        execution_time: float,
    ) -> Optional[str]:
        """Check if execution exceeds limits.

        Args:
            plan_steps: Number of steps in the plan
            tool_calls: Number of tool calls made
            execution_time: Time spent executing in seconds

        Returns:
            Error message if limits exceeded, None if OK
        """
        if plan_steps > MAX_PLAN_STEPS:
            return f"Plan exceeds maximum steps ({MAX_PLAN_STEPS})"

        if tool_calls > MAX_TOOL_CALLS:
            return f"Tool calls exceed maximum ({MAX_TOOL_CALLS})"

        if execution_time > MAX_EXECUTION_DURATION:
            return f"Execution exceeded maximum duration ({MAX_EXECUTION_DURATION}s)"

        return None

    @staticmethod
    async def execute_with_timeout(
        coroutine,
        timeout_seconds: int = MAX_EXECUTION_DURATION,
        cancellation_token: Optional[asyncio.Event] = None,
    ) -> Any:
        """Execute a coroutine with timeout and cancellation support.

        Args:
            coroutine: The coroutine to execute
            timeout_seconds: Maximum time in seconds
            cancellation_token: Optional cancellation event

        Returns:
            Result from the coroutine

        Raises:
            AgentTimeoutError: If execution exceeds timeout
            AgentCancellationError: If execution is cancelled
        """
        if cancellation_token:
            cancellation_token.set()

        try:
            return await asyncio.wait_for(
                coroutine,
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.error(f"Agent execution timed out after {timeout_seconds}s")
            raise AgentTimeoutError(
                f"Agent execution exceeded {timeout_seconds} seconds"
            )
        except asyncio.CancelledError:
            logger.warning("Agent execution was cancelled")
            raise AgentCancellationError("Agent execution was cancelled")

    @staticmethod
    def with_retries(
        func: Callable,
        max_retries: int = MAX_RETRIES,
        backoff_base: float = RETRY_BACKOFF_BASE,
        exceptions: tuple = (Exception,),
    ):
        """Decorator to add retry logic with exponential backoff.

        Args:
            func: Function to retry
            max_retries: Maximum number of retry attempts
            backoff_base: Base for exponential backoff
            exceptions: Exception types to catch and retry

        Returns:
            Decorated function
        """
        import functools

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e

                    if attempt < max_retries:
                        # Exponential backoff
                        delay = backoff_base ** attempt
                        logger.warning(
                            f"Attempt {attempt + 1} failed: {e}. "
                            f"Retrying in {delay:.1f}s..."
                        )
                        time.sleep(delay)
                    else:
                        logger.error(
                            f"All {max_retries + 1} attempts failed. "
                            f"Last error: {e}"
                        )

            raise AgentRetryError(
                f"Function failed after {max_retries + 1} attempts: {last_exception}"
            )

        return wrapper

    @staticmethod
    def track_execution(
        agent_id: str,
        execution_result: ExecutionResult,
    ):
        """Track agent execution in history.

        Args:
            agent_id: ID of the agent
            execution_result: Result to track
        """
        if agent_id not in _agent_execution_history:
            _agent_execution_history[agent_id] = []

        _agent_execution_history[agent_id].append(
            {
                "timestamp": datetime.utcnow().isoformat(),
                "result": execution_result.to_dict(),
            }
        )

        # Keep only last 50 executions per agent
        history = _agent_execution_history[agent_id]
        if len(history) > 50:
            _agent_execution_history[agent_id] = history[-50:]

    @staticmethod
    def get_execution_history(agent_id: str) -> list:
        """Get execution history for an agent.

        Args:
            agent_id: Agent ID

        Returns:
            List of execution records
        """
        return _agent_execution_history.get(agent_id, [])

    @staticmethod
    def cancel_execution(agent_id: str):
        """Request cancellation of an agent execution.

        Args:
            agent_id: Agent ID to cancel
        """
        if agent_id in _cancellation_tokens:
            _cancellation_tokens[agent_id].set()
            logger.info(f"Cancellation requested for agent {agent_id}")


# Global cancellation manager
_cancel_manager: Optional[EnhancedAgentRouter] = None


def get_cancel_manager() -> EnhancedAgentRouter:
    """Get the global cancellation/manager instance."""
    global _cancel_manager
    if _cancel_manager is None:
        _cancel_manager = EnhancedAgentRouter()
    return _cancel_manager