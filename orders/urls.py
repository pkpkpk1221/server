from django.urls import path
from .views import (
    upload_orders, download_orders, order_detail,
    get_order_items, update_inspection_result,
    complete_inspection_view,
    picking_home_view,           # ✅ 이 줄이 없으면 NameError 발생
    picking_detail_by_delivery, # ✅ 추가
    picking_update_view,
    toggle_prepack_status,
    resolve_barcode_view,
)
from . import views


urlpatterns = [
    path('upload/', upload_orders, name='upload_orders'),
    path('download/', download_orders, name='download_orders'),
    path('<int:pk>/', order_detail, name='order_detail'),
    path("api/get_order_items/", get_order_items, name="get_order_items"),
    path("api/complete_inspection/", complete_inspection_view, name="complete_inspection"),
    path("api/update_inspection/", update_inspection_result, name="update_inspection"),
    path('picking/', picking_home_view, name='picking_home'),
    path('picking/detail/', picking_detail_by_delivery, name='picking_detail_by_delivery'),
    path("picking/update/", picking_update_view, name="picking_update"),
    path("toggle_prepack/", toggle_prepack_status, name="toggle_prepack_status"),
    path("mark-not-shipped/", views.mark_as_not_shipped_view, name="mark_not_shipped"),
    path('barcodealias/upload/', views.upload_barcodealias, name='upload_barcodealias'),
    path("resolve_barcode/", resolve_barcode_view, name="resolve_barcode"), 
    path('admin/orders/barcodealias/template/', views.download_barcodealias_template, name='download_barcodealias_template'),
    path('barcodealias/download_filtered/', views.download_barcodealias_filtered, name='download_barcodealias_filtered'),
    
]