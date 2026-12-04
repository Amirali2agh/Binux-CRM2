from django import template

from crm.formatting import to_jalali_date_text, to_toman_text

register = template.Library()


@register.filter
def toman(value):
    return to_toman_text(value)


@register.filter
def jalali_date(value):
    return to_jalali_date_text(value)
