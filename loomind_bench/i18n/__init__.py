"""Request-scoped gettext catalogs and locale-aware formatting. No process locale mutation."""
from __future__ import annotations

import gettext
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from babel.dates import format_date, format_datetime, format_timedelta
from babel.numbers import format_compact_decimal, format_currency, format_decimal, format_percent

from loomind_bench.core.domain_codes import project_code, stage_code

SUPPORTED = {"zh-CN": "zh_CN", "en-US": "en_US"}
LOCALES_DIR = Path(__file__).parent / "locales"
log = logging.getLogger(__name__)


def normalize_locale(value: str | None) -> str | None:
    tag = (value or "").strip().lower().replace("_", "-")
    if tag == "en" or tag.startswith("en-"):
        return "en-US"
    if tag in ("zh", "zh-cn", "zh-hans", "zh-hans-cn"):
        return "zh-CN"
    return None


def negotiate_locale(header: str) -> str | None:
    candidates = []
    for pos, item in enumerate(header.split(",")):
        parts = item.strip().split(";")
        try:
            quality = 1.0
            for option in parts[1:]:
                if option.strip().startswith("q="):
                    quality = float(option.strip()[2:])
            if not 0 < quality <= 1:
                continue
        except ValueError:
            continue
        locale = normalize_locale(parts[0])
        if locale:
            candidates.append((-quality, pos, locale))
    return sorted(candidates)[0][2] if candidates else None


def request_locale(request, config, api: bool = False) -> str:
    return (normalize_locale(request.query_params.get("lang"))
            or (None if api else normalize_locale(request.cookies.get("loomind_locale")))
            or negotiate_locale(request.headers.get("accept-language", ""))
            or (config.agent_locale if api else config.default_locale))


@lru_cache(maxsize=2)
def translations(locale: str):
    locale = normalize_locale(locale) or "en-US"
    return gettext.translation("messages", str(LOCALES_DIR), languages=[SUPPORTED[locale]], fallback=True)


@lru_cache(maxsize=32)
def instance_translations(locale: str, directory: str):
    return gettext.translation("instance", directory, languages=[SUPPORTED[locale]], fallback=True)


@dataclass(frozen=True)
class LocaleContext:
    locale: str = "en-US"
    time_zone: str = ""
    extra_locales_dir: str = ""

    @property
    def babel_locale(self):
        return SUPPORTED[self.locale]

    def gettext(self, message: str) -> str:
        result = translations(self.locale).gettext(message)
        if self.locale != "en-US" and result == message:
            log.debug("Untranslated message for %s: %s", self.locale, message)
        return result

    def t(self, message: str, **params) -> str:
        text = self.gettext(message)
        return text % params if params else text

    def ngettext(self, singular: str, plural: str, count: int) -> str:
        return translations(self.locale).ngettext(singular, plural, count)

    def pgettext(self, context: str, message: str) -> str:
        return translations(self.locale).pgettext(context, message)

    def npgettext(self, context: str, singular: str, plural: str, count: int) -> str:
        return translations(self.locale).npgettext(context, singular, plural, count)

    def number(self, value, compact=False):
        if compact:
            return format_compact_decimal(value or 0, locale=self.babel_locale, fraction_digits=2)
        return format_decimal(value or 0, locale=self.babel_locale)

    def percent(self, value):
        return self.t("Unknown") if value is None else format_percent(value, locale=self.babel_locale)

    def money(self, value, currency="USD"):
        return format_currency(value or 0, currency, locale=self.babel_locale)

    def date(self, value, pattern="medium"):
        if not value:
            return "—"
        try:
            dt = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
            return format_date(dt, format=pattern, locale=self.babel_locale)
        except ValueError:
            return str(value)

    def timestamp(self, value):
        if not value:
            return self.t("Unknown")
        try:
            dt = datetime.fromisoformat(str(value))
            # A legacy naive time is not reinterpreted as UTC.
            if dt.tzinfo is None:
                return str(value)
            zone = ZoneInfo(self.time_zone) if self.time_zone else dt.tzinfo
            return format_datetime(dt, format="medium", tzinfo=zone, locale=self.babel_locale)
        except (ValueError, KeyError, ZoneInfoNotFoundError):
            return str(value)

    def relative_day(self, value):
        try:
            dt = date.fromisoformat(str(value)[:10])
            diff = (date.today() - dt).days
            if diff == 0:
                return self.t("Today")
            if diff == 1:
                return self.t("Yesterday")
            return self.date(dt)
        except ValueError:
            return str(value)

    def project_label(self, value):
        from loomind_bench.i18n.messages import PROJECT_LABELS
        return self.t(PROJECT_LABELS[project_code(value)]) if project_code(value) else self.t("Unknown status: %(value)s", value=value or "—")

    def stage_label(self, value):
        from loomind_bench.i18n.messages import STAGE_LABELS
        return self.t(STAGE_LABELS[stage_code(value)]) if stage_code(value) else self.t("Unknown stage: %(value)s", value=value or "—")

    def instance_gettext(self, message: str) -> str:
        if not self.extra_locales_dir:
            return message
        return instance_translations(self.locale, self.extra_locales_dir).gettext(message)

    def template_context(self):
        from loomind_bench.i18n.browser import browser_messages
        return {"locale": self.locale, "_": self.gettext, "gettext": self.gettext,
                "ngettext": self.ngettext, "pgettext": self.pgettext, "npgettext": self.npgettext,
                "tr": self.t, "format_number": self.number, "format_percent": self.percent,
                "format_date": self.date, "format_timestamp": self.timestamp,
                "project_label": self.project_label, "stage_label": self.stage_label, "stage_code": stage_code,
                "instance_gettext": self.instance_gettext,
                "browser_i18n": {"locale": self.locale, "messages": browser_messages(self)},
                "supported_locales": [("zh-CN", "简体中文"), ("en-US", "English")]}
