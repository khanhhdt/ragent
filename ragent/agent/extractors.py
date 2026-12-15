import re
from datetime import date, timedelta

from ragent.contracts import (
    AccessLevel,
    AccessSpec,
    CurrencyCode,
    ExpenseCategory,
    ExpenseSpec,
    LeaveSpec,
    LeaveType,
    OnboardingSpec,
    VendorContractSpec,
)


class InvalidWorkflowInput(ValueError):
    """Raised when required structured fields cannot be extracted from a user request."""


def _today() -> date:
    return date.today()


def parse_money(text: str) -> tuple[int, CurrencyCode] | None:
    """Extract (amount, currency) from Vietnamese or English text."""
    # USD patterns: "$1,200", "$150", "150 USD", "1,500 usd"
    usd_prefix = re.search(r"\$\s*(\d[\d,\.]*)", text)
    if usd_prefix:
        val = int(round(float(usd_prefix.group(1).replace(",", ""))))
        if val > 0:
            return val, "USD"
    usd_suffix = re.search(r"(\d[\d,\.]*)\s*(?:usd|đô|dollars?)\b", text, re.IGNORECASE)
    if usd_suffix:
        raw = usd_suffix.group(1).replace(",", "")
        val = int(round(float(raw)))
        if val > 0:
            return val, "USD"

    # Vietnamese scaled units: tỷ / tỉ, triệu / tr, nghìn / ngàn / k
    scaled = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(tỷ|tỉ|triệu|trieu|tr|nghìn|ngàn|nghin|ngan|k)\b",
        text,
        re.IGNORECASE,
    )
    if scaled:
        num = float(scaled.group(1).replace(",", "."))
        unit = scaled.group(2).casefold()
        if unit in {"tỷ", "tỉ"}:
            mult = 1_000_000_000
        elif unit in {"triệu", "trieu", "tr"}:
            mult = 1_000_000
        else:
            mult = 1_000
        val = int(round(num * mult))
        if val > 0:
            return val, "VND"

    # Explicit VND numbers with separators: "1.200.000đ", "1,200,000 VND", "500000 dong"
    vnd_explicit = re.search(
        r"\b(\d{1,3}(?:[.,]\d{3})+|\d{4,})\s*(?:đ|đồng|dong|vnd|vnđ)?\b",
        text,
        re.IGNORECASE,
    )
    if vnd_explicit:
        digits = re.sub(r"[.,]", "", vnd_explicit.group(1))
        val = int(digits)
        if val >= 1_000:
            return val, "VND"
    return None


def _parse_single_date(token: str, ref: date) -> date | None:
    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", token)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    dmy = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", token)
    if dmy:
        day, month = int(dmy.group(1)), int(dmy.group(2))
        year_raw = dmy.group(3)
        if year_raw:
            year = int(year_raw)
            if year < 100:
                year += 2000
        else:
            year = ref.year
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def parse_dates(text: str, ref: date | None = None) -> list[date]:
    ref = ref or _today()
    tokens = re.findall(r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b", text)
    parsed: list[date] = []
    for tok in tokens:
        dt = _parse_single_date(tok, ref)
        if dt is not None:
            parsed.append(dt)
    return parsed


def heuristic_extract_expense(request: str) -> ExpenseSpec:
    money = parse_money(request)
    if not money:
        raise InvalidWorkflowInput(
            "Vui lòng ghi rõ số tiền cần thanh toán/hoàn ứng (ví dụ: 1,2 triệu, 500k, 1.200.000đ hoặc 120 USD)."
        )
    amount, currency = money
    lowered = request.casefold()
    category: ExpenseCategory = "other"
    if any(k in lowered for k in ("tiếp khách", "đối tác", "khách hàng", "client", "entertainment")):
        category = "client_entertainment"
    elif any(k in lowered for k in ("di chuyển", "taxi", "grab", "vé máy bay", "khách sạn", "công tác", "travel", "flight", "hotel")):
        category = "travel"
    elif any(k in lowered for k in ("ăn uống", "ăn trưa", "ăn tối", "cơm", "cafe", "meal", "lunch", "dinner")):
        category = "meal"
    elif any(k in lowered for k in ("văn phòng phẩm", "in ấn", "giấy", "office", "stationery")):
        category = "office_supplies"
    elif any(k in lowered for k in ("phần mềm", "license", "saas", "subscription", "cloud", "software", "domain")):
        category = "software"

    dates = parse_dates(request)
    expense_date = (dates[0] if dates else _today()).isoformat()

    merchant_match = re.search(
        r"(?:tại|ở|của|cho|đối tác|nhà hàng|khách sạn|vendor|at|from)\s+([A-ZÀ-Ỹa-zà-ỹ0-9][^\.,;\n]{1,50})",
        request,
        re.IGNORECASE,
    )
    merchant = merchant_match.group(1).strip() if merchant_match else "Nội bộ / Chưa nêu đơn vị"
    merchant = re.split(r"\b(?:ngày|từ|vào|không có|có hóa đơn|với số tiền)\b", merchant, maxsplit=1, flags=re.IGNORECASE)[0].strip() or "Nội bộ / Chưa nêu đơn vị"

    has_receipt = not any(
        phrase in lowered
        for phrase in ("không có hóa đơn", "chưa có hóa đơn", "mất hóa đơn", "no receipt", "without receipt", "missing receipt")
    )
    return ExpenseSpec(
        category=category,
        amount=min(amount, 500_000_000),
        currency=currency,
        expense_date=expense_date,
        merchant=merchant[:120],
        description=request.strip()[:500],
        has_receipt=has_receipt,
    )


def heuristic_extract_leave(request: str) -> LeaveSpec:
    lowered = request.casefold()
    leave_type: LeaveType = "annual"
    if any(k in lowered for k in ("phép năm", "annual")):
        leave_type = "annual"
    elif any(k in lowered for k in ("nghỉ ốm", "bệnh", "khám bệnh", "sick", "medical")):
        leave_type = "sick"
    elif any(k in lowered for k in ("công tác", "business trip", "on-site", "onsite")):
        leave_type = "business_trip"
    elif any(k in lowered for k in ("không lương", "unpaid")):
        leave_type = "unpaid"
    elif any(k in lowered for k in ("việc riêng", "gia đình", "personal")):
        leave_type = "personal"

    today = _today()
    dates = parse_dates(request, ref=today)
    days_match = re.search(r"\b(\d{1,2})\s*(?:ngày|buổi|days?)\b", lowered)

    if len(dates) >= 2:
        start_dt, end_dt = dates[0], dates[1]
        if end_dt < start_dt:
            # Handle cross-year shorthand like "từ 28/12 đến 02/01"
            try:
                end_dt = date(end_dt.year + 1, end_dt.month, end_dt.day)
            except ValueError:
                end_dt = start_dt
        days = (end_dt - start_dt).days + 1
    elif len(dates) == 1:
        start_dt = dates[0]
        days = int(days_match.group(1)) if days_match else 1
        end_dt = start_dt + timedelta(days=max(0, days - 1))
    elif days_match:
        days = int(days_match.group(1))
        start_dt = today + timedelta(days=1)
        end_dt = start_dt + timedelta(days=max(0, days - 1))
    else:
        raise InvalidWorkflowInput(
            "Vui lòng nêu rõ ngày nghỉ (ví dụ: 'từ 20/12 đến 22/12') hoặc số ngày nghỉ (ví dụ: '2 ngày')."
        )

    if days < 1 or days > 30:
        raise InvalidWorkflowInput("Số ngày nghỉ mỗi đơn phải nằm trong khoảng từ 1 đến 30 ngày.")

    return LeaveSpec(
        leave_type=leave_type,
        start_date=start_dt.isoformat(),
        end_date=end_dt.isoformat(),
        days=days,
        reason=request.strip()[:500],
    )


def heuristic_extract_access(request: str) -> AccessSpec:
    lowered = request.casefold()
    access_level: AccessLevel = "read"
    if any(k in lowered for k in ("admin", "toàn quyền", "root", "quản trị", "superuser", "owner")):
        access_level = "admin"
    elif any(k in lowered for k in ("write", "ghi", "chỉnh sửa", "cập nhật", "deploy", "push", "modify", "edit")):
        access_level = "write"

    duration_days = 7
    dur_days = re.search(r"\b(\d{1,3})\s*(?:ngày|days?)\b", lowered)
    dur_weeks = re.search(r"\b(\d{1,2})\s*(?:tuần|weeks?)\b", lowered)
    dur_months = re.search(r"\b(\d{1,2})\s*(?:tháng|months?)\b", lowered)
    if dur_days:
        duration_days = int(dur_days.group(1))
    elif dur_weeks:
        duration_days = int(dur_weeks.group(1)) * 7
    elif dur_months:
        duration_days = int(dur_months.group(1)) * 30
    duration_days = max(1, min(90, duration_days))

    resource_match = re.search(
        r"(?:quyền\s+(?:đọc|ghi|xem|truy cập|admin|quản trị|toàn quyền)?|access\s+to|truy cập(?:\s+vào)?|vào hệ thống|hệ thống|thư mục|database|db|repo|github|aws|staging|production)\s+([^\.,;\n]{2,80})",
        request,
        re.IGNORECASE,
    )
    if resource_match:
        resource = resource_match.group(1).strip()
        resource = re.split(
            r"\b(?:trong\s+\d+|for\s+\d+|để|nhằm|phục vụ|với lý do)\b",
            resource,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
    else:
        resource = ""

    if len(resource) < 2:
        # Fallback: look for recognizable system names anywhere in the request
        known = re.search(
            r"\b((?:database|db|postgres|qdrant|aws|gcp|github|gitlab|jira|erp|crm|vpn|staging|production|prod|thư mục)[\w\s/-]{0,40})",
            request,
            re.IGNORECASE,
        )
        if known:
            resource = known.group(1).strip()
    if len(resource) < 2:
        raise InvalidWorkflowInput(
            "Vui lòng nêu rõ tên hệ thống, cơ sở dữ liệu hoặc thư mục cần cấp quyền (ví dụ: 'database staging', 'AWS Production', 'GitHub ragent')."
        )

    return AccessSpec(
        resource=resource[:120],
        access_level=access_level,
        duration_days=duration_days,
        justification=request.strip()[:500],
    )


def heuristic_extract_onboarding(request: str, default_department: str) -> OnboardingSpec:
    # Employee name extraction (preserve uppercase check for proper names).
    name_match = re.search(
        r"(?:[Oo]nboarding(?:\s+for)?|[Nn]ew\s+hire\s+onboarding(?:\s+for)?|[Nn]hân\s+(?:sự|viên)\s+(?:mới\s+)?|[Ứứ]ng\s+viên|[Cc]ho(?:\s+(?:anh|chị|bạn))?)\s+([A-ZÀ-Ỹ][^\.,;\n]{1,60})",
        request,
    )
    employee_name = ""
    if name_match:
        raw_name = name_match.group(1).strip()
        raw_name = re.split(
            r"\b(?:vị trí|chức danh|phòng|bộ phận|role|department|bắt đầu|nhận việc|ngày|từ|as|starting|start)\b|[,;\-–]",
            raw_name,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
        employee_name = raw_name
    if len(employee_name) < 2 or " " not in employee_name:
        raise InvalidWorkflowInput(
            "Vui lòng nêu rõ họ tên nhân sự mới (ví dụ: 'Onboarding Nguyễn Văn A, vị trí Backend Engineer, phòng ops, nhận việc 01/01')."
        )

    role_match = re.search(
        r"(?:vị trí|chức danh|làm|role|position)\s+([^\.,;\n]{2,60})",
        request,
        re.IGNORECASE,
    )
    if role_match:
        role_title = re.split(
            r"\b(?:phòng|bộ phận|tại|bắt đầu|nhận việc|ngày|từ|department)\b|[,;]",
            role_match.group(1).strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
    else:
        role_title = "Nhân viên mới"
    if len(role_title) < 2:
        role_title = "Nhân viên mới"

    dept_match = re.search(
        r"(?:phòng|bộ phận|team|department)\s+([A-Za-zÀ-ỹ0-9_-]{2,40})",
        request,
        re.IGNORECASE,
    )
    department = dept_match.group(1).strip().casefold() if dept_match else default_department
    if department in {"vận", "hành", "vận hành"}:
        department = "ops"
    elif department in {"tài", "chính", "tài chính", "kế toán"}:
        department = "finance"

    dates = parse_dates(request)
    start_date = (dates[0] if dates else (_today() + timedelta(days=7))).isoformat()

    lowered = f"{role_title} {request}".casefold()
    if any(k in lowered for k in ("engineer", "dev", "lập trình", "kỹ sư", "ai", "data", "it", "devops")):
        equipment = ["LAP-100", "MON-200", "KEY-300"]
        systems = ["SSO / Email", "VPN nội bộ", "GitHub / Jira", "Ragent Knowledge"]
    elif any(k in lowered for k in ("finance", "kế toán", "tài chính", "mua hàng", "procurement")):
        equipment = ["LAP-100", "MON-200"]
        systems = ["SSO / Email", "Hệ thống ERP / Kế toán", "Ragent Knowledge"]
    else:
        equipment = ["LAP-100", "KEY-300"]
        systems = ["SSO / Email", "VPN nội bộ", "Ragent Knowledge"]

    return OnboardingSpec(
        employee_name=employee_name[:120],
        role_title=role_title[:120],
        department=department[:100],
        start_date=start_date,
        equipment_bundle=equipment,
        systems=systems,
    )


def heuristic_extract_vendor_contract(request: str) -> VendorContractSpec:
    money = parse_money(request)
    if not money:
        raise InvalidWorkflowInput(
            "Vui lòng nêu rõ giá trị hợp đồng (ví dụ: 80 triệu, 120.000.000đ hoặc 5000 USD)."
        )
    contract_value, currency = money

    vendor_match = re.search(
        r"(?:nhà cung cấp|đối tác|công ty|vendor|với|của)\s+([A-ZÀ-Ỹa-zà-ỹ0-9][^\.,;\n]{1,60})",
        request,
        re.IGNORECASE,
    )
    vendor_name = ""
    if vendor_match:
        vendor_name = re.split(
            r"\b(?:dịch vụ|cung cấp|giá trị|trị giá|thời hạn|trong|gói|đã có|chưa có|không có|nda|hợp đồng|for|value|with|service)\b|[,;]",
            vendor_match.group(1).strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
    if len(vendor_name) < 2:
        raise InvalidWorkflowInput(
            "Vui lòng nêu rõ tên nhà cung cấp / đối tác (ví dụ: 'Duyệt hợp đồng nhà cung cấp FPT Cloud dịch vụ hạ tầng giá trị 80 triệu trong 12 tháng, đã có NDA')."
        )

    scope_match = re.search(
        r"(?:dịch vụ|cung cấp|phạm vi|hạng mục|về|for)\s+([^\.,;\n]{2,120})",
        request,
        re.IGNORECASE,
    )
    if scope_match:
        service_scope = re.split(
            r"\b(?:giá trị|trị giá|thời hạn|trong\s+\d+|đã có nda|chưa có nda)\b|[,;]",
            scope_match.group(1).strip(),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
    else:
        service_scope = request.strip()[:200]
    if len(service_scope) < 2:
        service_scope = request.strip()[:200]

    lowered = request.casefold()
    duration_months = 12
    months_match = re.search(r"\b(\d{1,2})\s*(?:tháng|months?)\b", lowered)
    years_match = re.search(r"\b(\d{1,2})\s*(?:năm|years?)\b", lowered)
    if months_match:
        duration_months = int(months_match.group(1))
    elif years_match:
        duration_months = int(years_match.group(1)) * 12
    duration_months = max(1, min(60, duration_months))

    has_nda = (
        any(k in lowered for k in ("nda", "bảo mật", "thỏa thuận bảo mật"))
        and not any(k in lowered for k in ("chưa có nda", "không có nda", "thiếu nda", "no nda", "without nda"))
    )

    return VendorContractSpec(
        vendor_name=vendor_name[:120],
        service_scope=service_scope[:300],
        contract_value=min(contract_value, 50_000_000_000),
        currency=currency,
        duration_months=duration_months,
        has_nda=has_nda,
    )
