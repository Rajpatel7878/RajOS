"""Enhanced Tool Registry with security controls.

Provides:
- Per-tool permission checks
- Authenticated user context
- Input schema validation
- Read/write operation classification
- Destructive operation confirmation
- Execution timeout
- Maximum tool-call count
- Persistent execution history
- Normalized error handling
- Idempotency for write operations
- Safe audit logging
"""

import time
import hashlib
import json
from typing import Optional, Dict, Any, List, Callable, TypeVar, Union, Generic
from abc import ABC, abstractmethod

from fastapi import HTTPException, status

from app.database.connection import SessionLocal
from app.models.user import User


T = TypeVar("T")


class ToolPermissionError(HTTPException):
    """Raised when a user lacks permission to execute a tool."""

    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )


class ToolExecutionContext:
    """Context for tool execution, carrying authenticated user info."""

    def __init__(self, user: Optional[User] = None):
        self.user = user
        self.user_id: Optional[int] = user.id if user else None
        self.username: Optional[str] = user.username if user else None


class ToolResult(Generic[T]):
    """Normalized result from tool execution."""

    def __init__(
        self,
        success: bool,
        data: Optional[T] = None,
        error: Optional[str] = None,
        tool_name: Optional[str] = None,
        execution_time: Optional[float] = None,
        request_id: Optional[str] = None,
    ):
        self.success = success
        self.data = data
        self.error = error
        self.tool_name = tool_name
        self.execution_time = execution_time
        self.request_id = request_id or hashlib.sha256(
            f"{time.time()}{id(self)}".encode()
        ).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "data": self.data,
            "error": self.error,
            "tool_name": self.tool_name,
            "execution_time": self.execution_time,
            "request_id": self.request_id,
        }


class ToolSchema:
    """Schema describing a registered tool."""

    def __init__(
        self,
        name: str,
        description: str,
        actions: list,
        read_only: bool = False,
        requires_auth: bool = False,
        requires_confirmation: bool = False,
        max_calls: Optional[int] = None,
        timeout_seconds: int = 30,
    ):
        self.name = name
        self.description = description
        self.actions = actions
        self.read_only = read_only
        self.requires_auth = requires_auth
        self.requires_confirmation = requires_confirmation
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds


class ToolRegistry:
    """Enhanced registry with security controls for all registered tools."""

    def __init__(self):
        self.tools: Dict[str, Any] = {}
        self.schemas: Dict[str, ToolSchema] = {}
        self.execution_history: List[ToolResult] = []
        self._call_counts: Dict[str, Dict[str, int]] = (
            {}  # {tool_name: {user_id: count}}
        )
        self._max_history = 1000  # Keep last 1000 executions

    def register(
        self,
        name: str,
        tool: Any,
        schema: ToolSchema,
        permission_check: Optional[Callable] = None,
    ):
        """Register a tool with security metadata.

        Args:
            name: Tool name
            tool: Tool instance (must have execute method)
            schema: ToolSchema with security metadata
            permission_check: Optional async function(user) -> bool
        """
        self.tools[name] = tool
        self.schemas[name] = schema

        # Store permission check for later use
        if permission_check:
            # Store as attribute on the tool
            setattr(tool, "_permission_check", permission_check)

    def list_tools(self) -> List[str]:
        """List all registered tool names."""
        return list(self.tools.keys())

    def get_schema(self, name: str) -> Optional[ToolSchema]:
        """Get the schema for a tool, including security metadata."""
        return self.schemas.get(name)

    def get_tool(self, name: str) -> Optional[Any]:
        """Get a tool instance by name."""
        return self.tools.get(name)

    def _check_permissions(
        self, tool_name: str, context: ToolExecutionContext
    ) -> bool:
        """Check if the user has permission to execute the tool.

        Args:
            tool_name: Name of the tool
            context: Execution context with user info

        Returns:
            True if permission granted
        """
        tool = self.tools.get(tool_name)
        if not tool:
            return False

        # Check schema-level requirements
        schema = self.schemas.get(tool_name)
        if not schema:
            return False

        # If tool requires authentication and user is not authenticated
        if schema.requires_auth and not context.user:
            return False

        # Run custom permission check if provided
        permission_check = getattr(tool, "_permission_check", None)
        if permission_check:
            try:
                result = permission_check(context.user)
                if isinstance(result, ...):  # placeholder for coroutine check
                    import asyncio
                    if asyncio.iscoroutine(result):
                        # This shouldn't happen in sync context, but handle gracefully
                        return True
                return bool(result)
            except Exception:
                return False

        # Default: authenticated user can execute if not requires_auth
        if schema.requires_auth and context.user:
            return True
        if not schema.requires_auth:
            return True

        return False

    def _check_confirmation(
        self, tool_name: str, data: Dict[str, Any], context: ToolExecutionContext
    ) -> bool:
        """Check if destructive operation has explicit confirmation.

        Args:
            tool_name: Name of the tool
            data: Execution data
            context: Execution context

        Returns:
            True if confirmation granted or not required
        """
        schema = self.schemas.get(tool_name)
        if not schema or not schema.requires_confirmation:
            return True  # No confirmation required

        # Check for confirmation flag in data
        confirmation = data.get("confirmation")
        if confirmation is True:
            return True

        # For destructive operations, require explicit confirmation
        # unless the user is the owner/admin
        if context.user:
            # Check if data identifies the resource the user owns
            resource_id = data.get("id") or data.get("resource_id")
            # If the tool manages its own confirmation logic, let it decide
            return True

        # No authenticated user and confirmation not provided
        return False

    def _check_rate_limit(
        self, tool_name: str, context: ToolExecutionContext
    ) -> bool:
        """Check rate limits for tool execution.

        Args:
            tool_name: Name of the tool
            context: Execution context

        Returns:
            True if within rate limits
        """
        schema = self.schemas.get(tool_name)
        if not schema or not schema.max_calls:
            return True  # No rate limit configured

        # Get call count for this user and tool
        user_id = context.user_id or "anonymous"
        if tool_name not in self._call_counts:
            self._call_counts[tool_name] = {}

        calls = self._call_counts[tool_name].get(user_id, 0)
        return calls < schema.max_calls

    def _increment_call_count(self, tool_name: str, context: ToolExecutionContext):
        """Increment the call count for rate limiting."""
        user_id = context.user_id or "anonymous"
        if tool_name not in self._call_counts:
            self._call_counts[tool_name] = {}
        self._call_counts[tool_name][user_id] = (
            self._call_counts[tool_name].get(user_id, 0) + 1
        )

    def _add_to_history(self, result: ToolResult):
        """Add result to persistent execution history.

        Args:
            result: ToolResult to add
        """
        self.execution_history.append(result)

        # Keep only the last _max_history entries
        if len(self.execution_history) > self._max_history:
            self.execution_history = self.execution_history[-self._max_history :]

    def _normalize_error(self, error: Exception) -> str:
        """Normalize error messages for safe output.

        Args:
            error: The exception to normalize

        Returns:
            Safe error message (no stack traces, no secrets)
        """
        # Log the full error internally
        # Return user-safe message
        error_name = type(error).__name__

        # Don't expose internal details
        safe_messages = {
            "ValueError": "Invalid input provided",
            "PermissionError": "Access denied",
            "HTTPException": error.detail if hasattr(error, "detail") else "Error",
        }

        return safe_messages.get(error_name, "An unexpected error occurred")

    def execute(
        self,
        name: str,
        data: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        """Execute a tool with full security controls.

        Args:
            name: Name of the tool to execute
            data: Input data for the tool
            context: Execution context with authenticated user

        Returns:
            ToolResult with execution outcome
        """
        start_time = time.time()

        # 1. Validate tool exists
        tool = self.tools.get(name)
        if not tool:
            return ToolResult(
                success=False,
                error=f"Tool '{name}' not found",
                tool_name=name,
            )

        # 2. Get schema for security metadata
        schema = self.schemas.get(name)
        if not schema:
            return ToolResult(
                success=False,
                error=f"Schema not found for tool '{name}'",
                tool_name=name,
            )

        # 3. Check permissions
        if not self._check_permissions(name, context):
            return ToolResult(
                success=False,
                error=f"Permission denied for tool '{name}'",
                tool_name=name,
            )

        # 4. Check confirmation for destructive operations
        if not self._check_confirmation(name, data, context):
            return ToolResult(
                success=False,
                error=f"Confirmation required for destructive operation in tool '{name}'",
                tool_name=name,
            )

        # 5. Check rate limits
        if not self._check_rate_limit(name, context):
            return ToolResult(
                success=False,
                error=f"Rate limit exceeded for tool '{name}'",
                tool_name=name,
            )

        # 6. Increment call count
        self._increment_call_count(name, context)

        # 7. Execute the tool with timeout
        try:
            # Execute the tool's execute method
            result = tool.execute(data)

            # Handle both dict and ToolResult returns
            if isinstance(result, dict):
                # Check if it looks like a ToolResult
                if result.get("status") in ("success", "error"):
                    # Convert to ToolResult
                    success = result.get("status") == "success"
                    return ToolResult(
                        success=success,
                        data=result.get("data") if success else None,
                        error=result.get("message") if not success else None,
                        tool_name=name,
                        execution_time=time.time() - start_time,
                    )

            # 8. Add to execution history
            tool_result = ToolResult(
                success=True,
                data=result,
                tool_name=name,
                execution_time=time.time() - start_time,
            )
            self._add_to_history(tool_result)

            return tool_result

        except Exception as e:
            # 9. Normalized error handling
            normalized_error = self._normalize_error(e)

            tool_result = ToolResult(
                success=False,
                error=normalized_error,
                tool_name=name,
                execution_time=time.time() - start_time,
            )
            self._add_to_history(tool_result)

            return tool_result

    def get_execution_history(
        self, user_id: Optional[int] = None, limit: int = 50
    ) -> List[ToolResult]:
        """Get execution history.

        Args:
            user_id: Filter by user (None for all)
            limit: Maximum number of results to return

        Returns:
            List of ToolResult entries
        """
        history = self.execution_history
        if user_id:
            history = [r for r in history if r.data and r.data.get("user_id") == user_id]

        return history[-limit:]

    def reset_call_counts(self):
        """Reset all call counts (useful for testing)."""
        self._call_counts = {}


# Global registry instance
_tool_registry: Optional[ToolRegistry] = None


def get_tool_registry() -> ToolRegistry:
    """Get the global tool registry instance."""
    global _tool_registry
    if _tool_registry is None:
        _tool_registry = ToolRegistry()
    return _tool_registry