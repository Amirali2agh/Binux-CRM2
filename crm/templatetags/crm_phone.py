from django import template

from crm.phones import dial_number


register = template.Library()


@register.filter
def dial(value):
    return dial_number(value)
