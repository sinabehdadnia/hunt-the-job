"""Local Web GUI package for Hunt the Job."""

from src.web.runs import LOCAL_TASKS, PROVIDER_LABELS, RunManager, default_pipeline, provider_label, run_board_search
from src.web.server import ASSETS_DIR, PAGE_PATH, GuiServer, Handler, serve
from src.web.views import (
    FILE_COLUMNS,
    MAX_BODY,
    MAX_FIELD,
    MAX_UPLOAD_BODY,
    hint_suggestions,
    job_view,
    list_inbox_cards,
    list_jobs,
    parse_delete_payload,
    parse_job_update,
    parse_run_payload,
    parse_search_payload,
    safe_file,
)

__all__ = [
    "ASSETS_DIR",
    "FILE_COLUMNS",
    "LOCAL_TASKS",
    "MAX_BODY",
    "MAX_FIELD",
    "MAX_UPLOAD_BODY",
    "PAGE_PATH",
    "PROVIDER_LABELS",
    "GuiServer",
    "Handler",
    "RunManager",
    "default_pipeline",
    "hint_suggestions",
    "job_view",
    "list_inbox_cards",
    "list_jobs",
    "parse_delete_payload",
    "parse_job_update",
    "parse_run_payload",
    "parse_search_payload",
    "provider_label",
    "run_board_search",
    "safe_file",
    "serve",
]
