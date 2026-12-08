import datetime
import re

import jdatetime
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from .digits import normalize_digits
from .formatting import to_jalali_input_text, to_toman_input_text
from .models import CallRecord, Customer, ReceiptPayment


ROLE_CHOICES = (
    ("", "انتخاب نقش"),
    ("CRM Manager", "مدیر"),
    ("CRM Marketer", "بازاریاب"),
)

CUSTOMER_NUMBER_PREFIXES = {
    Customer.Category.COMPANY: "C",
    Customer.Category.MICRO_BUSINESS: "A",
    Customer.Category.CRM: "M",
    Customer.Category.ERP: "E",
    Customer.Category.UNCATEGORIZED: "",
}


class TeamUserCreationForm(UserCreationForm):
    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        label="نقش",
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username",)
        labels = {"username": "نام کاربری"}
        widgets = {"username": forms.TextInput(attrs={"autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault("class", "form-control")
            if name.startswith("password"):
                field.widget.attrs["autocomplete"] = "new-password"
        self.fields["password1"].label = "گذرواژهٔ اولیه"
        self.fields["password2"].label = "تکرار گذرواژه"

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save()
            role, _ = Group.objects.get_or_create(name=self.cleaned_data["role"])
            user.groups.add(role)
            self.save_m2m()
        return user


class TeamUserUpdateForm(forms.Form):
    user_id = forms.IntegerField(widget=forms.HiddenInput)
    role = forms.ChoiceField(choices=ROLE_CHOICES, label="نقش")
    is_active = forms.BooleanField(required=False, label="حساب فعال باشد")
    confirm = forms.BooleanField(required=True, label="تغییر این حساب را تأیید می‌کنم")

    def __init__(self, *args, user=None, actor=None, **kwargs):
        self.user = user
        self.actor = actor
        initial = kwargs.pop("initial", {})
        if user is not None:
            crm_roles = set(
                user.groups.filter(name__in=[choice[0] for choice in ROLE_CHOICES])
                .values_list("name", flat=True)
            )
            initial.update({
                "user_id": user.pk,
                "role": next(iter(crm_roles)) if len(crm_roles) == 1 else "",
                "is_active": user.is_active,
            })
        super().__init__(*args, initial=initial, **kwargs)
        for name, field in self.fields.items():
            if name in {"is_active", "confirm"}:
                field.widget.attrs["class"] = "form-control form-check-input"
            else:
                field.widget.attrs.setdefault("class", "form-control")

    def clean_role(self):
        return self.cleaned_data["role"]

    def clean(self):
        cleaned_data = super().clean()
        if self.user is not None and cleaned_data.get("user_id") != self.user.pk:
            raise ValidationError("درخواست حساب معتبر نیست.")
        if self.user is None or self.actor is None or "role" not in cleaned_data:
            return cleaned_data

        will_remain_manager = (
            cleaned_data["role"] == "CRM Manager"
            and cleaned_data.get("is_active", self.user.is_active)
        )
        if self.user.pk == self.actor.pk and not will_remain_manager:
            self.add_error(
                "role", "نمی‌توانید دسترسی مدیریتی حساب خود را حذف یا غیرفعال کنید."
            )
        currently_manager = self.user.groups.filter(name="CRM Manager").exists()
        if currently_manager and not will_remain_manager:
            other_managers = get_user_model().objects.filter(
                is_active=True, groups__name="CRM Manager"
            ).exclude(pk=self.user.pk).distinct().exists()
            if not other_managers:
                self.add_error("role", "حداقل یک مدیر فعال باید باقی بماند.")
        return cleaned_data


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = (
            "name", "business_type", "business_name", "category", "phone",
            "phone_secondary", "phone_tertiary", "email", "website", "status", "source", "address",
            "notes", "assignee",
        )
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "off"}),
            "business_type": forms.TextInput(),
            "business_name": forms.TextInput(),
            "phone": forms.TextInput(attrs={"inputmode": "tel"}),
            "phone_secondary": forms.TextInput(attrs={"inputmode": "tel"}),
            "phone_tertiary": forms.TextInput(attrs={"inputmode": "tel"}),
            "email": forms.EmailInput(attrs={"dir": "ltr", "placeholder": "example@domain.com"}),
            "website": forms.URLInput(attrs={"dir": "ltr", "placeholder": "https://example.com"}),
            "address": forms.Textarea(attrs={"rows": 3}),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        assignee_queryset = get_user_model().objects.all()
        if self.instance.pk and self.instance.assignee_id:
            assignee_queryset = assignee_queryset.filter(
                Q(is_active=True) | Q(pk=self.instance.assignee_id)
            )
        else:
            assignee_queryset = assignee_queryset.filter(is_active=True)
        self.fields["assignee"].queryset = assignee_queryset.order_by("username")
        self.fields["assignee"].required = False
        self.fields["category"].required = True
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get("status"):
            cleaned_data["status"] = Customer.Status.NO_CONTACT
        return cleaned_data


class CallOutcomeForm(forms.ModelForm):
    class Meta:
        model = CallRecord
        fields = ("outcome",)
        widgets = {"outcome": forms.Select(attrs={"class": "form-control"})}

    def save(self, commit=True):
        call = super().save(commit=False)
        call.outcome_locked = True
        if commit:
            call.save()
        return call


class CustomerAssignmentForm(forms.Form):
    RANGE = "range"
    EXPLICIT = "explicit"
    mode = forms.ChoiceField(
        choices=((RANGE, "بازهٔ شماره"), (EXPLICIT, "شماره‌های انتخابی")),
        label="روش انتخاب مشتری",
    )
    category = forms.ChoiceField(choices=Customer.Category.choices, label="دسته مشتری")
    start_number = forms.IntegerField(required=False, min_value=1, max_value=9999, label="از شماره")
    end_number = forms.IntegerField(required=False, min_value=1, max_value=9999, label="تا شماره")
    customer_numbers = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "dir": "ltr"}),
        label="شماره مشتری‌ها",
        help_text="شماره‌ها را با ویرگول یا خط جدید جدا کنید.",
    )
    assignee = forms.ModelChoiceField(
        queryset=get_user_model().objects.filter(is_active=True).order_by("username"),
        label="ارجاع به کاربر فعال",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("mode")
        category = cleaned.get("category")
        if mode == self.RANGE:
            start = cleaned.get("start_number")
            end = cleaned.get("end_number")
            if start is None:
                self.add_error("start_number", "شمارهٔ آغاز بازه را وارد کنید.")
            if end is None:
                self.add_error("end_number", "شمارهٔ پایان بازه را وارد کنید.")
            if start is not None and end is not None and start > end:
                self.add_error("end_number", "پایان بازه باید برابر یا بزرگ‌تر از آغاز آن باشد.")
            if category:
                cleaned["selected_numbers"] = list(range(start or 0, (end or 0) + 1))
        elif mode == self.EXPLICIT and category:
            tokens = [
                token.strip()
                for token in re.split(r"[,\n\s]+", cleaned.get("customer_numbers", ""))
                if token.strip()
            ]
            if not tokens:
                self.add_error("customer_numbers", "حداقل یک شماره وارد کنید.")
            else:
                prefix = CUSTOMER_NUMBER_PREFIXES[category]
                parsed = []
                invalid = []
                for token in tokens:
                    match = re.fullmatch(r"([A-Z]?)(\d{1,4})", token)
                    if not match or match.group(1) != prefix:
                        invalid.append(token)
                    else:
                        number = int(match.group(2))
                        canonical = f"{prefix}{number:02d}" if prefix else str(number)
                        if token != canonical:
                            invalid.append(token)
                        else:
                            parsed.append(number)
                if invalid:
                    self.add_error(
                        "customer_numbers",
                        "شماره‌ها با دستهٔ انتخاب‌شده هم‌خوان نیستند: " + ", ".join(invalid),
                    )
                else:
                    cleaned["selected_numbers"] = list(dict.fromkeys(parsed))
        return cleaned


class CustomerPhoneAssignmentForm(forms.Form):
    phone = forms.CharField(label="شماره تلفن ذخیره‌شده", max_length=64, strip=False)
    assignee = forms.ModelChoiceField(
        queryset=get_user_model().objects.filter(
            is_active=True, groups__name="CRM Marketer"
        ).distinct().order_by("username"),
        label="ارجاع به بازاریاب فعال",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].widget.attrs.update({"class": "form-control", "inputmode": "tel"})
        self.fields["assignee"].widget.attrs["class"] = "form-control"


# A Toman amount is capped well below the 64-bit integer limit so an accidental
# oversized entry is refused instead of failing at insert time.
MAX_TOMAN_AMOUNT = 999_999_999_999_999
AMOUNT_PATTERN = re.compile(
    r"[0-9]{1,3}(?:[\s٬,،][0-9]{3})+|[0-9]+"
)
JALALI_DATE_PATTERN = re.compile(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})")


class TomanField(forms.CharField):
    """A whole-Toman amount typed with Persian/Arabic digits and grouping separators."""

    default_error_messages = {
        "not_number": "مبلغ را با عدد و به تومان بنویسید؛ مثلاً ۲٬۰۰۰٬۰۰۰.",
        "negative": "مبلغ نمی‌تواند منفی باشد.",
        "too_large": "مبلغ واردشده بیش از حد بزرگ است.",
    }

    def prepare_value(self, value):
        # Submitted text is already what the user typed; only stored integers
        # need the grouped Persian rendering used for existing entries.
        if isinstance(value, str) or value is None:
            return value
        return to_toman_input_text(value)

    def clean(self, value):
        value = super().clean(value)
        if value in self.empty_values:
            return None
        text = normalize_digits(value).strip()
        if text.startswith("-"):
            raise forms.ValidationError(self.error_messages["negative"], code="negative")
        if AMOUNT_PATTERN.fullmatch(text) is None:
            raise forms.ValidationError(
                self.error_messages["not_number"], code="not_number"
            )
        amount = int(re.sub(r"[\s٬,،]", "", text))
        if amount > MAX_TOMAN_AMOUNT:
            raise forms.ValidationError(
                self.error_messages["too_large"], code="too_large"
            )
        return amount


class JalaliDateInput(forms.TextInput):
    """Text input that shows a stored date as Jalali text instead of an ISO value."""

    def format_value(self, value):
        if isinstance(value, datetime.date):
            return to_jalali_input_text(value)
        return super().format_value(value)


class JalaliDateField(forms.DateField):
    """Accept a Jalali date such as «۱۴۰۴/۰۹/۱۳» and return its Gregorian date."""

    widget = JalaliDateInput
    default_error_messages = {
        "invalid": "تاریخ شمسی معتبر نیست؛ نمونه: ۱۴۰۴/۰۹/۱۳.",
    }

    def to_python(self, value):
        if value in self.empty_values:
            return None
        match = JALALI_DATE_PATTERN.fullmatch(normalize_digits(value).strip())
        if match is None:
            raise forms.ValidationError(
                self.error_messages["invalid"], code="invalid"
            )
        try:
            jalali = jdatetime.date(*(int(part) for part in match.groups()))
        except ValueError:
            raise forms.ValidationError(
                self.error_messages["invalid"], code="invalid"
            ) from None
        return jalali.togregorian()


class ReceiptPaymentForm(forms.ModelForm):
    amount = TomanField(
        required=False,
        label="مبلغ (تومان)",
        help_text="مثال: ۲٬۰۰۰٬۰۰۰",
        widget=forms.TextInput(
            attrs={"inputmode": "numeric", "autocomplete": "off"}
        ),
    )
    occurred_on = JalaliDateField(
        required=False,
        label="تاریخ",
        help_text="اختیاری؛ نمونه: ۱۴۰۴/۰۹/۱۳",
    )

    class Meta:
        model = ReceiptPayment
        fields = (
            "kind", "amount", "subject", "counterparty", "method",
            "occurred_on", "reference", "notes",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].required = False
        self.fields["method"].choices = [("", "انتخاب نشده")] + [
            choice for choice in self.fields["method"].choices if choice[0]
        ]
        self.fields["occurred_on"].widget.attrs.update(
            {"inputmode": "numeric", "autocomplete": "off"}
        )
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get("kind"):
            cleaned_data["kind"] = ReceiptPayment.Kind.RECEIPT
        return cleaned_data
