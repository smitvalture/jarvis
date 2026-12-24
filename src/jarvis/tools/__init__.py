"""Importing this package registers every tool."""

from . import (  # noqa: F401
    browser, comms, computer, desktop, extra, files, media, shell, system,
    memory_tools, scheduler_tools, vision_tools, file_tools, clipboard_tools,
    skill_tools, agent_tools, homeassistant_tools, telegram_tools, dev_tools, security_tools,
    digest_tools, preset_tools,
    buffer_tools, revenucat_tools, chrome_tools, mcp_catalogue_tools, gods_eye_tools, voice_call_tools,
    weather_tools, youtube_tools, settings_tools, file_processor_tools,
    flight_tools, project_tools, routine_tools, timer_tools, note_tools,
    research_tools, verification_tools, search_tools, quick_settings_tools,
    background_task_tools, regulatory_tools, uat_tools, case_tools, intake_tools,
    conversation_tools, persona_tools,
    music_tools, ambient_tools, sentinel_tools, focus_tools,
    credential_tools, fitness_tools, workflow_tools,
    scratchpad_tools, codereview_tools, incident_tools,
    privacy_tools, clipboard_manager_tools, imagegen_tools, screenshot_tools,
    action_history_tools, dryrun_tools,
    community_catalogue_tools,
    whatsapp_tools, invoice_tools, runbook_tools, knowledge_tools, health_tools,
    briefing_tools, inbox_tools, situation_tools, dashboard_tools,
    voice_memo_tools, digital_human_tools, relevance, todo_tools, model_tools, calendar_tools,
    traffic_tools, work_tools, tidy_tools, laptop_tools,
)
from .registry import REGISTRY, Tool, ToolError, schemas

__all__ = ["REGISTRY", "Tool", "ToolError", "schemas"]
