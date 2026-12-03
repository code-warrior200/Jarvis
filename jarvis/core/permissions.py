"""Permission model for Jarvis AI commands."""

from enum import Enum, auto

class PermissionTier(Enum):
    READ_ONLY = auto()  # Safe, no side effects
    LOW_RISK = auto()   # Local app control, no data loss
    CONFIRM_REQUIRED = auto()  # Destructive, security-sensitive, or data-altering

# Command risk mapping
COMMAND_PERMISSIONS = {
    "weather_command": PermissionTier.READ_ONLY,
    "calendar_command": PermissionTier.READ_ONLY, # Listing
    "add_calendar_event": PermissionTier.CONFIRM_REQUIRED, # Data change
    "reminder_command": PermissionTier.READ_ONLY, # Listing
    "add_reminder": PermissionTier.CONFIRM_REQUIRED, # Data change
    "open_app": PermissionTier.LOW_RISK,
    "volume_command": PermissionTier.LOW_RISK,
    "brightness_command": PermissionTier.LOW_RISK,
    "lock_screen_command": PermissionTier.CONFIRM_REQUIRED,
    "sleep_command": PermissionTier.CONFIRM_REQUIRED,
    "system_info_command": PermissionTier.READ_ONLY,
    "tell_joke": PermissionTier.READ_ONLY,
    "say_time": PermissionTier.READ_ONLY,
    "say_date": PermissionTier.READ_ONLY,
    "small_talk": PermissionTier.READ_ONLY,
    "show_help": PermissionTier.READ_ONLY,
    "search_web": PermissionTier.READ_ONLY,
    "face_command": PermissionTier.LOW_RISK,
    "minimize_app": PermissionTier.LOW_RISK,
    "maximize_app": PermissionTier.LOW_RISK,
    "close_app": PermissionTier.CONFIRM_REQUIRED,
    "focus_app": PermissionTier.LOW_RISK,
    "list_open_windows": PermissionTier.READ_ONLY,
    "remember_fact": PermissionTier.CONFIRM_REQUIRED,
    "list_memories": PermissionTier.READ_ONLY,
    "forget_fact": PermissionTier.CONFIRM_REQUIRED,
    "clear_memories": PermissionTier.CONFIRM_REQUIRED,
    "update_profile": PermissionTier.CONFIRM_REQUIRED,
}

def get_permission_tier(command_name: str) -> PermissionTier:
    """Get the permission tier for a given command."""
    return COMMAND_PERMISSIONS.get(command_name, PermissionTier.CONFIRM_REQUIRED)
