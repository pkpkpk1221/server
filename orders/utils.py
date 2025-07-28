from .models import CompletedOrderDetail
from django.utils.timezone import now
from django.db import transaction
from .models import Order, OrderDetail, PrepackedOrder, PrepackedOrderDetail
from django.contrib.admin.views.main import ChangeList
from django.contrib import admin
from .models import OrderDetail

def move_to_completed(order_detail, inspector_name):
    try:
        CompletedOrderDetail.objects.create(
            order=order_detail.order,
            row_index=order_detail.row_index if order_detail.row_index is not None else 0,
            uploaded_file_name=order_detail.uploaded_file_name or "",
            delivery_number=order_detail.delivery_number,
            order_number=order_detail.order_number,
            site_name=order_detail.site_name,
            merged_order_number=order_detail.merged_order_number,
            order_date=order_detail.order_date,
            buyer_name=order_detail.buyer_name,
            recipient_name=order_detail.recipient_name,
            customs_number=order_detail.customs_number,
            buyer_id=order_detail.buyer_id,
            recipient_id=order_detail.recipient_id,
            barcode=order_detail.barcode,
            product_name=order_detail.product_name,
            quantity=order_detail.quantity,
            total_weight=order_detail.total_weight,
            address=order_detail.address,
            zipcode=order_detail.zipcode,
            remarks=order_detail.remarks,
            internet_purchase=order_detail.internet_purchase,
            is_pharmaceutical=order_detail.is_pharmaceutical,
            inspector_name=inspector_name,
            inspected_quantity=order_detail.quantity,
            completed_order=order_detail.order,
            picker_name=order_detail.picker_name,
            picking_started_at=order_detail.picking_started_at,
            picking_completed_at=order_detail.picking_completed_at,
            picked_quantity=order_detail.picked_quantity,

        )
        order_detail.delete()
        order_detail.order.is_completed = True
        order_detail.order.save(update_fields=["is_completed"])
        return True
    except Exception as e:
        print(f"❌ move_to_completed 실패: {type(e).__name__} - {e}")
        return False


def move_order_to_prepacked(order: Order) -> bool:
    details = list(order.details.all())
    print(f"🟡 검사 중: {order.order_number} - 총 {len(details)}건")

    prepacked_count = sum(1 for d in details if d.is_prepacked)
    for d in details:
        print(f"  ▶ is_prepacked={d.is_prepacked}, picked={d.picked_quantity}/{d.quantity}, started={d.picking_started_at}")

    if all(
        d.is_prepacked and
        d.picking_started_at is not None
        for d in details
    ):
        print(f"✅ 조건 만족: {order.order_number} - 선포장으로 이동")

        prepacked = PrepackedOrder.objects.create(
            original_order_number=order.order_number,
            site_name=order.site_name,
            recipient_name=order.recipient_name,
            picking_status="선포장",
        )

        for detail in details:
            PrepackedOrderDetail.objects.create(
                prepacked_order=prepacked,
                order=None,  # ✅ 주문 연결 끊기 (SET_NULL)
                row_index=detail.row_index,
                uploaded_file_name=detail.uploaded_file_name,
                delivery_number=detail.delivery_number,
                order_number=detail.order_number,
                site_name=detail.site_name,
                merged_order_number=detail.merged_order_number,
                order_date=detail.order_date,
                buyer_name=detail.buyer_name,
                recipient_name=detail.recipient_name,
                customs_number=detail.customs_number,
                buyer_id=detail.buyer_id,
                recipient_id=detail.recipient_id,
                internet_purchase=detail.internet_purchase,
                location_code=detail.location_code,
                stock_quantity=detail.stock_quantity,
                is_cancelled=detail.is_cancelled,
                barcode=detail.barcode,
                product_name=detail.product_name,
                quantity=detail.quantity,
                picked_quantity=detail.picked_quantity,
                total_weight=detail.total_weight,
                zipcode=detail.zipcode,
                address=detail.address,
                qty_x_price=detail.qty_x_price,
                is_pharmaceutical=detail.is_pharmaceutical,
                remarks=detail.remarks,
                created_at=detail.created_at,
                picking_started_at=detail.picking_started_at,
                is_prepacked=True,
                picker_name=detail.picker_name,
                picking_completed_at=detail.picking_completed_at,
            )

        order.delete()  # ✅ 연결 끊긴 상태에서 삭제
        return True

    print(f"❌ 조건 불충족: {order.order_number} - 이동 안 함 (선포장 {prepacked_count}/{len(details)})")
    return False




from django.db import transaction

def move_prepacked_to_order(prepacked: PrepackedOrder) -> bool:
    """
    하나의 PrepackedOrder 객체를 다시 Order 및 OrderDetail로 이동시킵니다.
    """
    try:
        with transaction.atomic():
            print(f"👉 [MOVE BACK] 복구 시작: {prepacked.original_order_number}")

            # ✅ 1. 기존 Order 객체가 있으면 삭제 (중복 방지)
            existing = Order.objects.filter(order_number=prepacked.original_order_number)
            if existing.exists():
                print(f"⚠️ 기존 Order 삭제: {prepacked.original_order_number}")
                existing.delete()

            # ✅ 2. 새 Order 객체 생성
            order = Order.objects.create(
                order_number=prepacked.original_order_number,
                site_name=prepacked.site_name,
                recipient_name=prepacked.recipient_name,
                order_date=prepacked.details.first().order_date if prepacked.details.exists() else None,
                delivery_number=prepacked.details.first().delivery_number if prepacked.details.exists() else "",
                customs_number=prepacked.details.first().customs_number if prepacked.details.exists() else "",
                buyer_name=prepacked.details.first().buyer_name if prepacked.details.exists() else "",
            )
            print(f"✅ 새 Order 생성 완료: {order.order_number}")

            # ✅ 3. PrepackedOrderDetail → OrderDetail 복사
            for detail in prepacked.details.all():
                OrderDetail.objects.create(
                    order=order,
                    row_index=detail.row_index or 0,
                    uploaded_file_name=detail.uploaded_file_name or "",
                    delivery_number=detail.delivery_number,
                    order_number=detail.order_number,
                    site_name=detail.site_name,
                    merged_order_number=detail.merged_order_number,
                    order_date=detail.order_date,
                    buyer_name=detail.buyer_name,
                    recipient_name=detail.recipient_name,
                    customs_number=detail.customs_number,
                    buyer_id=detail.buyer_id,
                    recipient_id=detail.recipient_id,
                    internet_purchase=detail.internet_purchase,
                    location_code=detail.location_code,
                    stock_quantity=detail.stock_quantity,
                    is_cancelled=detail.is_cancelled,
                    barcode=detail.barcode or "",
                    product_name=detail.product_name,
                    quantity=detail.quantity,
                    picked_quantity=detail.picked_quantity,
                    total_weight=detail.total_weight or 0.0,
                    zipcode=detail.zipcode or "",
                    address=detail.address or "",
                    qty_x_price=detail.qty_x_price or 0,
                    is_pharmaceutical=detail.is_pharmaceutical or "",
                    remarks=detail.remarks or "",
                    created_at=detail.created_at,
                    picking_started_at=detail.picking_started_at,
                    is_prepacked=True,
                    picking_status='선포장',  # ✅ 선포장 상태 유지
                    picker_name=detail.picker_name,
                    picking_completed_at=detail.picking_completed_at,
                    
                    
                )

            print(f"✅ {prepacked.original_order_number} - OrderDetail 복사 완료")

            # ✅ 4. PrepackedOrder 삭제
            prepacked.delete()
            print(f"🗑️ PrepackedOrder {prepacked.original_order_number} 삭제 완료")

            return True

    except Exception as e:
        print(f"❌ 복구 실패: {prepacked.original_order_number} - {type(e).__name__} - {e}")
        return False



from django.db.models import Q

def get_filtered_order_details(request):
    queryset = OrderDetail.objects.all()

    # GET 파라미터 기반 필터링
    q = request.GET.get("q", "")
    delivery_number = request.GET.get("delivery_number", "")
    picking_status = request.GET.get("picking_status", "")

    if q:
        queryset = queryset.filter(
            Q(order_number__icontains=q) |
            Q(product_name__icontains=q) |
            Q(recipient_name__icontains=q)
        )
    if delivery_number:
        queryset = queryset.filter(delivery_number=delivery_number)
    if picking_status:
        queryset = queryset.filter(picking_status=picking_status)

    return queryset




from django.db.models import Q
from .models import Order, OrderDetail



def get_filtered_order_details_from_orders(request):
    q = request.GET.get("q", "").strip()
    picking_status = request.GET.get("picking_status", "")

    # ✅ OrderDetail에서 직접 필터링
    details = OrderDetail.objects.all()

    if picking_status:
        if picking_status == "대기":
            details = details.filter(
                Q(order__picking_status="대기") |
                Q(order__picking_status__isnull=True) |
                Q(order__picking_status="")
            )
        else:
            details = details.filter(order__picking_status=picking_status)

    if q:
        details = details.filter(
            Q(order_number__icontains=q) |
            Q(delivery_number__icontains=q) |
            Q(product_name__icontains=q) |
            Q(barcode__icontains=q) |
            Q(site_name__icontains=q) |
            Q(recipient_name__icontains=q) |
            Q(order__order_number__icontains=q) |       # ✅ 주문번호 (부모)
            Q(order__site_name__icontains=q) |          # ✅ 사이트명 (부모)
            Q(order__recipient_name__icontains=q) |     # ✅ 수취인 (부모)
            Q(order__delivery_number__icontains=q)      # ✅ 송장번호 (부모)
        )

    return details