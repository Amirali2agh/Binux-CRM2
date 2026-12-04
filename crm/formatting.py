"""Persian display formatting shared by views, forms, and templates."""

import jdatetime

from .jalali_calendar import to_persian_digits

THOUSANDS_SEPARATOR = "٬"


def _grouped_persian_digits(value):
    grouped = f"{abs(int(value)):,}".replace(",", THOUSANDS_SEPARATOR)
    return to_persian_digits(grouped)


def to_toman_text(value):
    """Render an integer Toman amount with Persian digits, or an em dash when unknown."""
    if value in (None, ""):
        return "—"
    amount = int(value)
    sign = "−" if amount < 0 else ""
    return f"{sign}{_grouped_persian_digits(amount)} تومان"


def to_toman_input_text(value):
    """Render a stored amount as the grouped Persian digits the form input shows."""
    if value in (None, ""):
        return ""
    return _grouped_persian_digits(value)


def to_jalali_date_text(value):
    """Render a stored Gregorian date as a Jalali date such as «۱۳ آذر ۱۴۰۴»."""
    if value in (None, ""):
        return "—"
    jalali = jdatetime.date.fromgregorian(date=value, locale=jdatetime.FA_LOCALE)
    return (
        f"{to_persian_digits(jalali.day)} {jalali.jmonth()} "
        f"{to_persian_digits(jalali.year)}"
    )


def to_jalali_input_text(value):
    """Render a stored Gregorian date as the Jalali text the form input accepts."""
    if value in (None, ""):
        return ""
    jalali = jdatetime.date.fromgregorian(date=value)
    return to_persian_digits(f"{jalali.year:04d}/{jalali.month:02d}/{jalali.day:02d}")
