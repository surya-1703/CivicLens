import re

from email_validator import EmailNotValidError, validate_email


PHONE_PATTERN = re.compile(r"^\+?[0-9().\-\s]{7,30}$")


def normalize_email(value):
    if not isinstance(value, str):
        return None
    try:
        return validate_email(value.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return None
