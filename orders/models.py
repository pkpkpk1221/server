from django.db import models
from django.db.models import Count, Q, F
from django.contrib.auth.models import User  


class Order(models.Model):
    order_number = models.CharField("통합주문번호", max_length=50, unique=True)
    site_name = models.CharField("사이트명", max_length=100)
    order_date = models.DateField("주문일자", null=True, blank=True)
    buyer_name = models.CharField("구매자", max_length=100, blank=True)
    recipient_name = models.CharField("수취인", max_length=100, blank=True)
    customs_number = models.CharField("통관번호", max_length=100, blank=True)
    delivery_number = models.CharField("송장번호", max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_completed = models.BooleanField("검수완료여부", default=False)
    picking_started_at = models.DateTimeField(null=True, blank=True)
    is_prepacked = models.BooleanField(default=False)
    picker_name = models.CharField(max_length=100, blank=True)
    picking_status = models.CharField(
        "피킹 상태",
        max_length=20,
        choices=[
            ("완료", "완료"),
            ("선포장", "선포장"),
            ("피킹중", "피킹중"),
            ("미출고", "미출고"),
            ("대기", "대기"),
        ],
        default="대기"
    )

    def __str__(self):
        return f"{self.order_number} ({self.site_name})"

    def save(self, *args, **kwargs):
        old_delivery_number = None
        if self.pk:
            old_delivery_number = Order.objects.filter(pk=self.pk).values_list('delivery_number', flat=True).first()

        super().save(*args, **kwargs)

        if self.delivery_number and self.delivery_number != old_delivery_number:
            self.details.update(delivery_number=self.delivery_number)
    
    def update_picking_status(self):
        if getattr(self, '_force_override', False):
            return

        print("🛠️ Order.update_picking_status 호출됨")
        details = self.details.all()

        if not details.exists():
            self.picking_status = "대기"

        elif all(d.picking_status == "완료" for d in details):
            self.picking_status = "완료"
        # ✅ 먼저 선포장 여부를 확인해야 한다

        elif all(d.is_prepacked for d in details):
            self.picking_status = "선포장"

        elif any(d.picking_started_at for d in details):
            self.picking_status = "피킹중"

        else:
            self.picking_status = "대기"

        self.save(update_fields=["picking_status"])

    
        

    @property
    def picker_name_summary(self):
        detail = (
            self.details
            .filter(picking_started_at__isnull=False)
            .exclude(picker_name__isnull=True)
            .exclude(picker_name__exact='')
            .order_by('picking_started_at')
            .first()
        )
        return detail.picker_name if detail else "-"

    @property
    def picking_started_time(self):
        first = (
            self.details
            .filter(picking_started_at__isnull=False)
            .order_by('picking_started_at')
            .values_list('picking_started_at', flat=True)
            .first()
        )
        return localtime(first).strftime("%Y-%m-%d %H:%M") if first else "-"

    @property
    def picking_completed_time(self):
        details = self.details.all()
        if details and all(d.picked_quantity >= d.quantity for d in details):
            latest = (
                details
                .exclude(picking_completed_at__isnull=True)
                .order_by('-picking_completed_at')
                .values_list('picking_completed_at', flat=True)
                .first()
            )
            return localtime(latest).strftime("%Y-%m-%d %H:%M") if latest else "-"
        return "-"

    class Meta:
        verbose_name = "1. 주문 목록"
        verbose_name_plural = "1. 주문 목록"

class OrderDetail(models.Model):
    row_index = models.IntegerField("행 번호", null=True, blank=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="details")
    uploaded_file_name = models.CharField(max_length=255)
    delivery_number = models.CharField("송장번호", max_length=100, null=True, blank=True)
    order_number = models.CharField("통합주문번호", max_length=50)
    site_name = models.CharField("사이트명", max_length=100)
    merged_order_number = models.CharField("통합주문서", max_length=50, blank=True, null=True)
    order_date = models.DateField("주문일자", null=True, blank=True)
    buyer_name = models.CharField("구매자", max_length=100, blank=True, null=True)
    recipient_name = models.CharField("수취인", max_length=100, blank=True, null=True)
    customs_number = models.CharField("통관번호", max_length=100, blank=True, null=True)
    buyer_id = models.CharField("구매자번호", max_length=100, blank=True, null=True)
    recipient_id = models.CharField("수취인번호", max_length=100, blank=True, null=True)
    internet_purchase = models.CharField("인터넷구매", max_length=50, blank=True, null=True)
    location_code = models.CharField("로케이션", max_length=50, blank=True, null=True)
    stock_quantity = models.IntegerField("재고수량", default=0)
    is_cancelled = models.BooleanField("취소여부", default=False)
    barcode = models.CharField("잔코드", max_length=100, blank=True, null=True)
    product_name = models.CharField("상품명", max_length=200)
    quantity = models.IntegerField("수량", default=1)
    picked_quantity = models.IntegerField(default=0)
    total_weight = models.FloatField("무게합", null=True, blank=True)
    zipcode = models.CharField("우편번호", max_length=20, blank=True, null=True)
    address = models.TextField("배송지", blank=True, null=True)
    qty_x_price = models.FloatField("수량x사입", null=True, blank=True)
    is_pharmaceutical = models.CharField("의약품여부", max_length=10, blank=True, null=True)
    remarks = models.CharField("비고", max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    picking_started_at = models.DateTimeField("피킹 시작 시각", null=True, blank=True)
    is_prepacked = models.BooleanField("선포장 여부", default=False)
    picking_status = models.CharField(
        max_length=20,
        choices=[
            ('완료', '완료'),
            ('선포장', '선포장'),
            ('피킹중', '피킹중'),
            ('대기', '대기'),
            ('미출고', '미출고'),  # ✅ 추가된 부분
        ],
        default='대기'
    )

    picker_name = models.CharField("피킹 담당자", max_length=100, blank=True, null=True)
    # 🌟 새로운 필드 추가: 피킹 완료 시간
    picking_completed_at = models.DateTimeField("피킹 완료 시각", null=True, blank=True)

    def save(self, *args, **kwargs):
        print(f"📦 save() 호출: picked={self.picked_quantity}, quantity={self.quantity}")

        if self.picked_quantity == 0:
            self.picking_status = '대기'
        elif self.picked_quantity < self.quantity:
            self.picking_status = '피킹중'
        else:
            self.picking_status = '완료'
            if self.picking_completed_at is None:
                from django.utils.timezone import now
                self.picking_completed_at = now()

        print(f"➡️ 최종 상태: {self.picking_status}")
        super().save(*args, **kwargs)

        # ✅ 상위 주문 상태 자동 업데이트
        if self.order:
            self.order.update_picking_status()

    def __str__(self):
        return f"{self.order_number} - {self.product_name}"

    class Meta:
        verbose_name = "주문 상세"
        verbose_name_plural = "주문 상세 목록"
        ordering = ['-created_at']


class PrepackedOrder(models.Model):
    original_order_number = models.CharField(max_length=50)
    site_name = models.CharField(max_length=100)
    recipient_name = models.CharField(max_length=100)
    picking_status = models.CharField(max_length=20, default="선포장")
    created_at = models.DateTimeField(auto_now_add=True)
    uploaded_file_name = models.CharField(max_length=255, null=True, blank=True)
    row_index = models.IntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "2. 선포장 주문"
        verbose_name_plural = "2. 선포장 목록"

    def __str__(self):
        return f"{self.original_order_number} - {self.recipient_name}"


class PrepackedOrderDetail(models.Model):
    # ✅ 수정: related_name 고유하게 지정
    prepacked_order = models.ForeignKey(
        PrepackedOrder,
        on_delete=models.CASCADE,
        related_name="details",  # ✅ 'prepacked_details'와 충돌 방지
        null=True,
        blank=True
    )

    row_index = models.IntegerField("행 번호", null=True, blank=True)
    order = models.ForeignKey(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="prepacked_orderdetails"
    )

    uploaded_file_name = models.CharField(max_length=255)
    delivery_number = models.CharField("송장번호", max_length=100, null=True, blank=True)
    order_number = models.CharField("통합주문번호", max_length=50)
    site_name = models.CharField("사이트명", max_length=100)
    merged_order_number = models.CharField("통합주문서", max_length=50, blank=True, null=True)
    order_date = models.DateField("주문일자", null=True, blank=True)
    buyer_name = models.CharField("구매자", max_length=100, blank=True, null=True)
    recipient_name = models.CharField("수취인", max_length=100, blank=True, null=True)
    customs_number = models.CharField("통관번호", max_length=100, blank=True, null=True)
    buyer_id = models.CharField("구매자번호", max_length=100, blank=True, null=True)
    recipient_id = models.CharField("수취인번호", max_length=100, blank=True, null=True)
    internet_purchase = models.CharField("인터넷구매", max_length=50, blank=True, null=True)
    location_code = models.CharField("로케이션", max_length=50, blank=True, null=True)
    stock_quantity = models.IntegerField("재고수량", default=0)
    is_cancelled = models.BooleanField("취소여부", default=False)
    barcode = models.CharField("잔코드", max_length=100, blank=True, null=True)
    product_name = models.CharField("상품명", max_length=200)
    quantity = models.IntegerField("수량", default=1)
    picked_quantity = models.IntegerField(default=0)
    total_weight = models.FloatField("무게합", null=True, blank=True)
    zipcode = models.CharField("우편번호", max_length=20, blank=True, null=True)
    address = models.TextField("배송지", blank=True, null=True)
    qty_x_price = models.FloatField("수량x사입", null=True, blank=True)
    is_pharmaceutical = models.CharField("의약품여부", max_length=10, blank=True, null=True)
    remarks = models.CharField("비고", max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    picking_started_at = models.DateTimeField("피킹 시작 시각", null=True, blank=True)
    is_prepacked = models.BooleanField("선포장 여부", default=False)
    picker_name = models.CharField("피킹 담당자", max_length=100, blank=True, null=True)
    picking_completed_at = models.DateTimeField("피킹 완료 시각", null=True, blank=True)

    def __str__(self):
        return self.product_name



class InspectionResult(models.Model):
    # models.py
    order_detail = models.ForeignKey(OrderDetail, on_delete=models.CASCADE, null=True, blank=True)


    delivery_number = models.CharField("송장번호", max_length=100)
    barcode = models.CharField("잔코드", max_length=100)
    product_name = models.CharField("상품명", max_length=255)
    ordered_quantity = models.IntegerField("주문수량")
    inspected_quantity = models.IntegerField("검수수량", default=0)
    is_completed = models.BooleanField("검수완료", default=False)
    updated_at = models.DateTimeField(auto_now=True)
    row_index = models.IntegerField(null=True, blank=True)
    picking_started_at = models.DateTimeField("피킹 시작 시간", null=True, blank=True)
    picking_completed_at = models.DateTimeField("피킹 완료 시간", null=True, blank=True)
    picker_name = models.CharField(max_length=100, blank=True, null=True)

    class Meta:
        unique_together = ("delivery_number", "barcode")
        indexes = [
            models.Index(fields=["delivery_number"]),
            models.Index(fields=["barcode"]),
        ]
    
    def __str__(self):
        return f"{self.delivery_number} - {self.product_name} ({self.inspected_quantity}/{self.ordered_quantity})"

    class Meta:
        verbose_name = "📷 바코드 검수"
        verbose_name_plural = "📷 바코드 검수"

class CompletedOrderDetail(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="completed_order_details")
    row_index = models.IntegerField(null=False, default=0)
    uploaded_file_name = models.CharField(max_length=255)
    delivery_number = models.CharField("송장번호", max_length=100, null=True, blank=True)
    order_number = models.CharField("통합주문번호", max_length=50)
    site_name = models.CharField("사이트명", max_length=100)
    merged_order_number = models.CharField("통합주문서", max_length=50, blank=True, null=True)
    order_date = models.DateField("주문일자", null=True, blank=True)
    buyer_name = models.CharField("구매자", max_length=100, blank=True, null=True)
    recipient_name = models.CharField("수취인", max_length=100, blank=True, null=True)
    customs_number = models.CharField("통관번호", max_length=100, blank=True, null=True)
    buyer_id = models.CharField("구매자번호", max_length=100, blank=True, null=True)
    recipient_id = models.CharField("수취인번호", max_length=100, blank=True, null=True)
    internet_purchase = models.CharField("인터넷구매", max_length=50, blank=True, null=True)
    barcode = models.CharField("잔코드", max_length=100, blank=True, null=True)
    product_name = models.CharField("상품명", max_length=200)
    quantity = models.IntegerField("수량", default=1)
    total_weight = models.FloatField("무게합", null=True, blank=True)
    zipcode = models.CharField("우편번호", max_length=20, blank=True, null=True)
    address = models.TextField("배송지", blank=True, null=True)
    qty_x_price = models.FloatField("수량x사입", null=True, blank=True)
    is_pharmaceutical = models.CharField("의약품여부", max_length=10, blank=True, null=True)
    remarks = models.CharField("비고", max_length=100, blank=True, null=True)
    inspected_quantity = models.IntegerField("검수수량", default=0)
    # 검수 관련 필드
    is_completed = models.BooleanField("검수완료여부", default=True)
    completed_at = models.DateTimeField("검수완료일시", auto_now_add=True)
    inspector_name = models.CharField("검수자명", max_length=50, blank=True, null=True)
    picking_started_at = models.DateTimeField("피킹 시작 시각", null=True, blank=True)
    picker_name = models.CharField(max_length=100, null=True, blank=True)
    picked_quantity = models.IntegerField(default=0)
    picking_completed_at = models.DateTimeField(null=True, blank=True)
    completed_order = models.ForeignKey(
        'orders.Order',  # ✅ 원본 모델 사용
        on_delete=models.CASCADE,
        related_name='completed_details',
        null=True,
        blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "검수완료 주문 상세"
        verbose_name_plural = "검수완료 주문 목록"
        ordering = ['-completed_at']

    def __str__(self):
        return f"[완료] {self.order_number} - {self.product_name} / 검수자: {self.inspector_name or '미기록'}"

class PickingListProxy(OrderDetail):
    class Meta:
        proxy = True
        verbose_name = "📦 피킹 리스트"
        verbose_name_plural = "📦 피킹 리스트"


# models.py
class BarcodeAlias(models.Model):
    original_barcode = models.CharField("기존 바코드", max_length=100, db_index=True)
    alias_barcode = models.CharField("리뉴얼 바코드", max_length=100, unique=True)
    product_name = models.CharField("상품명", max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # ✅ 로그인한 유저 저장용 필드
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="등록자")

    def __str__(self):
        return f"{self.alias_barcode} → {self.original_barcode}"