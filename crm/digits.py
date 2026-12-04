"""Digit normalization shared by Persian input parsing and phone matching."""

PERSIAN_AND_ARABIC_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)


def normalize_digits(value):
    """Turn Persian and Arabic-Indic digits into the ASCII digits behind them."""
    return str(value).translate(PERSIAN_AND_ARABIC_DIGITS)
