"""The backup that is downloaded in Settings: the whole database in one file."""

from datetime import date


def backup_file_name(today: date) -> str:
    return f"daily-recall-backup-{today.isoformat()}.db"
