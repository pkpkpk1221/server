import openpyxl
import tempfile
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from .models import Order, OrderDetail
from django.utils.timezone import now
from datetime import datetime
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count, Q, F
from .models import OrderDetail, CompletedOrderDetail, InspectionResult
from django.http import JsonResponse
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from .utils import move_to_completed, get_filtered_order_details
from django.utils import timezone
from .models import BarcodeAlias
from collections import defaultdict
from django.contrib.auth.decorators import login_required
from .models import Order
from django.utils.http import unquote
from io import BytesIO
from .utils import get_filtered_order_details_from_orders
from urllib.parse import unquote
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_protect


from django.shortcuts import redirect, render


def landing(request):
    if request.user.is_authenticated:
        return redirect('/admin/')  # 로그인된 경우 → 관리자 페이지로 이동
    return redirect('/admin/login/?next=/admin/')

def resolve_barcode(barcode):
    visited = set()
    current = barcode
    first_alias = None

    while True:
        if current in visited:
            break
        visited.add(current)

        alias = BarcodeAlias.objects.filter(alias_barcode=current).first()
        if alias:
            if not first_alias:
                first_alias = alias
            current = alias.original_barcode
        else:
            break

    return {
        "mapped_barcode": current,
        "matched_alias_id": first_alias.id if first_alias else None,
        "matched_alias_barcode": first_alias.alias_barcode if first_alias else None,
        "original_barcode": first_alias.original_barcode if first_alias else None,
    }

# ✅ 이 함수가 반드시 있어야 함
def resolve_barcode_view(request):
    barcode = request.GET.get("barcode")
    if not barcode:
        return JsonResponse({"success": False, "error": "바코드 누락."})

    try:
        result = resolve_barcode(barcode)
        return JsonResponse({"success": True, **result})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)})

@staff_member_required
@csrf_protect
def toggle_prepack_status(request):
    if request.method == 'POST':
        delivery_number = request.POST.get("delivery_number")
        status_raw = request.POST.get("status", "").lower()
        status = status_raw in ["1", "true", "True"]

        # ✅ OrderDetail에 선포장 여부 업데이트
        OrderDetail.objects.filter(delivery_number=delivery_number).update(is_prepacked=status)

        # ✅ 해당 송장번호에 속한 Order들의 상태 업데이트
        order_ids = (
            OrderDetail.objects
            .filter(delivery_number=delivery_number)
            .values_list('order_id', flat=True)
            .distinct()
        )

        for order in Order.objects.filter(id__in=order_ids):
            order.update_picking_status()

        return JsonResponse({"success": True})

    return JsonResponse({"success": False, "error": "Invalid request method."})


@staff_member_required
def order_detail(request, pk):
    order = get_object_or_404(Order, pk=pk)
    same_order_items = Order.objects.filter(order_number=order.order_number)
    return render(request, 'order_detail.html', {
        'order': order,
        'same_order_items': same_order_items
    })



@staff_member_required
def complete_inspection_view(request):
    delivery_number = request.GET.get("delivery_number")
    print(f"\n--- ✅ 검수 완료 처리 시작: 송장번호 = {delivery_number} ---")

    if not delivery_number:
        return JsonResponse({"success": False, "error": "송장번호가 없습니다."})

    order_details = list(OrderDetail.objects.filter(delivery_number=delivery_number))

    # ✅ OrderDetail이 없더라도 CompletedOrderDetail에 이미 완료된 경우 OK 처리
    if not order_details:
        if CompletedOrderDetail.objects.filter(delivery_number=delivery_number).exists():
            print("⚠️ 이미 완료된 항목이므로 검수 완료 처리 생략")
            return JsonResponse({
                "success": True,
                "message": "이미 검수 완료된 송장입니다."
            })
        return JsonResponse({"success": False, "error": "해당 송장번호에 해당하는 주문이 없습니다."})

    # ✅ 전량 검수로 간주하고 InspectionResult 생성/업데이트
    created_results = []
    for detail in order_details:
        inspected_qty = detail.quantity
        result, created = InspectionResult.objects.get_or_create(
            delivery_number=delivery_number,
            barcode=detail.barcode,
            defaults={
                "product_name": detail.product_name,
                "ordered_quantity": detail.quantity,
                "inspected_quantity": inspected_qty,
                "is_completed": True,
            }
        )
        if not created:
            result.inspected_quantity = inspected_qty
            result.is_completed = True
            result.save()
        created_results.append(result)

    # ✅ 검수 미완료 항목 체크
    incomplete = [r for r in created_results if r.inspected_quantity < r.ordered_quantity]
    if incomplete:
        return JsonResponse({
            "success": False,
            "error": "검수 미완료 항목이 있습니다.",
            "details": [
                {
                    "product_name": i.product_name,
                    "ordered_quantity": i.ordered_quantity,
                    "inspected_quantity": i.inspected_quantity,
                }
                for i in incomplete
            ]
        })

    inspector_name = request.user.username if request.user.is_authenticated else "unknown"
    success_count = 0

    for detail in order_details:
        if move_to_completed(detail, inspector_name):
            success_count += 1

    # ✅ 완료 상태 갱신
    InspectionResult.objects.filter(delivery_number=delivery_number).update(is_completed=True)

    print(f"✅ 이동 완료: {success_count}건")
    return JsonResponse({
        "success": True,
        "message": f"{success_count}건이 검수 완료 목록으로 이동되었습니다.",
        "moved_count": success_count
    })



from collections import defaultdict
from hashlib import sha256
import json

def calculate_orderdetail_hash(details):
    key_fields = [
        "barcode", "product_name", "quantity", "delivery_number",
        "recipient_name", "address", "remarks"
    ]
    normalized = [
        {k: str(d.get(k) or "").strip() for k in key_fields}
        for d in details
    ]
    sorted_data = sorted(normalized, key=lambda x: json.dumps(x, sort_keys=True))
    return sha256(json.dumps(sorted_data, sort_keys=True).encode("utf-8")).hexdigest()


@staff_member_required
def upload_orders(request):
    if request.method == 'POST' and request.FILES.get('excel_file'):
        excel_file = request.FILES['excel_file']
        wb = openpyxl.load_workbook(excel_file)
        ws = wb.active
        filename = excel_file.name

        headers = [cell.value for cell in ws[1]]
        total_rows = ws.max_row - 1
        success_count = 0
        fail_count = 0
        skipped_count = 0
        order_number_set = set()

        grouped_orders = defaultdict(list)
        for idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
            row_dict = {headers[i]: cell.value for i, cell in enumerate(row)}
            row_dict["_row_index"] = idx
            grouped_orders[row_dict.get("통합주문번호")].append(row_dict)

        for order_number, row_list in grouped_orders.items():
            has_prepacked = any(
                str(r.get("선포장") or "").strip() in ["1", "True", "TRUE", "true", "예", "O", "必要", "R"]
                for r in row_list
            )

            existing_order = Order.objects.filter(order_number=order_number).first()
            if existing_order and existing_order.details.exists():
                existing_details = existing_order.details.all()

                existing_data = [
                    {
                        "barcode": d.barcode,
                        "product_name": d.product_name,
                        "quantity": d.quantity,
                        "delivery_number": d.delivery_number,
                        "recipient_name": d.recipient_name,
                        "address": d.address,
                        "remarks": d.remarks
                    }
                    for d in existing_details
                ]
                uploaded_data = [
                    {
                        "barcode": r.get("잔코드") or r.get("원본잔코드") or "",
                        "product_name": r.get("상품명") or "",
                        "quantity": int(r.get("수량") or 0),
                        "delivery_number": (r.get("송장번호") or r.get("운송장번호") or "").strip(),
                        "recipient_name": r.get("수취인명") or "",
                        "address": r.get("배송지") or "",
                        "remarks": r.get("비고") or "",
                    }
                    for r in row_list
                ]

                existing_hash = calculate_orderdetail_hash(existing_data)
                uploaded_hash = calculate_orderdetail_hash(uploaded_data)

                if existing_hash == uploaded_hash:
                    messages.warning(request, f"⚠️ 중복된 주문 {order_number} 건은 건너뜁니다.")
                    skipped_count += len(row_list)
                    continue

            # 신규 등록
            first_row = row_list[0]
            try:
                order, created = Order.objects.get_or_create(
                    order_number=order_number,
                    defaults={
                        'site_name': first_row.get("사이트명"),
                        'delivery_number': (first_row.get("송장번호") or first_row.get("운송장번호") or "").strip(),
                        'order_date': first_row.get("주문일자") if isinstance(first_row.get("주문일자"), datetime) else None,
                        'buyer_name': first_row.get("구매자명") or "",
                        'recipient_name': first_row.get("수취인명") or "",
                        'customs_number': str(first_row.get("통관고유번호") or ""),
                        'is_prepacked': has_prepacked,
                    }
                )
                if not created and order.is_prepacked != has_prepacked:
                    order.is_prepacked = has_prepacked
                    order.save()

                for row_dict in row_list:
                    is_prepacked = has_prepacked
                    OrderDetail.objects.create(
                        order=order,
                        row_index=row_dict["_row_index"],
                        uploaded_file_name=filename,
                        order_number=order_number,
                        delivery_number=(row_dict.get("송장번호") or row_dict.get("운송장번호") or "").strip(),
                        site_name=row_dict.get("사이트명"),
                        order_date=row_dict.get("주문일자") if isinstance(row_dict.get("주문일자"), datetime) else None,
                        buyer_name=row_dict.get("구매자명") or "",
                        recipient_name=row_dict.get("수취인명") or "",
                        customs_number=str(row_dict.get("통관고유번호") or ""),
                        buyer_id=row_dict.get("구매자번호") or "",
                        recipient_id=row_dict.get("수취인번호") or "",
                        internet_purchase=bool(row_dict.get("인터넷구매날짜")),
                        location_code=row_dict.get("위치코드") or "",
                        stock_quantity=int(row_dict.get("재고수량") or 0),
                        is_cancelled=str(row_dict.get("취소여부") or "").strip() in ["1", "True", "TRUE", "true", "예", "O"],
                        picking_status=row_dict.get("피킹상태") or "대기",
                        barcode=row_dict.get("잔코드") or row_dict.get("원본잔코드") or "",
                        product_name=row_dict.get("상품명") or "",
                        quantity=int(row_dict.get("수량") or 0),
                        total_weight=float(row_dict.get("개별무게") or 0),
                        zipcode=row_dict.get("우편번호") or "",
                        address=row_dict.get("배송지") or "",
                        qty_x_price=float(row_dict.get("개별원화사입가") or 0),
                        is_pharmaceutical=row_dict.get("의약품여부") == "의약품",
                        remarks=row_dict.get("비고") or "",
                        is_prepacked=is_prepacked
                    )
                    success_count += 1
                    order_number_set.add(order_number)
            except Exception as e:
                print(f"[Order {order_number}] Error: {e}")
                fail_count += len(row_list)

        messages.success(request,
            f"✅ 등록 완료: 성공 {success_count}건 | 중복 제외 {skipped_count}건 | 실패 {fail_count}건 — 📦 총 {len(order_number_set)}건 주문"
        )
        return redirect("admin:orders_order_changelist")

    return render(request, 'admin/orders/upload_orders.html')







@staff_member_required
def download_orders(request):
    queryset = get_filtered_order_details_from_orders(request)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Filtered OrderDetails"

    headers = [
        '통합주문번호', '송장번호', '상품명', '수량', '사이트명', '수취인', '주문일자',
        '통관번호', '구매자번호', '수취인번호', '인터넷구매', '잔코드',
        '무게합', '우편번호', '배송지', '수량x사입', '의약품여부', '비고', '피킹상태'
    ]
    ws.append(headers)

    for detail in queryset:
        ws.append([
            detail.order_number,
            detail.delivery_number,
            detail.product_name,
            detail.quantity,
            detail.site_name,
            detail.recipient_name,
            detail.order_date.strftime("%Y-%m-%d") if detail.order_date else "",
            detail.customs_number,
            detail.buyer_id,
            detail.recipient_id,
            "1" if detail.internet_purchase else "0",
            detail.barcode,
            detail.total_weight,
            detail.zipcode,
            detail.address,
            detail.qty_x_price,
            "1" if detail.is_pharmaceutical else "0",
            detail.remarks,
            detail.order.get_picking_status_display() if detail.order else ""
        ])

    output = BytesIO()
    wb.save(output)
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    filename = f"orderdetails_{now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write(output.getvalue())
    return response





@staff_member_required
def barcode_inspection_view(request):
    return render(request, "orders/barcode_inspection.html")




from django.views.decorators.http import require_GET
from django.http import JsonResponse
from .models import OrderDetail, InspectionResult, Order

@require_GET
def get_order_items(request):
    delivery_number = request.GET.get('delivery_number', '').strip()
    if not delivery_number:
        return JsonResponse({'error': '송장번호가 없습니다.'}, status=400)

    order_details = OrderDetail.objects.filter(delivery_number=delivery_number)
    if not order_details.exists():
        return JsonResponse({'error': '해당 송장번호의 주문이 없습니다.'}, status=404)

    results = []
    for od in order_details:
        try:
            result = InspectionResult.objects.get(delivery_number=delivery_number, barcode=od.barcode)
            inspected_quantity = result.inspected_quantity
            is_completed = result.is_completed
        except InspectionResult.DoesNotExist:
            inspected_quantity = 0
            is_completed = False

        results.append({
            'id': od.id,
            'product_name': od.product_name,
            'barcode': str(od.barcode).strip(),
            'ordered_quantity': od.quantity,
            'inspected_quantity': inspected_quantity,
            'is_completed': is_completed,
            'picker_name': od.picker_name or "",
        })

    # ✅ 안전한 날짜 포맷 처리
    try:
        order_date = order_details.first().order.order_date.strftime("%Y-%m-%d")
    except Exception:
        order_date = ""

    order = order_details.first().order
    order_info = {
        "order_number": order.order_number,
        "recipient": order.recipient_name,
        "clearance_number": order.customs_number,
        "zipcode": order_details.first().zipcode or "",
        "address": order_details.first().address or "",
        "order_date": order_date,
        "phone_number": getattr(order, "phone_number", "")
    }

    return JsonResponse({'items': results, 'order_info': order_info})





@staff_member_required
def inspection_completed_view(request):
    from .models import CompletedOrderDetail

    delivery_numbers = (
        CompletedOrderDetail.objects
        .values_list("delivery_number", flat=True)
        .distinct()
    )

    return render(request, "orders/inspection_completed.html", {
        "delivery_numbers": delivery_numbers,
    })



from datetime import timedelta
from django.utils import timezone

@require_GET
def update_inspection_result(request):
    delivery_number = request.GET.get("delivery_number", "").strip()
    input_barcode = request.GET.get("barcode", "").strip()

    if not delivery_number or not input_barcode:
        return JsonResponse({"success": False, "error": "송장번호 또는 바코드 누락"})

    # ✅ 바코드 매핑 추적
    resolved = resolve_barcode(input_barcode)
    actual_barcode = resolved["mapped_barcode"]

    # ✅ 검사 기록이 너무 오래된 경우 차단 (선택 사항)
    ninety_days_ago = timezone.now() - timedelta(days=60)
    if InspectionResult.objects.filter(delivery_number=delivery_number, updated_at__lt=ninety_days_ago).exists():
        return JsonResponse({
            "success": False,
            "error": f"⛔ 송장번호 {delivery_number}의 기존 검수 이력이 60일을 초과했습니다. 새 주문인지 확인해주세요."
        })

    try:
        # ✅ 정확한 OrderDetail 찾기
        detail = OrderDetail.objects.get(
            order__delivery_number=delivery_number,
            barcode=actual_barcode
        )

        # ✅ 기존 검수 이력 가져오거나 생성
        inspection, created = InspectionResult.objects.get_or_create(
            order_detail=detail,
            defaults={
                "delivery_number": delivery_number,
                "barcode": actual_barcode,
                "product_name": detail.product_name,
                "ordered_quantity": detail.quantity,
                "inspected_quantity": 1,
                "is_completed": False,
                "updated_at": timezone.now(),
                "row_index": detail.row_index,
            }
        )

        if not created:
            inspection.inspected_quantity += 1
            inspection.updated_at = timezone.now()
            inspection.is_completed = (
                inspection.inspected_quantity >= inspection.ordered_quantity
            )
            inspection.save()

        # ✅ 전체 상품이 다 검수되었는지 확인
        total_items = OrderDetail.objects.filter(delivery_number=delivery_number).count()
        completed_items = InspectionResult.objects.filter(
            delivery_number=delivery_number,
            inspected_quantity__gte=F("ordered_quantity")
        ).count()

        all_done = completed_items == total_items
        moved_count = 0

        if all_done:
            inspector_name = request.user.username if request.user.is_authenticated else "unknown"
            details = OrderDetail.objects.filter(delivery_number=delivery_number)
            for d in details:
                if move_to_completed(d, inspector_name):
                    moved_count += 1
            InspectionResult.objects.filter(delivery_number=delivery_number).update(is_completed=True)

        return JsonResponse({
            "success": True,
            "barcode": actual_barcode,
            "product_name": detail.product_name,
            "ordered_quantity": detail.quantity,
            "inspected_quantity": inspection.inspected_quantity,
            "completed": all_done,
            "moved_count": moved_count,
        })

    except OrderDetail.DoesNotExist:
        # ✅ 디버깅 로그 출력
        print(f"❌ 바코드 매칭 실패: {actual_barcode} / 송장: {delivery_number}")
        print("🔍 현재 송장의 상품 바코드 목록:")
        for od in OrderDetail.objects.filter(order__delivery_number=delivery_number):
            print(f" - {od.product_name}: {od.barcode}")

        return JsonResponse({
            "success": False,
            "error": f"해당 바코드 [{actual_barcode}]에 해당하는 상품이 없습니다."
        })

    except Exception as e:
        return JsonResponse({"success": False, "error": f"서버 오류: {str(e)}"})


@staff_member_required
def mark_as_not_shipped_view(request):
    delivery_number = request.GET.get("delivery_number")
    print("✅ 미출고 처리 시작:", delivery_number)

    if not delivery_number:
        return JsonResponse({"success": False, "error": "송장번호가 없습니다."})

    qs = Order.objects.filter(delivery_number=delivery_number)
    print("📦 해당 송장으로 찾은 주문 수:", qs.count())

    updated = qs.update(picking_status="미출고")
    print("📝 업데이트 성공 여부:", updated > 0)

    return JsonResponse({"success": updated > 0})

@login_required
def picking_home_view(request):
    return render(request, 'orders/picking_home.html')

from django.utils.timezone import now, timedelta

def picking_detail_by_delivery(request):
    delivery_number = request.GET.get("delivery_number")
    if not delivery_number:
        messages.error(request, "송장번호를 입력해주세요.")
        return redirect("picking_home")

    orders = Order.objects.filter(delivery_number=delivery_number)
    if orders.exists():
        if orders.filter(picking_status="미출고").exists():
            messages.error(request, f"🚫 이 송장번호({delivery_number})는 '미출고' 상태입니다. 피킹이 불가능합니다.")
            return redirect("picking_home")
            
    sixty_days_ago = now() - timedelta(days=60)
    items = OrderDetail.objects.filter(
        order__delivery_number=delivery_number,
        created_at__gte=sixty_days_ago
    ).order_by('location_code')

    # ✅ 없는 송장번호일 경우 메시지 후 되돌리기
    if not items.exists():
        messages.error(request, f"송장번호 '{delivery_number}'를 확인하세요.")
        return redirect("picking_home")

    now_time = timezone.now()

    for item in items:
        if not item.picking_started_at:
            item.picking_started_at = now_time
            item.save()

    order = items[0].order
    if not order.picking_started_at:
        order.picking_started_at = now_time

    if request.user.is_authenticated:
        order.picker_name = request.user.get_full_name() or request.user.username
    else:
        order.picker_name = "미확인 사용자"
    order.save()

    is_prepacked = all(item.is_prepacked for item in items)

    return render(request, 'orders/picking_detail.html', {
        'delivery_number': delivery_number,
        'items': items,
        'is_prepacked': is_prepacked,
    })

from django.utils import timezone # 🌟 추가 임포트
# ... (기존 임포트 및 함수들) ...

@staff_member_required
@csrf_protect
def picking_update_view(request):
    if request.method == 'POST':
        order_detail_id = request.POST.get("id")
        picked_qty = int(request.POST.get("picked_quantity", 0))

        try:
            order_detail = OrderDetail.objects.get(id=order_detail_id)
            order_detail.picked_quantity = picked_qty

            # 이전 상태 저장 (나중에 상태 변화 감지용)
            old_picking_status = order_detail.picking_status

            if picked_qty == 0:
                order_detail.picking_status = '대기'
            elif picked_qty < order_detail.quantity:
                order_detail.picking_status = '피킹중'
            else: # picked_qty >= order_detail.quantity (모든 수량 피킹 완료)
                order_detail.picking_status = '피킹완료'
                if request.user.is_authenticated:
                    order_detail.picker_name = request.user.username
                else:
                    order_detail.picker_name = "미확인 사용자"
                
                # 🌟 피킹 완료 시각 기록:
                # 만약 이미 '피킹완료' 상태인데 또 업데이트되는 경우를 대비
                if old_picking_status != '피킹완료': # 상태가 '피킹완료'로 방금 변경된 경우에만 시간 기록
                    order_detail.picking_completed_at = timezone.now()
                
            order_detail.save()
            return JsonResponse({"status": "success"})
        except OrderDetail.DoesNotExist:
            return JsonResponse({"status": "error", "message": "OrderDetail not found"}, status=404)
        except Exception as e:
            return JsonResponse({"status": "error", "message": str(e)}, status=500)

    return JsonResponse({"status": "failed"}, status=400)


@staff_member_required  # ✅ 비로그인자 차단
@csrf_protect
def upload_barcodealias(request):
    if request.method == 'POST' and request.FILES.get('excel_file'):
        excel_file = request.FILES['excel_file']
        wb = openpyxl.load_workbook(excel_file)
        ws = wb.active
        success, fail = 0, 0

        for idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
            try:
                alias = str(row[0].value).strip() if row[0].value else ""
                original = str(row[1].value).strip() if row[1].value else ""
                product_name = str(row[2].value).strip() if len(row) > 2 and row[2].value else ""

                if alias and original:
                    obj, created = BarcodeAlias.objects.get_or_create(
                        alias_barcode=alias,
                        defaults={
                            'original_barcode': original,
                            'product_name': product_name,
                            'created_by': request.user  # ✅ 등록자
                        }
                    )
                    if not created:
                        obj.original_barcode = original
                        obj.product_name = product_name
                        if not obj.created_by:
                            obj.created_by = request.user  # ✅ 등록자 없으면 보완
                        obj.save()
                        fail += 1
                    else:
                        success += 1
            except Exception as e:
                print(f"⚠️ Row {idx} 에러: {e}")
                fail += 1

        messages.success(request, f"✅ {success}건 등록, ⚠️ {fail}건 갱신 또는 실패")
        return redirect('/admin/orders/barcodealias/')

    return render(request, 'orders/upload_barcodealias.html')


    
@staff_member_required
def download_barcodealias_template(request):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["리뉴얼 바코드", "기존 바코드", "상품명"])
    ws.append(["1234567890123", "9876543210987", "예시 상품"])

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="barcodealias_template.xlsx"'
    wb.save(response)
    return response



@staff_member_required
def download_barcodealias_filtered(request):
    query = request.GET.get("q", "").strip()
    created_from = request.GET.get("created_at__gte", "").strip()
    created_to = request.GET.get("created_at__lte", "").strip()

    queryset = BarcodeAlias.objects.all()

    if query:
        queryset = queryset.filter(
            Q(alias_barcode__icontains=query) |
            Q(original_barcode__icontains=query) |
            Q(product_name__icontains=query) |
            Q(created_by__username__icontains=query)
        )

    if created_from:
        queryset = queryset.filter(created_at__gte=created_from)

    if created_to:
        queryset = queryset.filter(created_at__lte=created_to)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["리뉴얼 바코드", "기존 바코드", "상품명", "등록자", "등록일"])

    for obj in queryset:
        ws.append([
            obj.alias_barcode,
            obj.original_barcode,
            obj.product_name or "",
            obj.created_by.username if obj.created_by else "",
            obj.created_at.strftime("%Y-%m-%d %H:%M") if obj.created_at else ""
        ])

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="barcodealias_filtered.xlsx"'
    wb.save(response)
    return response


