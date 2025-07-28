import openpyxl
import tempfile
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from .models import Order, OrderDetail
from django.utils.timezone import now
from datetime import datetime
from django.contrib import messages
from django.shortcuts import render
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count, Q, F
from .models import OrderDetail, CompletedOrderDetail, InspectionResult
from django.http import JsonResponse
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from .utils import move_to_completed
from django.utils import timezone
from django.contrib import admin
from django.urls import path
from django.shortcuts import redirect
from .models import Order, OrderDetail, InspectionResult
from .views import (
    upload_orders, download_orders,
    barcode_inspection_view, inspection_completed_view
)
from .models import CompletedOrderDetail
from django.template.response import TemplateResponse
from django.db.models import Count, Q, F
from django.contrib.admin import SimpleListFilter
from django.utils.html import format_html
from .models import PrepackedOrder, PrepackedOrderDetail
from .utils import move_order_to_prepacked, move_prepacked_to_order
from django.contrib import messages
from .models import BarcodeAlias
from django.utils.timezone import localtime, is_naive, make_aware
from .views import resolve_barcode
from rangefilter.filters import DateRangeFilter
from django.contrib import admin
from .models import BarcodeAlias, OrderDetail
from django.db.models import Max, Min, Sum, Avg
from django.contrib.admin.views.main import ChangeList
from io import BytesIO

from django.contrib.admin import AdminSite


from django.contrib import admin

admin.site.site_header = "INCAPE"
admin.site.site_title = "물류시스템"
admin.site.index_title = "물류시스템"        # 🔸 "사이트 관리" 부분

# 인스턴스 생성



class OrderDetailInline(admin.TabularInline):
    model = OrderDetail
    extra = 0
    can_delete = True
    readonly_fields = ('row_index', 'uploaded_file_name', 'picking_summary', 'picker_name')
    fields = (
        'barcode', 'product_name', 'quantity', 'picking_summary',  'remarks',
        'picker_name', 'uploaded_file_name', 
    )
    
    @admin.display(description="피킹 수량")
    def picking_summary(self, obj):
        return f"{obj.picked_quantity} / {obj.quantity}"


    def save_model(self, request, obj, form, change):
        if obj.row_index is None:
            obj.row_index = 0  # 또는 다른 기본값
        super().save_model(request, obj, form, change)


# ... (이전 코드) ...

class PickingStatusFilter(SimpleListFilter):
    title = "피킹 상태"
    parameter_name = "picking_status"

    def lookups(self, request, model_admin):
        return [
            ('대기', '대기'),
            ('피킹중', '피킹중'),
            ('완료', '완료'),
            ('선포장', '선포장'),
            ('미출고', '미출고'),  # ✅ 추가
        ]

    def queryset(self, request, queryset):
        value = self.value()

        if not value:
        # ✅ 전체 목록일 때는 filtering 하지 않음 → 미출고도 포함됨
            return queryset
        
        if value == "미출고":
        # 미출고만 필터링
            return queryset.filter(picking_status="미출고")

        # ✅ 나머지 필터는 '미출고' 제외
        queryset = queryset.exclude(picking_status="미출고")

        queryset = queryset.annotate(
            total_items=Count("details"),
            completed_items=Count("details", filter=Q(details__picked_quantity__gte=F("details__quantity"))),
            prepacked_items=Count("details", filter=Q(details__is_prepacked=True)),
            picking_started_items=Count("details", filter=Q(details__picking_started_at__isnull=False)),
        )

        if value == "완료":
            return queryset.filter(total_items=F("completed_items"))
        elif value == "선포장":
            return queryset.exclude(total_items=F("completed_items")).filter(total_items=F("prepacked_items"))
        elif value == "피킹중":
            return queryset.exclude(total_items=F("completed_items")).exclude(total_items=F("prepacked_items")).filter(picking_started_items__gt=0)
        elif value == "대기":
            return queryset.exclude(total_items=F("completed_items")).exclude(total_items=F("prepacked_items")).filter(picking_started_items=0)

        return queryset

# ... (나머지 코드) ...

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'order_number', 'site_name', 'order_date', 'delivery_number',
        'recipient_name', 'customs_number', 'order_group_count',
        'picking_status', 'picker_name', 
    )
    list_per_page = 100
    search_fields = [
        'buyer_name',            # 구매자
        'recipient_name',        # 수취인
        'delivery_number',       # 송장번호
        'site_name',             # 쇼핑몰
        'order_number',          # 주문번호
        'details__barcode',      # 잔코드
        'details__product_name', # 상품명
        'details__picker_name',  # 피킹담당자
    ]
    list_filter = [PickingStatusFilter]
    change_list_template = "admin/orders/order_change_list.html"
    readonly_fields = (
        'created_at', 'picking_started_time_summary',
        'picker_name', 'picking_completed_time_summary', 'picking_status'
    )
    fields = (
        'order_number', 'site_name', 'order_date', 'delivery_number',
        'buyer_name', 'recipient_name', 'customs_number', 'created_at', 'picking_started_time_summary',
        'picker_name', 'picking_completed_time_summary', 'picking_status', 
    )
    inlines = [OrderDetailInline]

    actions = ["move_selected_to_prepacked", "mark_as_not_shipped", "unmark_as_not_shipped"]

    def get_actions(self, request):
        actions = super().get_actions(request)
        if 'delete_selected' in actions:
            actions['delete_selected'] = (
                actions['delete_selected'][0],  # 실제 함수
                'delete_selected',             # 코드 이름
                '🗑️ 선택 항목 삭제'              # ✅ 사용자에게 보이는 이름
            )
        return actions

    @admin.action(description="🚫 선택 항목을 '미출고' 상태로 표시")
    def mark_as_not_shipped(modeladmin, request, queryset):
        updated = queryset.update(picking_status='미출고')
        modeladmin.message_user(request, f"{updated}건을 '미출고' 상태로 표시했습니다.")

    def picking_started_time_summary(self, obj):
        print(f"🧪 [DEBUG] Order: {obj.order_number}")

        details = obj.details.filter(picking_started_at__isnull=False).order_by("picking_started_at")
        print(f"🧪 [DEBUG] picking_started_at 개수: {details.count()}")

        first_started = details.values_list("picking_started_at", flat=True).first()
        print(f"🧪 [DEBUG] first_started: {first_started}")

        if first_started:
            print(f"🧪 [DEBUG] is_naive: {is_naive(first_started)}")
            aware_time = make_aware(first_started) if is_naive(first_started) else first_started
            formatted = localtime(aware_time).strftime("%Y-%m-%d %H:%M")
            print(f"🧪 [DEBUG] formatted: {formatted}")
            return formatted

        return "-"
    picking_started_time_summary.short_description = "피킹 시작시간"

    @admin.display(description="피킹 완료시간")
    def picking_completed_time_summary(self, obj):
        details = obj.details.all()

        if details and all(d.picked_quantity >= d.quantity for d in details):
            latest_time = (
                details.exclude(picking_completed_at__isnull=True)
                .order_by('-picking_completed_at')
                .values_list('picking_completed_at', flat=True)
                .first()
            )
            if latest_time:
                from django.utils.timezone import is_naive, make_aware, localtime
                if is_naive(latest_time):
                    latest_time = make_aware(latest_time)
                return localtime(latest_time).strftime("%Y-%m-%d %H:%M")
        return "-"

    picking_completed_time_summary.short_description = "피킹 완료시간"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("details")
        
    def order_group_count(self, obj):
        return f"{obj.details.count()}건"
    order_group_count.short_description = "목품수"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path("upload_excel/", self.admin_site.admin_view(upload_orders), name="orders_upload_excel"),
            path("download_excel/", self.admin_site.admin_view(download_orders), name="orders_download_excel"),
        
            path("barcode_inspection/", self.admin_site.admin_view(barcode_inspection_view), name="barcode_inspection"),
            path("inspection_completed/", self.admin_site.admin_view(inspection_completed_view), name="inspection_completed"),
        ]
        return custom_urls + urls

    def changelist_view(self, request, extra_context=None):
        if extra_context is None:
            extra_context = {}
        # ✅ GET 파라미터를 템플릿에서 쓸 수 있도록 전달
        extra_context['picking_status'] = request.GET.get('picking_status', '')
        return super().changelist_view(request, extra_context=extra_context)

    def picker_names_summary(self, obj):
        first_started = (
            obj.details
            .filter(picking_started_at__isnull=False)
            .exclude(picker_name__isnull=True)
            .exclude(picker_name__exact='')
            .order_by('picking_started_at')
            .first()
        )
        return first_started.picker_name if first_started else "-"
    picker_names_summary.short_description = "피킹 담당자"


    def picking_summary(self, obj):
        print(f"🧪 DEBUG: Order {obj.id} - picking_status = {obj.picking_status}")
        # ✅ DB에서 설정된 picking_status 값이 '미출고'라면 우선 표시
        if obj.picking_status == '미출고':
            return "❌ 미출고"

        details = obj.details.all()
        total = details.count()

        completed = details.filter(picked_quantity__gte=F('quantity')).count()
        prepacked = details.filter(is_prepacked=True).count()
        started = details.filter(picking_started_at__isnull=False).count()

        if total == 0:
            return "-"  # detail도 없고 미출고도 아닌 경우는 그냥 비움

        if completed == total:
            return "✅ 완료"
        if prepacked == total:
            return "📦 선포장"
        if started > 0:
            return "❗피킹중"

        return "☑️ 대기"

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)

        for obj in formset.deleted_objects:
            obj.delete()

        for form_instance in formset.forms:
            obj = form_instance.instance
            if obj in formset.deleted_objects:
                continue

        
            
            if obj.row_index is None:
                obj.row_index = 0
            if obj.order and not obj.delivery_number:
                obj.delivery_number = obj.order.delivery_number
            if obj.order and not obj.order_number:
                obj.order_number = obj.order.order_number

            # cleaned_data에서 안전하게 값 가져오기
            obj.picked_quantity = form_instance.cleaned_data.get("picked_quantity", 0)
            obj.quantity = form_instance.cleaned_data.get("quantity", 0)

      

            # ✅ 최초 진입 시 피킹 시작시간 기록
            if not obj.picking_started_at:
                obj.picking_started_at = timezone.now()
                

            # ✅ 피킹 담당자 자동 설정
            if not obj.picker_name:
                
                if request.user.is_authenticated:
                    obj.picker_name = request.user.get_full_name() or request.user.username
                else:
                    obj.picker_name = "미확인 사용자"

            # ✅ 피킹 상태 업데이트
            if obj.picked_quantity >= obj.quantity and obj.quantity > 0:
                obj.picking_status = '피킹완료'
                if not obj.picking_completed_at:
                    obj.picking_completed_at = timezone.now()
            elif obj.picked_quantity > 0:
                obj.picking_status = '피킹중'
            else:
                obj.picking_status = '대기'
                obj.picking_completed_at = None
       
            obj.save()

        formset.save_m2m()

    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.filter(is_completed=False)

    @admin.action(description="↩️ '미출고' 상태 복구 (대기 상태로)")
    def unmark_as_not_shipped(modeladmin, request, queryset):
        updated = queryset.filter(picking_status='미출고').update(picking_status='대기')
        modeladmin.message_user(request, f"✅ {updated}건을 '대기' 상태로 복구했습니다.")

    @admin.action(description="➡️ 선포장 목록으로 이동")
    def move_selected_to_prepacked(modeladmin, request, queryset):
        success_count = 0
        fail_count = 0

        for order in queryset:
            if move_order_to_prepacked(order):
                success_count += 1
            else:
                fail_count += 1

        messages.info(
            request,
            f"✅ 성공: {success_count}건 / ❌ 실패: {fail_count}건"
        )

class PrepackedOrderDetailInline(admin.TabularInline):
    model = PrepackedOrderDetail
    fk_name = 'prepacked_order' 
    can_delete = True
    extra = 0
    readonly_fields = ('row_index', 'uploaded_file_name', 'picking_summary', 'picker_name')
    fields = (
        'barcode', 'product_name', 'quantity', 'picking_summary', 'remarks',
        'picker_name', 'uploaded_file_name', 
    )

    @admin.display(description="피킹 수량")
    def picking_summary(self, obj):
        return f"{obj.picked_quantity} / {obj.quantity}"

@admin.register(PrepackedOrder)
class PrepackedOrderAdmin(admin.ModelAdmin):
    list_per_page = 100
    list_display = (
        'original_order_number', 'site_name', 'get_order_date', 'get_delivery_number',
        'recipient_name', 'get_customs_number', 'order_group_count',
        'picking_summary', 'picker_names_summary', 'created_at',
    )
    search_fields = ['site_name', 'recipient_name', 'original_order_number', 'details__delivery_number']
    list_filter = [PickingStatusFilter]
    actions = ["move_prepacked_to_order"]
    readonly_fields = (
        'created_at', 'get_order_date', 'get_delivery_number',
        'get_customs_number', 'picker_names_summary', 'picking_started_time_summary',
         
    )

    fields = (
        'original_order_number', 'site_name', 'recipient_name', 'created_at',
        'get_order_date', 'get_delivery_number', 'get_customs_number', 'picker_names_summary',
        'picking_started_time_summary', 
    )
    inlines = [PrepackedOrderDetailInline]

    def get_actions(self, request):
        actions = super().get_actions(request)
        if 'delete_selected' in actions:
            actions['delete_selected'] = (
                actions['delete_selected'][0],  # 실제 함수
                'delete_selected',             # 코드 이름
                '🗑️ 선택 항목 삭제'              # ✅ 사용자에게 보이는 이름
            )
        return actions

    def get_order_date(self, obj):
        detail = obj.details.first()
        return detail.order_date if detail else "-"
    get_order_date.short_description = "주문일자"

    def get_delivery_number(self, obj):
        detail = obj.details.first()
        return detail.delivery_number if detail else "-"
    get_delivery_number.short_description = "송장번호"

    def get_customs_number(self, obj):
        detail = obj.details.first()
        return detail.customs_number if detail else "-"
    get_customs_number.short_description = "통관번호"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("details")
        
    def order_group_count(self, obj):
        return f"{obj.details.count()}건"
    order_group_count.short_description = "목품수"

    @admin.display(description="피킹 시작시간")
    def picking_started_time_summary(self, obj):
        first = obj.details.exclude(picking_started_at=None).order_by("picking_started_at").first()
        if first and first.picking_started_at:
            ts = first.picking_started_at
            if is_naive(ts):
                ts = make_aware(ts)
            return localtime(ts).strftime("%Y-%m-%d %H:%M")
        return "-"

    

    def picker_names_summary(self, obj):
        # 선포장 주문의 경우, 해당 OrderDetail의 picker_name을 가져옵니다.
        # PrepackedOrder는 원래 Order에서 이동된 것이므로, OrderDetail의 picker_name을 참조합니다.
        first_with_picker = (
            obj.details
            .exclude(picker_name__isnull=True) 
            .exclude(picker_name__exact='')
            .order_by('picking_started_at')
            .first()
        )
        return first_with_picker.picker_name if first_with_picker else "-"
    picker_names_summary.short_description = "피킹 담당자"

    def picking_summary(self, obj):
        if obj.details.count() > 0:
            # PrepackedOrder는 항상 '선포장' 상태로 간주
            return "📦 선포장" 
        return "-" 

    @admin.action(description="➡️ 주문 목록으로 되돌리기")
    def move_prepacked_to_order(self, request, queryset): # Django Admin 액션의 표준 인자
        success_count = 0
        fail_count = 0

        # import 된 move_prepacked_to_order 함수를 명시적으로 호출
        for prepacked in queryset:
            if move_prepacked_to_order(prepacked): # utils.py의 함수에 prepacked 객체 하나씩 전달
                success_count += 1
            else:
                fail_count += 1

        messages.success(request, f"✅ 성공: {success_count}건 / ❌ 실패: {fail_count}건")
        




from django.utils.translation import gettext_lazy as _
from django.contrib.admin import SimpleListFilter
from django import forms

class DateRangeForm(forms.Form):
    start_date = forms.DateField(label='시작일', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    end_date = forms.DateField(label='종료일', required=False, widget=forms.DateInput(attrs={'type': 'date'}))

class CreatedAtDateRangeFilter(SimpleListFilter):
    title = _('날짜 범위')
    parameter_name = 'created_at_range'

    template = 'admin/date_range_filter.html'  # 커스텀 템플릿 필요

    def lookups(self, request, model_admin):
        return ()

    def queryset(self, request, queryset):
        if self.used_parameters.get('start_date'):
            queryset = queryset.filter(created_at__gte=self.used_parameters['start_date'])
        if self.used_parameters.get('end_date'):
            queryset = queryset.filter(created_at__lte=self.used_parameters['end_date'])
        return queryset

    def choices(self, changelist):
        yield {
            'selected': False,
            'query_string': changelist.get_query_string({}, remove=self.expected_parameters()),
            'display': _('전체 초기화'),
        }

    def expected_parameters(self):
        return ['start_date', 'end_date']

    def value(self):
        return None

@admin.register(InspectionResult)
class InspectionResultAdmin(admin.ModelAdmin):
    def changelist_view(self, request, extra_context=None):
        return redirect('/admin/orders/order/barcode_inspection/')  # ✅ 검수 시작 화면으로 이동

    def has_add_permission(self, request): return None
    def has_change_permission(self, request, obj=None): return True
    def has_delete_permission(self, request, obj=None): return True

    class Meta:
        verbose_name = "검수 시작하기"
        verbose_name_plural = "검수 시작하기"


class CompletedOrder(Order):
    class Meta:
        proxy = True
        verbose_name = "3. 완료 주문"
        verbose_name_plural = "3. 완료 목록"


class CompletedOrderDetailInline(admin.TabularInline):
    model = CompletedOrderDetail
    fk_name = 'completed_order' 
    extra = 0
    readonly_fields = (
        'product_name', 'quantity', 'barcode',
        'inspected_quantity', 'inspector_name',
        'is_completed', 'completed_at', 'picker_name',
    )
    fields = (
        'product_name', 'quantity', 'barcode',
        'inspected_quantity', 'inspector_name',
        'is_completed', 'completed_at', 'picker_name',
    )

from rangefilter.filters import DateTimeRangeFilter
# ✅ 검수완료 주문 목록



@admin.register(CompletedOrder)
class CompletedOrderAdmin(admin.ModelAdmin):
    list_per_page = 100
    list_display = (
        'order_number', 'site_name', 'order_date', 'delivery_number',
        'recipient_name', 'customs_number', 'order_group_count',
        'inspector_names', 'picker_name_summary', 
        'picking_started_time', 'picking_completed_time', 'inspection_completed_time',
    )
    readonly_fields = (
        'created_at', 'picker_name_summary',
        'picking_started_time', 'picking_completed_time', 'inspection_completed_time', 
    )
    fields = (
        'order_number', 'site_name', 'order_date', 'delivery_number',
        'buyer_name', 'recipient_name', 'customs_number', 'created_at',
        'picker_name_summary', 'picking_started_time', 'picking_completed_time', 'inspection_completed_time', 
        
    )
    search_fields = [
        'order_number',       # 주문번호
        'recipient_name',     # 수취인
        'delivery_number',    # 송장번호
        'customs_number',     # 통관번호
        'site_name',
        'completed_details__barcode',        # 잔코드
        'completed_details__product_name',   # 상품명
        'completed_details__inspector_name', # 검수자
    ]
    change_list_template = "admin/orders/complete_list.html"

    def get_actions(self, request):
        actions = super().get_actions(request)
        if 'delete_selected' in actions:
            actions['delete_selected'] = (
                actions['delete_selected'][0],  # 실제 함수
                'delete_selected',             # 코드 이름
                '🗑️ 선택 항목 삭제'              # ✅ 사용자에게 보이는 이름
            )
        return actions

    inlines = [CompletedOrderDetailInline]
    list_filter = [
        ('completed_details__completed_at', DateTimeRangeFilter),
        
    ]

    def get_queryset(self, request):
        qs = super().get_queryset(request).filter(is_completed=True)

        qs = qs.annotate(
            latest_completed_at=Max("completed_details__completed_at"),
            total_items=Count("completed_details"),
            
             
        )

        filter_field = request.GET.get('date_filter_type')
        from_value = request.GET.get('from')
        to_value = request.GET.get('to')

        if not filter_field:
            return qs

        # ✅ 날짜가 들어왔는데 시각이 빠진 경우 처리
        def parse_datetime_safe(value, is_start):
            try:
                # 시각이 포함되어 있으면 그대로
                return make_aware(datetime.fromisoformat(value))
            except ValueError:
                try:
                    # 시각이 없으면 보정해서 넣음
                    date = datetime.strptime(value, "%Y-%m-%d").date()
                    return make_aware(datetime.combine(date, time.min if is_start else time.max))
                except ValueError:
                    return None

        from_dt = parse_datetime_safe(from_value, True)
        to_dt = parse_datetime_safe(to_value, False)

        if not from_dt or not to_dt:
            return qs

        field_mapping = {
            'order_date': 'order_date',
            'picking_started_at': 'completed_details__picking_started_at',
            'picking_completed_at': 'completed_details__picking_completed_at',
            'inspection_completed_at': 'completed_details__completed_at',
        }

        actual_field = field_mapping.get(filter_field)
        if actual_field:
            qs = qs.filter(**{f"{actual_field}__range": [from_dt, to_dt]})

        return qs
        

    def order_group_count(self, obj):
        return f"{obj.completed_details.count()}건"
    order_group_count.short_description = "품목수"
    order_group_count.admin_order_field = "total_items"

    def inspector_names(self, obj):
        inspectors = obj.completed_details.values_list('inspector_name', flat=True)
        unique_names = set(filter(None, inspectors))
        return ", ".join(sorted(unique_names))
    inspector_names.short_description = "검수자명"
     

    
    def picker_name_summary(self, obj):
        detail = (
            obj.completed_details
            .filter(picking_started_at__isnull=False)
            .exclude(picker_name__isnull=True)
            .exclude(picker_name__exact='')
            .order_by('picking_started_at')
            .first()
        )
        return detail.picker_name if detail else "-"
    picker_name_summary.short_description = "피킹 담당자"

    def picking_started_time(self, obj):
        first = (
            obj.completed_details
            .filter(picking_started_at__isnull=False)
            .order_by('picking_started_at')
            .values_list('picking_started_at', flat=True)
            .first()
        )
        if first:
            if is_naive(first):
                first = make_aware(first)
            return localtime(first).strftime("%Y-%m-%d %H:%M")
        return "-"
    picking_started_time.short_description = "피킹 시작시간"

    def picking_completed_time(self, obj):
        details = obj.completed_details.all()
        if details and all(d.picked_quantity >= d.quantity for d in details):
            latest = (
                details
                .exclude(picking_completed_at__isnull=True)
                .order_by('-picking_completed_at')
                .values_list('picking_completed_at', flat=True)
                .first()
            )
            if latest:
                if is_naive(latest):
                    latest = make_aware(latest)
                return localtime(latest).strftime("%Y-%m-%d %H:%M")
        return "-"
    picking_completed_time.short_description = "피킹 완료시간"

    def inspection_completed_time(self, obj):
        latest = (
            obj.completed_details
            .exclude(completed_at__isnull=True)
            .order_by('-completed_at')
            .values_list('completed_at', flat=True)
            .first()
        )
        if latest:
            if is_naive(latest):
                latest = make_aware(latest)
            return localtime(latest).strftime("%Y-%m-%d %H:%M")
        return "-"
    inspection_completed_time.short_description = "검수 완료시간"
    inspection_completed_time.admin_order_field = "latest_completed_at" 
    
    
    

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('download_filtered/', self.admin_site.admin_view(self.download_filtered), name='completedorder_download_filtered'),
        ]
        return custom_urls + urls

    def download_filtered(self, request):
        model = self.model
        opts = model._meta

        # ✅ ChangeList 객체 생성 (Django 5.1용)
        changelist = ChangeList(
            request,
            model,
            self.list_display,
            self.list_display_links,
            self.list_filter,
            self.date_hierarchy,
            self.search_fields,
            self.list_select_related,
            self.list_per_page,
            self.list_max_show_all,
            self.list_editable,
            self,
            self.sortable_by,
            self.search_help_text,
        )

        queryset = changelist.get_queryset(request)

        # ✅ 엑셀 생성
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "완료 주문 목록"
        ws.append([
            "통합주문번호", "사이트명", "수취인", "송장번호", "상품명", "수량", "검수수량", "검수자", "피킹담당자", "검수완료일시"
        ])

        for order in queryset.distinct():
            for detail in order.completed_details.all():
                ws.append([
                    order.order_number,
                    order.site_name,
                    order.recipient_name,
                    detail.delivery_number,
                    detail.product_name,
                    detail.quantity,
                    detail.inspected_quantity,
                    detail.inspector_name or "",
                    detail.picker_name or "",
                    detail.completed_at.strftime("%Y-%m-%d %H:%M") if detail.completed_at else ""
                ])

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        timestamp = datetime.now().strftime("%Y%m%d%H%M")

        response = HttpResponse(
            output,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="completed_orders_{timestamp}.xlsx"'
        return response

    

from .models import PickingListProxy
from django.shortcuts import redirect
from django.contrib import admin

@admin.register(PickingListProxy)
class PickingListProxyAdmin(admin.ModelAdmin):
    def changelist_view(self, request, extra_context=None):
        # 피킹 리스트 페이지로 이동
        return redirect('picking_home')  # 이 URL은 views.py에서 처리됨

    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False


@admin.register(BarcodeAlias)
class BarcodeAliasAdmin(admin.ModelAdmin):
    list_per_page = 100
    list_display = (
        'alias_barcode',
        'original_barcode',
        'product_name',
        'created_by',
        'created_at',
    )
    list_filter = [("created_at", DateRangeFilter)]
    search_fields = ('alias_barcode', 'original_barcode', 'product_name', 'created_by__username')
    fields = ('alias_barcode', 'original_barcode', 'product_name')
    change_list_template = "admin/orders/barcodealias_changelist.html"

    def save_model(self, request, obj, form, change):
        if not obj.pk:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    
    # ✅ 필터/검색 적용된 행만 다운로드
    def download_filtered(self, request):
        changelist = self.get_changelist_instance(request)
        queryset = changelist.get_queryset(request)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Filtered Barcodes"
        ws.append(["리뉴얼 바코드", "기존 바코드", "상품명", "등록자", "등록일"])

        for obj in queryset:
            ws.append([
                obj.alias_barcode,
                obj.original_barcode,
                obj.product_name or "",
                obj.created_by.username if obj.created_by else "",
                obj.created_at.strftime("%Y-%m-%d %H:%M") if obj.created_at else ""
            ])

        timestamp = datetime.now().strftime("%Y%m%d%H%M")
        filename = f"barcodealias_{timestamp}.xlsx"

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        wb.save(response)
        return response

    # ✅ 관리자용 URL 추가
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('download/', self.admin_site.admin_view(self.download_filtered), name='barcodealias_download_filtered'),
        ]
        return custom_urls + urls

    

BarcodeAlias._meta.verbose_name = "4. 잔코드 매핑"
BarcodeAlias._meta.verbose_name_plural = "4. 잔코드 매핑 목록"
