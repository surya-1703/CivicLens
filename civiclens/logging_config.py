import json
import logging
import re
from datetime import datetime, timezone

from flask import g, has_request_context, request

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "csrf",
    "api_key",
    "apikey",
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def redact_sensitive(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
                cleaned[key] = "[REDACTED]"
            else:
                cleaned[key] = redact_sensitive(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, str):
        return _EMAIL_RE.sub("[EMAIL]", value)
    return value


class JsonLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        if has_request_context():
            payload["method"] = request.method
            payload["path"] = request.path
            request_id = getattr(g, "request_id", None)
            if request_id:
                payload["request_id"] = request_id
        event = getattr(record, "event", None)
        if event:
            payload["event"] = event
        context = getattr(record, "context", None)
        if isinstance(context, dict):
            payload["context"] = redact_sensitive(context)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class RedactingTextFormatter(logging.Formatter):
    def format(self, record):
        formatted = super().format(record)
        return _EMAIL_RE.sub("[EMAIL]", formatted)


def configure_logging(app):
    level_name = str(app.config.get("LOG_LEVEL") or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    log_format = str(app.config.get("LOG_FORMAT") or "").lower()
    if not log_format:
        log_format = "json" if app.config.get("APP_ENV") == "production" else "text"

    handler = logging.StreamHandler()
    handler.setLevel(level)
    if log_format == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(
            RedactingTextFormatter(
                "[%(asctime)s] %(levelname)s in %(name)s: %(message)s"
            )
        )

    app.logger.handlers.clear()
    app.logger.addHandler(handler)
    app.logger.setLevel(level)
    app.logger.propagate = False


def log_event(logger, level, event, message, **context):
    logger.log(
        level,
        message,
        extra={"event": event, "context": redact_sensitive(context)},
    )
