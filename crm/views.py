import logging
import re
import time
from datetime import timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import jdatetime
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, HttpResponseBadRequest
from django.http import HttpResponseBadRequest, HttpResponseNotFound
from django.shortcuts import get_object_or_404, redirect, render, reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import (
    require_http_methods,
    require_POST,
    require_safe,
)

from .call_ingestion import IngestTemporarilyUnavailable
from .catalog import PAGES, SECTIONS
from .forms import CallOutcomeForm, CustomerAssignmentForm, CustomerForm
from .integrations.noghtefone.ingest import ingest_signed_body
from .integrations.noghtefone.signatures import signature_is_valid
from .forms import (
    CallOutcomeForm,
    CustomerForm,
    CustomerPhoneAssignmentForm,
    ReceiptPaymentForm,
    TeamUserCreationForm,
    TeamUserUpdateForm,
)
from .jalali_calendar import build_month, to_persian_digits
from .models import (
    CallEvent,
    CallRecord,
    CallSyncRun,
    Customer,
    CustomerAssignment,
    ReceiptPayment,
)
from .roles import (
    MARKETER_GROUP,
    customer_queryset_for_user,
    is_marketer,
    manager_required,
    role_required,
)

logger = logging.getLogger(__name__)
MAX_WEBHOOK_BODY_BYTES = 1_000_000


class TeamLoginView(LoginView):
    template_name = "crm/login.html"
    redirect_authenticated_user = True

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["username"].widget.attrs.update(
            {
                "class": "login-input",
                "autocomplete": "username",
                "autofocus": "autofocus",
                "dir": "auto",
            }
        )
        form.fields["password"].widget.attrs.update(
            {
                "class": "login-input",
                "autocomplete": "current-password",
                "dir": "ltr",
            }
        )
        return form


def _active_customers():
    rejection_cutoff = timezone.now() - timedelta(hours=2)
    return Customer.objects.filter(
        archived_at__isnull=True, trashed_at__isnull=True
    ).exclude(
        status=Customer.Status.REJECTED,
        status_changed_at__lte=rejection_cutoff,
    )


def _customer_context(title, customers, *, page_key="customer_list"):
    section, _ = PAGES["customer_list"]
    return {
        "sections": SECTIONS,
        "section": section,
        "page": {"title": title, "description": "مدیریت اطلاعات و وضعیت مشتریان"},
        "current_page": page_key,
        "customers": customers,
        "status_choices": Customer.Status.choices,
    }


def _user_management_context(request, creation_form=None, selected_form=None):
    user_model = get_user_model()
    users = user_model.objects.prefetch_related("groups").order_by("username")
    entries = []
    for user in users:
        form = (
            selected_form
            if selected_form is not None and selected_form.user == user
            else TeamUserUpdateForm(user=user, actor=request.user)
        )
        role_names = set(
            user.groups.filter(name__in=("CRM Manager", "CRM Marketer"))
            .values_list("name", flat=True)
        )
        entries.append(
            {
                "user": user,
                "form": form,
                "role_label": {
                    "CRM Manager": "مدیر",
                    "CRM Marketer": "بازاریاب",
                }.get(next(iter(role_names)) if len(role_names) == 1 else "", "بدون نقش"),
            }
        )
    section, _ = PAGES["settings"]
    return {
        "sections": SECTIONS,
        "section": section,
        "page": {"title": "افزودن کاربر", "description": "ایجاد و مدیریت حساب‌های تیم"},
        "current_page": "user_management",
        "creation_form": creation_form or TeamUserCreationForm(),
        "user_entries": entries,
    }


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def user_management(request):
    if request.method == "GET":
        return render(
            request, "crm/user_management.html", _user_management_context(request)
        )

    action = request.POST.get("action")
    if action == "create":
        form = TeamUserCreationForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "حساب کاربری با موفقیت ایجاد شد.")
            return redirect("crm:user_management")
        return render(
            request,
            "crm/user_management.html",
            _user_management_context(request, creation_form=form),
        )

    if action == "update":
        user_model = get_user_model()
        try:
            managed_user = user_model.objects.get(pk=request.POST.get("user_id"))
        except (user_model.DoesNotExist, ValueError, TypeError):
            return HttpResponseNotFound("کاربر پیدا نشد.")
        form = TeamUserUpdateForm(
            request.POST, user=managed_user, actor=request.user
        )
        if form.is_valid():
            with transaction.atomic():
                managed_user.is_active = form.cleaned_data["is_active"]
                managed_user.save(update_fields={"is_active"})
                role_groups = Group.objects.filter(
                    name__in=("CRM Manager", "CRM Marketer")
                )
                managed_user.groups.remove(*role_groups)
                role, _ = Group.objects.get_or_create(name=form.cleaned_data["role"])
                managed_user.groups.add(role)
            messages.success(request, "تغییرات حساب با موفقیت ذخیره شد.")
            return redirect("crm:user_management")
        return render(
            request,
            "crm/user_management.html",
            _user_management_context(request, selected_form=form),
        )

    return HttpResponseBadRequest("درخواست مدیریت کاربر معتبر نیست.")


@require_safe
def home(request):
    destination = (
        "crm:customer_list" if is_marketer(request.user) else "crm:office_inventory"
    )
    return redirect(destination)


def _pie_style(segments):
    total = sum(segment["count"] for segment in segments)
    if not total:
        return ""
    colors = ("#3977c3", "#df8b35", "#8b6bb2", "#4f9b79", "#c65c66")
    stops = []
    start = 0.0
    for index, segment in enumerate(segments):
        end = start + segment["count"] * 100 / total
        stops.append(f"{colors[index % len(colors)]} {start:.2f}% {end:.2f}%")
        start = end
    return "background: conic-gradient(" + ", ".join(stops) + ")"


@login_required
@manager_required
@require_safe
def manager_call_dashboard(request):
    """Summarize persisted provider call records without querying the provider."""
    marketers = tuple(
        get_user_model().objects.filter(groups__name=MARKETER_GROUP)
        .order_by("username", "pk")
        .distinct()
    )
    marketer_ids = {str(user.pk) for user in marketers}
    now = timezone.now()
    calls = CallRecord.objects.select_related("customer__assignee").filter(
        external_id__isnull=False,
        called_at__gte=now - timedelta(days=30),
        called_at__lte=now,
    ).exclude(external_id="")

    staff_value = request.GET.get("staff", "")
    person_value = request.GET.get("person", "")
    valid_values = marketer_ids | {"unassigned"}

    def apply_assignee_filter(queryset, value):
        if value == "unassigned":
            return queryset.filter(
                Q(customer__assignee__isnull=True)
                | ~Q(customer__assignee__groups__name=MARKETER_GROUP)
            )
        if value in marketer_ids:
            return queryset.filter(customer__assignee_id=int(value))
        return queryset

    if staff_value in valid_values:
        calls = apply_assignee_filter(calls, staff_value)
    if person_value in valid_values:
        calls = apply_assignee_filter(calls, person_value)

    outcome_value = request.GET.get("status", "")
    outcome_filters = {
        CallRecord.Outcome.ANSWERED: CallRecord.Outcome.ANSWERED,
        CallRecord.Outcome.CALL_AGAIN: CallRecord.Outcome.CALL_AGAIN,
        CallRecord.Outcome.UNKNOWN: CallRecord.Outcome.UNKNOWN,
    }
    if outcome_value in outcome_filters:
        calls = calls.filter(outcome=outcome_filters[outcome_value])

    window_end = timezone.localdate(now)
    window_start = timezone.localdate(now - timedelta(days=30))
    daily_counts = {}
    chart_day = window_start
    while chart_day <= window_end:
        daily_counts[chart_day] = 0
        chart_day += timedelta(days=1)
    for called_at in calls.values_list("called_at", flat=True).iterator():
        call_day = timezone.localdate(called_at)
        if call_day in daily_counts:
            daily_counts[call_day] += 1
    peak_daily_count = max(daily_counts.values(), default=0)
    daily_trend = []
    for day, count in daily_counts.items():
        jalali_day = jdatetime.date.fromgregorian(
            date=day, locale=jdatetime.FA_LOCALE
        )
        daily_trend.append({
            "date": day.isoformat(),
            "label": (
                f"{jalali_day.jweekday()} {to_persian_digits(jalali_day.day)} "
                f"{jalali_day.jmonth()} {to_persian_digits(jalali_day.year)}"
            ),
            "count": count,
            "bar_width": round(count * 100 / peak_daily_count) if peak_daily_count else 0,
        })

    totals = {
        "total": calls.count(),
        "answered": calls.filter(outcome=CallRecord.Outcome.ANSWERED).count(),
        "unanswered": calls.filter(outcome=CallRecord.Outcome.CALL_AGAIN).count(),
        "unknown": calls.filter(outcome=CallRecord.Outcome.UNKNOWN).count(),
    }
    outcome_segments = [
        {"label": "پاسخ داده‌شده", "count": totals["answered"]},
        {"label": "بی‌پاسخ / تماس مجدد", "count": totals["unanswered"]},
        {"label": "نامشخص / پشتیبانی‌نشده", "count": totals["unknown"]},
    ]
    assigned_call_rows = calls.values(
        "customer__assignee_id", "customer__assignee__username"
    ).annotate(count=Count("pk"))
    assignee_counts = {str(row["customer__assignee_id"]): row["count"] for row in assigned_call_rows}
    assigned_segments = [
        {"label": user.get_username(), "count": assignee_counts.get(str(user.pk), 0)}
        for user in marketers
        if assignee_counts.get(str(user.pk), 0)
    ]
    unassigned_count = sum(
        row["count"]
        for row in assigned_call_rows
        if row["customer__assignee_id"] is None
        or str(row["customer__assignee_id"]) not in marketer_ids
    )
    if unassigned_count:
        assigned_segments.append(
            {"label": "بدون بازاریاب مسئول فعلی", "count": unassigned_count}
        )

    latest_webhook = CallEvent.objects.order_by("-received_at", "-pk").first()
    failed_webhook_count = CallEvent.objects.filter(
        disposition=CallEvent.Disposition.FAILED
    ).count()
    latest_sync_run = CallSyncRun.objects.order_by("-started_at", "-pk").first()
    manager_section = {"title": "مدیریت", "slug": "management", "icon": "people"}
    dashboard_page = {"title": "داشبورد تماس‌ها"}
    return render(
        request,
        "crm/manager_dashboard.html",
        {
            "sections": SECTIONS,
            "section": manager_section,
            "page": dashboard_page,
            "current_page": "manager_dashboard",
            "marketers": marketers,
            "staff_value": staff_value if staff_value in valid_values else "",
            "person_value": person_value if person_value in valid_values else "",
            "outcome_value": outcome_value if outcome_value in outcome_filters else "",
            "outcome_choices": CallRecord.Outcome.choices,
            "totals": totals,
            "daily_trend": daily_trend,
            "outcome_segments": outcome_segments,
            "outcome_pie_style": _pie_style(outcome_segments),
            "assigned_segments": assigned_segments,
            "assignee_pie_style": _pie_style(assigned_segments),
            "latest_webhook": latest_webhook,
            "failed_webhook_count": failed_webhook_count,
            "latest_sync_run": latest_sync_run,
            "has_provider_calls": CallRecord.objects.filter(
                external_id__isnull=False
            ).exclude(external_id="").exists(),
        },
    )


@login_required
@manager_required
@require_safe
def team_user_list(request):
    users = get_user_model().objects.order_by("username")
    manager_section = {"title": "مدیریت", "slug": "management", "icon": "people"}
    return render(
        request,
        "crm/team_user_list.html",
        {
            "sections": SECTIONS,
            "section": manager_section,
            "page": {"title": "لیست کاربران", "description": "اطلاعات ورود اعضای تیم"},
            "current_page": "team_user_list",
            "users": users,
        },
    )


@login_required
@manager_required
@require_safe
def display_page(request, page_key):
    section, page = PAGES[page_key]
    return render(
        request,
        "crm/page.html",
        {
            "sections": SECTIONS,
            "page": page,
            "section": section,
            "current_page": page_key,
            "contract_reference": "DEMO-01",
            "display_rows": tuple(
                tuple(zip(page["columns"], row)) for row in page.get("rows", ())
            )
            if page["kind"] == "table"
            else (),
        },
    )


def _ledger_context(title, description, **extra):
    section, _ = PAGES["receipts_payments"]
    return {
        "sections": SECTIONS,
        "section": section,
        "page": {"title": title, "description": description, "kind": "ledger"},
        "current_page": "receipts_payments",
        **extra,
    }


@login_required
@manager_required
@require_safe
def receipts_payments(request):
    _, catalog_page = PAGES["receipts_payments"]
    entries = ReceiptPayment.objects.select_related("created_by").all()
    totals = entries.aggregate(
        receipts=Sum("amount", filter=Q(kind=ReceiptPayment.Kind.RECEIPT)),
        payments=Sum("amount", filter=Q(kind=ReceiptPayment.Kind.PAYMENT)),
    )
    receipt_total = totals["receipts"] or 0
    payment_total = totals["payments"] or 0
    return render(
        request,
        "crm/receipts_payments.html",
        _ledger_context(
            catalog_page["title"],
            catalog_page["description"],
            entries=entries,
            receipt_total=receipt_total,
            payment_total=payment_total,
            balance=receipt_total - payment_total,
        ),
    )


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def receipts_payment_create(request):
    form = ReceiptPaymentForm(
        request.POST if request.method == "POST" else None
    )
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        entry.created_by = request.user
        entry.save()
        messages.success(request, "دریافت/پرداخت ثبت شد.")
        return redirect("crm:receipts_payments")
    return render(
        request,
        "crm/receipts_payment_form.html",
        _ledger_context(
            "ثبت دریافت/پرداخت",
            "همهٔ فیلدها اختیاری‌اند؛ مبلغ به تومان وارد می‌شود.",
            form=form,
        ),
    )


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def receipts_payment_update(request, pk):
    entry = get_object_or_404(ReceiptPayment, pk=pk)
    form = ReceiptPaymentForm(
        request.POST if request.method == "POST" else None, instance=entry
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تغییرات دریافت/پرداخت ذخیره شد.")
        return redirect("crm:receipts_payments")
    return render(
        request,
        "crm/receipts_payment_form.html",
        _ledger_context(
            "ویرایش دریافت/پرداخت",
            "همهٔ فیلدها اختیاری‌اند؛ مبلغ به تومان وارد می‌شود.",
            form=form,
        ),
    )


@login_required
@manager_required
@require_safe
def calendar_view(request):
    month_value = request.GET.get("month")
    if month_value is None:
        local_now = timezone.localtime(
            timezone.now(), timezone=ZoneInfo("Asia/Tehran")
        )
        current_date = jdatetime.date.fromgregorian(
            date=local_now.date(), locale=jdatetime.FA_LOCALE
        )
        year, month = current_date.year, current_date.month
    else:
        match = re.fullmatch(r"([0-9]{4})-(0[1-9]|1[0-2])", month_value)
        if match is None:
            return HttpResponseBadRequest("ماه انتخاب‌شده معتبر نیست.")
        year, month = (int(part) for part in match.groups())
        try:
            jdatetime.date(year, month, 1)
        except ValueError:
            return HttpResponseBadRequest("ماه انتخاب‌شده معتبر نیست.")

    section, page = PAGES["calendar"]
    return render(
        request,
        "crm/calendar.html",
        {
            "sections": SECTIONS,
            "section": section,
            "page": page,
            "current_page": "calendar",
            **build_month(year, month),
        },
    )


@login_required
@role_required
@require_safe
def customer_list(request):
    customers = customer_queryset_for_user(_active_customers(), request.user).exclude(
        status=Customer.Status.COMPLETED
    ).select_related("assignee")
    name = request.GET.get("name", "").strip()
    business_type = request.GET.get("business_type", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()
    if name:
        customers = customers.filter(name__icontains=name)
    if business_type:
        customers = customers.filter(business_type__icontains=business_type)
    if category in Customer.Category.values:
        customers = customers.filter(category=category)
    else:
        category = ""
    if status in Customer.Status.values:
        customers = customers.filter(status=status)
    else:
        status = ""

    def tab_url(**changes):
        params = {
            "name": name,
            "business_type": business_type,
            "category": category,
            "status": status,
        }
        params.update(changes)
        return "?" + urlencode({key: value for key, value in params.items() if value})

    category_tabs = [
        {"value": "", "label": "همه", "url": tab_url(category="")}
    ] + [
        {"value": value, "label": label, "url": tab_url(category=value)}
        for value, label in Customer.Category.choices
    ]
    completed_params = {
        key: value
        for key, value in {
            "name": name,
            "business_type": business_type,
            "category": category,
        }.items()
        if value
    }
    completed_tab_url = reverse("crm:completed_customers")
    if completed_params:
        completed_tab_url += "?" + urlencode(completed_params)
    status_tabs = [
        {"value": "", "label": "همهٔ وضعیت‌ها", "url": tab_url(status="")}
    ] + [
        {
            "value": value,
            "label": label,
            "url": (
                completed_tab_url
                if value == Customer.Status.COMPLETED
                else tab_url(status=value)
            ),
        }
        for value, label in Customer.Status.choices
    ]
    filters = {
        "name": name,
        "business_type": business_type,
        "category": category,
        "status": status,
    }
    return render(
        request, "crm/customer_list.html",
        _customer_context("لیست مشتریان", customers)
        | {
            "filters": filters,
            "category_tabs": category_tabs,
            "status_tabs": status_tabs,
        },
    )


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def customer_assignment(request):
    form = CustomerAssignmentForm(request.POST or None)
    outcomes = []
    if request.method == "POST" and form.is_valid():
        category = form.cleaned_data["category"]
        prefix = {
            Customer.Category.COMPANY: "C",
            Customer.Category.MICRO_BUSINESS: "A",
            Customer.Category.CRM: "M",
            Customer.Category.ERP: "E",
            Customer.Category.UNCATEGORIZED: "",
        }[category]
        requested_numbers = [
            f"{prefix}{number:02d}" if prefix else str(number)
            for number in form.cleaned_data["selected_numbers"]
        ]
        customer_queryset = Customer.objects.select_related("assignee")
        if prefix:
            customer_queryset = customer_queryset.filter(customer_number__startswith=prefix)
        else:
            customer_queryset = customer_queryset.filter(category=category)
        customers = {
            customer.customer_number: customer
            for customer in customer_queryset
        }
        recipient = form.cleaned_data["assignee"]
        for customer_number in requested_numbers:
            customer = customers.get(customer_number)
            if customer is None:
                outcomes.append({"number": customer_number, "message": "این شماره مشتری پیدا نشد."})
                continue
            if customer.archived_at or customer.trashed_at or customer.status == Customer.Status.COMPLETED:
                outcomes.append({"number": customer_number, "message": "این مشتری در فهرست فعال قابل ارجاع نیست."})
                continue
            if customer.assignee_id:
                outcomes.append({
                    "number": customer_number,
                    "message": "این مشتری قبلاً ارجاع شده است.",
                    "assignee": customer.assignee.get_username(),
                })
                continue
            now = timezone.now()
            with transaction.atomic():
                changed = Customer.objects.filter(
                    pk=customer.pk,
                    assignee__isnull=True,
                    archived_at__isnull=True,
                    trashed_at__isnull=True,
                ).exclude(status=Customer.Status.COMPLETED).update(
                    assignee=recipient, updated_at=now
                )
                if changed:
                    CustomerAssignment.objects.create(
                        customer=customer,
                        assigned_by=request.user,
                        assignee=recipient,
                        assigned_at=now,
                    )
            if changed:
                outcomes.append({"number": customer_number, "message": "با موفقیت ارجاع شد."})
            else:
                customer.refresh_from_db()
                outcomes.append({
                    "number": customer_number,
                    "message": "هم‌زمان تغییر کرده است؛ دوباره بررسی کنید.",
                    "assignee": customer.assignee.get_username() if customer.assignee_id else "",
                })
    assignments = CustomerAssignment.objects.filter(
        assigned_by=request.user
    ).select_related("customer", "assignee")
    section, _ = PAGES["customer_list"]
    return render(request, "crm/customer_assignment.html", {
        "sections": SECTIONS,
        "section": section,
        "page": {"title": "ارجاع مشتریان", "description": "ارجاع مشتری با شمارهٔ مشتری و مشاهدهٔ ارجاع‌های شما"},
        "current_page": "customer_assignment",
        "form": form,
        "outcomes": outcomes,
        "assignments": assignments,
        "active_assignment_count": assignments.filter(reclaimed_at__isnull=True).count(),
    })


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def customer_phone_assignment(request):
    form = CustomerPhoneAssignmentForm(request.POST or None)
    outcome = None
    if request.method == "POST" and form.is_valid():
        phone = form.cleaned_data["phone"]
        matches = list(
            Customer.objects.filter(
                Q(phone=phone)
                | Q(phone_secondary=phone)
                | Q(phone_tertiary=phone)
            ).distinct().select_related("assignee")[:2]
        )
        if not matches:
            outcome = {"kind": "not-found"}
        elif len(matches) > 1:
            outcome = {"kind": "duplicate"}
        else:
            customer = matches[0]
            if customer.assignee_id:
                outcome = {
                    "kind": "already-assigned",
                    "customer": customer,
                    "assignee": customer.assignee.get_username(),
                }
            elif customer.archived_at or customer.trashed_at or customer.status == Customer.Status.COMPLETED:
                outcome = {"kind": "ineligible", "customer": customer}
            else:
                recipient = form.cleaned_data["assignee"]
                now = timezone.now()
                with transaction.atomic():
                    changed = Customer.objects.filter(
                        pk=customer.pk,
                        assignee__isnull=True,
                        archived_at__isnull=True,
                        trashed_at__isnull=True,
                    ).exclude(status=Customer.Status.COMPLETED).update(
                        assignee=recipient, updated_at=now
                    )
                    if changed:
                        CustomerAssignment.objects.create(
                            customer=customer,
                            assigned_by=request.user,
                            assignee=recipient,
                            assigned_at=now,
                        )
                if changed:
                    outcome = {"kind": "assigned", "customer": customer}
                else:
                    customer.refresh_from_db()
                    outcome = {
                        "kind": "changed",
                        "customer": customer,
                        "assignee": customer.assignee.get_username() if customer.assignee_id else "",
                    }

    section, _ = PAGES["customer_list"]
    return render(request, "crm/customer_phone_assignment.html", {
        "sections": SECTIONS,
        "section": section,
        "page": {"title": "تخصیص مشتری", "description": "تخصیص یک مشتری به بازاریاب با شماره تلفن ذخیره‌شده"},
        "current_page": "customer_phone_assignment",
        "form": form,
        "outcome": outcome,
    })


@login_required
@manager_required
@require_POST
def customer_assignment_reclaim(request, assignment_pk):
    assignment = get_object_or_404(
        CustomerAssignment.objects.select_related("customer"),
        pk=assignment_pk,
        assigned_by=request.user,
        reclaimed_at__isnull=True,
    )
    now = timezone.now()
    with transaction.atomic():
        changes = {"assignee": None, "updated_at": now}
        if assignment.customer.status == Customer.Status.SENT:
            changes.update(status=Customer.Status.FOLLOW_UP, status_changed_at=now)
        changed = Customer.objects.filter(
            pk=assignment.customer_id, assignee_id=assignment.assignee_id
        ).update(**changes)
        if changed:
            CustomerAssignment.objects.filter(
                pk=assignment.pk, reclaimed_at__isnull=True
            ).update(reclaimed_by=request.user, reclaimed_at=now)
    if changed:
        messages.success(request, f"مشتری {assignment.customer.customer_number} پس گرفته شد.")
    else:
        messages.error(request, "این ارجاع تغییر کرده یا قبلاً پس گرفته شده است.")
    return redirect("crm:customer_assignment")


@login_required
@role_required
@require_safe
def customer_follow_ups(request):
    customers = customer_queryset_for_user(Customer.objects.all(), request.user).filter(
        status__in=(Customer.Status.FOLLOW_UP, Customer.Status.SENT),
        archived_at__isnull=True, trashed_at__isnull=True,
    ).select_related("assignee")
    return render(
        request, "crm/customer_list.html",
        _customer_context("پیگیری", customers, page_key="follow_ups"),
    )


@login_required
@manager_required
@require_safe
def customer_tasks(request):
    customers = _active_customers().filter(
        assignee__isnull=False
    ).select_related("assignee")
    return render(
        request, "crm/customer_list.html",
        _customer_context("کارهای ارجاع‌شده", customers, page_key="tasks"),
    )


@login_required
@manager_required
@require_safe
def completed_customers(request):
    customers = Customer.objects.filter(
        status=Customer.Status.COMPLETED,
        archived_at__isnull=True, trashed_at__isnull=True,
    ).select_related("assignee")
    name = request.GET.get("name", "").strip()
    business_type = request.GET.get("business_type", "").strip()
    category = request.GET.get("category", "").strip()
    if name:
        customers = customers.filter(name__icontains=name)
    if business_type:
        customers = customers.filter(business_type__icontains=business_type)
    if category in Customer.Category.values:
        customers = customers.filter(category=category)
    else:
        category = ""
    return render(
        request, "crm/customer_list.html",
        _customer_context(
            "مشتریان تکمیل‌شده", customers, page_key="completed_customers"
        ) | {"filters": {"name": name, "business_type": business_type, "category": category}},
    )


@login_required
@manager_required
@require_safe
def customer_archive(request):
    rejection_cutoff = timezone.now() - timedelta(hours=2)
    customers = Customer.objects.filter(
        Q(archived_at__isnull=False)
        | Q(
            status=Customer.Status.REJECTED,
            status_changed_at__lte=rejection_cutoff,
            trashed_at__isnull=True,
        )
    ).filter(trashed_at__isnull=True).select_related("assignee")
    return render(
        request, "crm/customer_list.html",
        _customer_context("بایگانی مشتریان", customers, page_key="customer_archive"),
    )


@login_required
@manager_required
@require_safe
def customer_trash(request):
    customers = Customer.objects.filter(trashed_at__isnull=False).select_related(
        "assignee"
    )
    return render(
        request, "crm/customer_list.html",
        _customer_context("زباله‌دان مشتریان", customers, page_key="customer_trash"),
    )


def _active_customer(pk):
    return get_object_or_404(_active_customers(), pk=pk)


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def customer_create(request):
    form = CustomerForm(
        request.POST if request.method == "POST" else None
    )
    if request.method == "POST" and form.is_valid():
        try:
            customer = form.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("crm:customer_detail", pk=customer.pk)
    return render(
        request, "crm/customer_form.html",
        _customer_context("ثبت مشتری", (), page_key="customer_create") | {"form": form},
    )


@login_required
@role_required
@require_safe
def customer_detail(request, pk):
    customer = get_object_or_404(
        customer_queryset_for_user(
            Customer.objects.select_related("assignee").prefetch_related("call_records"),
            request.user,
        ),
        pk=pk,
    )
    auto_archive_due = (
        customer.status == Customer.Status.REJECTED
        and customer.status_changed_at + timedelta(hours=2) <= timezone.now()
    )
    return render(
        request, "crm/customer_detail.html",
        _customer_context("جزئیات مشتری", (), page_key="customer_list")
        | {
            "customer": customer,
            "is_customer_archived": bool(customer.archived_at or auto_archive_due),
            "is_customer_trashed": bool(customer.trashed_at),
            "call_outcome_choices": CallRecord.Outcome.choices,
        },
    )


@csrf_exempt
@require_POST
def noghtefone_webhook(request):
    """Accept a signed Noghtefone webhook. Authentication is the HMAC signature.

    A durable store is acknowledged with 200. Signature or timestamp failures
    are 401 and are not stored. A database error before commit is 503 so the
    provider retries. Secrets and payload bodies are not logged.
    """
    raw_body = request.body
    if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
        logger.warning("Noghtefone webhook rejected because the body is too large.")
        return HttpResponse(status=413)

    secrets = [
        secret
        for secret in (
            settings.NOGHTE_WEBHOOK_SECRET,
            settings.NOGHTE_WEBHOOK_SECRET_PREVIOUS,
        )
        if secret
    ]
    if not signature_is_valid(
        raw_body,
        request.META.get("HTTP_X_NOGHTE_SIGNATURE", ""),
        secrets,
        now=time.time(),
        tolerance_seconds=settings.NOGHTE_WEBHOOK_TOLERANCE_SECONDS,
    ):
        logger.warning("Noghtefone webhook rejected (signature, timestamp, or missing secret).")
        return HttpResponse(status=401)

    delivery_id = request.META.get("HTTP_X_NOGHTE_DELIVERY", "").strip()
    if not delivery_id or len(delivery_id) > 128:
        logger.warning("Noghtefone webhook rejected because the delivery id is missing.")
        return HttpResponse(status=400)

    try:
        result = ingest_signed_body(
            raw_body=raw_body,
            delivery_id=delivery_id,
            event_header=request.META.get("HTTP_X_NOGHTE_EVENT", ""),
        )
    except IngestTemporarilyUnavailable:
        logger.warning(
            "Noghtefone webhook was not stored (delivery_id=%s).", delivery_id
        )
        return HttpResponse(status=503)

    logger.info(
        "Noghtefone webhook stored (delivery_id=%s, disposition=%s).",
        delivery_id,
        result.disposition,
    )
    return HttpResponse(status=200)


@login_required
@manager_required
@require_POST
def call_outcome_update(request, pk, call_pk):
    customer = get_object_or_404(Customer, pk=pk)
    call = get_object_or_404(CallRecord, pk=call_pk, customer=customer)
    form = CallOutcomeForm(request.POST, instance=call)
    if not form.is_valid():
        return HttpResponseBadRequest("نتیجهٔ تماس معتبر نیست.".encode())
    form.save()
    return redirect("crm:customer_detail", pk=customer.pk)


@login_required
@manager_required
@require_http_methods(["GET", "POST"])
def customer_update(request, pk):
    customer = _active_customer(pk)
    form = CustomerForm(
        request.POST if request.method == "POST" else None, instance=customer
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("crm:customer_detail", pk=customer.pk)
    return render(
        request, "crm/customer_form.html",
        _customer_context("ویرایش مشتری", (), page_key="customer_list")
        | {"form": form, "customer": customer},
    )


@login_required
@manager_required
@require_POST
def customer_delete(request, pk):
    customer = _active_customer(pk)
    customer.move_to_trash()
    return redirect("crm:customer_trash")


@login_required
@manager_required
@require_POST
def customer_archive_action(request, pk):
    customer = _active_customer(pk)
    customer.move_to_archive()
    return redirect("crm:customer_archive")


@login_required
@manager_required
@require_POST
def customer_restore(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    if customer.restore():
        return redirect("crm:follow_ups")
    if customer.trashed_at:
        return redirect("crm:customer_trash")
    return redirect("crm:customer_archive")
