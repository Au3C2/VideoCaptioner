# coding: utf-8
import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import requests
from PyQt5.QtCore import QObject, QVersionNumber, pyqtSignal

from videocaptioner.config import VERSION
from videocaptioner.core.utils.cache import get_version_state_cache
from videocaptioner.core.utils.logger import setup_logger

logger = setup_logger("version_checker")

RELEASES_FEED = "https://github.com/Au3C2/VideoCaptioner/releases.atom"
TAGS_FEED = "https://github.com/Au3C2/VideoCaptioner/tags.atom"
ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}
USER_AGENT = "VideoCaptioner-fork"


def _version_number(tag: str) -> QVersionNumber:
    """Parse a release tag, ignoring local/pre-release suffixes."""
    base = tag.lstrip("v").split("+", 1)[0].split("-", 1)[0]
    parsed = QVersionNumber.fromString(base)
    # PyQt5 returns (QVersionNumber, suffix) for this API.
    return parsed[0] if isinstance(parsed, tuple) else parsed


def _select_latest_tag(tags: list[str]) -> str:
    """Return the highest stable semver tag, e.g. ``v1.4.4``."""
    candidates = []
    for name in tags:
        if not name.startswith("v"):
            continue
        base = name.lstrip("v").split("+", 1)[0]
        if "-" in base:
            # Skip pre-release tags such as v1.5.0-beta.
            continue
        version = _version_number(name)
        if not version.isNull():
            candidates.append((version, name))
    if not candidates:
        return ""
    return max(candidates, key=lambda item: item[0])[1]


def _html_to_text(content: str) -> str:
    """Strip release-note HTML so it can be shown in a message box."""
    text = re.sub(r"<[^>]+>", "", content or "")
    text = html.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_atom(content: bytes) -> list[dict]:
    """Return Atom entries as title/link/content dictionaries."""
    root = ET.fromstring(content)
    entries = []
    for entry in root.findall("a:entry", ATOM_NS):
        link_element = entry.find("a:link", ATOM_NS)
        entries.append(
            {
                "title": entry.findtext("a:title", default="", namespaces=ATOM_NS),
                "link": link_element.get("href", "") if link_element is not None else "",
                "content": entry.findtext("a:content", default="", namespaces=ATOM_NS),
            }
        )
    return entries


class VersionChecker(QObject):
    """Version checker"""

    newVersionAvailable = pyqtSignal(str, bool, str, str)
    announcementAvailable = pyqtSignal(str)
    checkCompleted = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.current_version = VERSION
        self.latest_version = VERSION
        self.update_info = ""
        self.update_required = False
        self.download_url = ""
        self.announcement = {}

        self.cache = get_version_state_cache()

    def get_latest_version_info(self) -> dict:
        """Fetch the newest tag and release notes from this fork's Atom feeds."""
        try:
            release_response = requests.get(
                RELEASES_FEED, headers={"User-Agent": USER_AGENT}, timeout=10
            )
            release_response.raise_for_status()
            release_entries = _parse_atom(release_response.content)
            releases = {entry["title"]: entry for entry in release_entries}

            tags: list[str] = []
            try:
                tag_response = requests.get(
                    TAGS_FEED, headers={"User-Agent": USER_AGENT}, timeout=10
                )
                tag_response.raise_for_status()
                tags = [entry["title"] for entry in _parse_atom(tag_response.content)]
            except (requests.RequestException, ET.ParseError):
                tags = []

            # Prefer published releases; tags without a release may still be
            # drafts and are not a valid update target for end users.
            latest_tag = _select_latest_tag(list(releases))
            if not latest_tag:
                latest_tag = _select_latest_tag(tags)
            if not latest_tag:
                return {}

            release = releases.get(latest_tag, {})
            self.latest_version = latest_tag
            self.update_required = False
            self.update_info = _html_to_text(release.get("content", ""))
            self.download_url = release.get(
                "link",
                f"https://github.com/Au3C2/VideoCaptioner/releases/tag/{latest_tag}",
            )
            self.announcement = {}

            logger.info("Successfully fetched version info: %s", self.latest_version)
            return {
                "latest_version": self.latest_version,
                "update_required": self.update_required,
                "update_info": self.update_info,
                "download_url": self.download_url,
                "announcement": self.announcement,
            }

        except (requests.RequestException, ET.ParseError, ValueError, TypeError):
            return {}

    def has_new_version(self) -> bool:
        """Check if new version is available"""
        try:
            latest_ver = self.latest_version.lstrip("v")
            current_ver = self.current_version.lstrip("v")

            latest_ver_num = QVersionNumber.fromString(latest_ver)
            current_ver_num = QVersionNumber.fromString(current_ver)

            if latest_ver_num > current_ver_num:
                logger.info(
                    "New version found: %s (current: %s)",
                    self.latest_version,
                    self.current_version,
                )
                self.newVersionAvailable.emit(
                    self.latest_version,
                    self.update_required,
                    self.update_info,
                    self.download_url,
                )
                return True

        except Exception as e:
            logger.error("Version comparison failed: %s", str(e))

        return False

    def check_announcement(self) -> None:
        """Check and show announcement"""
        ann = self.announcement
        if not ann.get("enabled", False):
            return

        content = ann.get("content", "")
        if not content:
            return

        announcement_id = (
            hashlib.sha256(content.encode("utf-8")).hexdigest()
            + "_"
            + datetime.today().strftime("%Y-%m-%d")
        )

        settings_key = f"announcement/shown_{announcement_id}"
        if self.cache.get(settings_key, default=False):
            return

        start_date_str = ann.get("start_date")
        end_date_str = ann.get("end_date")
        if not start_date_str or not end_date_str:
            return

        try:
            start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
            today = datetime.today().date()

            if start_date <= today <= end_date:
                self.cache.set(settings_key, True, expire=30 * 60 * 24)
                self.announcementAvailable.emit(content)

        except ValueError as e:
            logger.error("Announcement date format error: %s", str(e))

    def check_new_version_announcement(self) -> None:
        """Check new version announcement"""
        if (
            self.latest_version.lstrip("v") != self.current_version.lstrip("v")
            or not self.update_info
        ):
            return

        version_key = f"version/shown_{self.latest_version}"

        if not self.cache.get(version_key, default=False):
            self.cache.set(version_key, True)

            update_announcement = (
                f"Welcome to VideoCaptioner {self.current_version}\n\n"
                f"What's new:\n{self.update_info}"
            )
            self.announcementAvailable.emit(update_announcement)

    def perform_check(self) -> None:
        """Perform version and announcement check"""
        try:
            version_data = self.get_latest_version_info()
            if not version_data:
                return
            self.has_new_version()
            self.check_new_version_announcement()
            self.check_announcement()
            self.checkCompleted.emit()
        except Exception:
            logger.exception("Version and announcement check failed")
