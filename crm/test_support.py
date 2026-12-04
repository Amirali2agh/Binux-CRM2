"""Test helpers shared by the customer test modules."""

from .models import Customer


def store_phone_without_validation(customer, **numbers):
    """Write phone fields directly, bypassing model validation.

    Some coverage exercises behaviour that only rows saved before phone uniqueness
    was enforced can reach, for example matching an ambiguous number or polling
    call history for a shared number. The CRM itself rejects these duplicates.
    """
    if not numbers:
        return customer
    Customer.objects.filter(pk=customer.pk).update(**numbers)
    for field_name, value in numbers.items():
        setattr(customer, field_name, value)
    return customer
