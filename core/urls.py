from django.urls import path  # pyright: ignore[reportMissingModuleSource]
from . import views

app_name = 'core'

urlpatterns = [

    path('', views.dashboard, name='dashboard'),
    
    path('login/', views.login_view, name='login'),

    path('logout/', views.logout_view, name='logout'),

    path('register/', views.register_user, name='register'),

    path('admin-dashboard/', views.admin_dashboard, name='admin_dashboard'),

    path('toggle-user/<int:user_id>/', views.toggle_user_status, name='toggle_user'),

    path('sales/', views.create_sales_bill, name='sales_bill'),

    path('sales-list/', views.sales_list, name='sales_list'),

    path('sales-detail/<int:bill_id>/', views.sales_detail, name='sales_detail'),
    
    path('credit-list/', views.credit_list, name='credit_list'),

    path('credit-pay/<int:bill_id>/', views.mark_credit_paid, name='mark_credit_paid'),

    path('products/', views.product_list, name='product_list'),
    
    path('product/add/', views.product_add, name='product_add'),

    path('product/edit/<int:product_id>/', views.product_edit, name='product_edit'),

    path('product/delete/<int:product_id>/', views.product_delete, name='product_delete'),

    path('product/toggle/<int:product_id>/', views.product_toggle_status, name='product_toggle'),

    path('categories/', views.category_list, name='category_list'),

    path('category/add/', views.category_add, name='category_add'),

    path('category/edit/<int:category_id>/', views.category_edit, name='category_edit'),

    path('category/delete/<int:category_id>/', views.category_delete, name='category_delete'),

    path('stock/', views.stock_view, name='stock_view'),

    path('employees/', views.employee_list, name='employee_list'),

    path('employee/add/', views.employee_add, name='employee_add'),

    path('employee/edit/<int:employee_id>/', views.employee_edit, name='employee_edit'),
    
    path('employee/toggle/<int:employee_id>/', views.employee_toggle_status, name='employee_toggle'),

    path('employee/delete/<int:employee_id>/', views.employee_delete, name='employee_delete'),

    path('reports/', views.reports_dashboard, name='reports'),
    
    path('load/', views.load_vehicle, name='load_vehicle'),

    path('purchases/', views.purchase_list, name='purchase_list'),

    path('purchase/add/', views.purchase_add, name='purchase_add'),

    path('purchase/detail/<int:purchase_id>/', views.purchase_detail, name='purchase_detail'),

    path('purchase/receive/<int:purchase_id>/', views.purchase_receive, name='purchase_receive'),

    path('purchase/edit/<int:purchase_id>/', views.purchase_edit, name='purchase_edit'),

    path('purchase/delete/<int:purchase_id>/', views.delete_purchase, name='delete_purchase'),

    path('suppliers/', views.supplier_list, name='supplier_list'),

    path('supplier/add/', views.supplier_add, name='supplier_add'),

    path('supplier/edit/<int:supplier_id>/', views.supplier_edit, name='supplier_edit'),

    path('supplier/delete/<int:supplier_id>/', views.supplier_delete, name='supplier_delete'),

    path('api/add-bank/', views.add_bank_api, name='add_bank_api'),

    path('cheque/detail/<int:cheque_id>/', views.cheque_detail, name='cheque_detail'),

    path('cheques/', views.cheque_list, name='cheque_list'),

    path('cheque/deposit/<int:cheque_id>/', views.cheque_deposit, name='cheque_deposit'),

    path('cheque/clear/<int:cheque_id>/', views.cheque_clear, name='cheque_clear'),

    path('cheque/bounce/<int:cheque_id>/', views.bounce_cheque, name='bounce_cheque'),

    path('reports/bounced-cheques/', views.bounced_cheque_report, name='bounced_cheque_report'),

    path('customers/', views.customer_list, name='customer_list'),

    path('customer/add/', views.customer_add, name='customer_add'),

    path('customer/edit/<int:customer_id>/', views.customer_edit, name='customer_edit'),

    path('customer/delete/<int:customer_id>/', views.customer_delete, name='customer_delete'),

    path('customer/toggle/<int:customer_id>/', views.customer_toggle_status, name='customer_toggle'),

    path('customer/detail/<int:customer_id>/', views.customer_detail, name='customer_detail'),

    path('api/customers/search/', views.customer_search_api, name='customer_search_api'),

    path('expenses/', views.expense_list, name='expense_list'),

    path('expense/add/', views.expense_add, name='expense_add'),

    path('expense/edit/<int:expense_id>/', views.expense_edit, name='expense_edit'),

    path('expense/detail/<int:expense_id>/', views.expense_detail, name='expense_detail'),

    path('expense/delete/<int:expense_id>/', views.expense_delete, name='expense_delete'),

    path('expense/approve/<int:expense_id>/', views.expense_approve, name='expense_approve'),

    path('expense/pay/<int:expense_id>/', views.expense_pay, name='expense_pay'),
    
    path('expense/reject/<int:expense_id>/', views.expense_reject, name='expense_reject'),

    path('api/expense-summary/', views.expense_summary_api, name='expense_summary_api'),

    path('vehicles/', views.vehicle_list, name='vehicle_list'),

    path('vehicle/add/', views.vehicle_add, name='vehicle_add'),

    path('vehicle/edit/<int:vehicle_id>/', views.vehicle_edit, name='vehicle_edit'),

    path('vehicle/detail/<int:vehicle_id>/', views.vehicle_detail, name='vehicle_detail'),

    path('vehicle/toggle/<int:vehicle_id>/', views.vehicle_toggle_status, name='vehicle_toggle'),

    path('vehicle/delete/<int:vehicle_id>/', views.vehicle_delete, name='vehicle_delete'),

    path('transfers/', views.transfer_list, name='transfer_list'),

    path('transfer/add/', views.transfer_create, name='transfer_add'),

    path('transfer/<int:transfer_id>/', views.transfer_detail, name='transfer_detail'),

    path('transfer/delete/<int:transfer_id>/', views.transfer_delete, name='transfer_delete'),

    path('credit-collection/take/', views.credit_collection_take, name='credit_collection_take'),

    path('credit-collection/return/', views.credit_collection_return, name='credit_collection_return'),

    path('credit-collection/report/', views.credit_collection_report, name='credit_collection_report'),

    path('vehicle-stock/', views.vehicle_stock, name='vehicle_stock'),

    path('sales-print/<int:bill_id>/', views.sales_print, name='sales_print'),

    path('sales-delete/<int:bill_id>/', views.sales_delete, name='sales_delete'),

    path('api/vehicle-stock/', views.api_vehicle_stock, name='api_vehicle_stock'),

    path('session-check/', views.session_check, name='session_check'),

    path('session-start/', views.session_start, name='session_start'),

    path('session-summary/', views.session_summary, name='session_summary'),
    
    path('session-complete/', views.session_complete, name='session_complete'),

    path('reports/discount-history/', views.discount_history_report, name='discount_history_report'),

    path('reports/day-selling/', views.day_selling_report, name='day_selling_report'),

    path('reports/sold-items/', views.sold_items_report, name='sold_items_report'),

    path('reports/free-issue/', views.free_issue_report, name='free_issue_report'),

    path('reports/discount-report/', views.discount_report, name='discount_report'),

    path('reports/expense-by-vehicle/', views.expense_by_vehicle_report, name='expense_by_vehicle_report'),

    path('reports/sales-by-rep/', views.sales_by_rep_report, name='sales_by_rep_report'),

    path('reports/return-report/', views.return_report, name='return_report'),

    path('reports/cheque-report/', views.cheque_report, name='cheque_report'),
    
    path('reports/online-payment-report/', views.online_payment_report, name='online_payment_report'),

    path('reports/inventory-by-location/', views.inventory_by_location_report, name='inventory_by_location_report'),

    path('reports/vehicle-loading-history/', views.vehicle_loading_history_report, name='vehicle_loading_history_report'),

    path('reports/vehicle-transfer-history/', views.vehicle_transfer_history_report, name='vehicle_transfer_history_report'),

    path('reports/purchase-products/', views.purchase_products_report, name='purchase_products_report'),

    path('reports/purchase-foc/', views.purchase_foc_report, name='purchase_foc_report'),

    path('reports/monthly-purchase/', views.monthly_purchase_report, name='monthly_purchase_report'),
    
    path('api/customers/search/', views.customer_search_api, name='customer_search_api'),

    path('api/customers/check-duplicate/', views.customer_check_duplicate, name='customer_check_duplicate'),

    path('reports/sales-credit/', views.sales_credit_report, name='sales_credit_report'),

    path('reports/credit-purchase/', views.credit_purchase_report, name='credit_purchase_report'),

    path('reports/expense-by-vehicle-summary/', views.expense_by_vehicle_summary_report, name='expense_by_vehicle_summary_report'),

    path('reports/expense-by-employee-summary/', views.expense_by_employee_summary_report, name='expense_by_employee_summary_report'),

    path('unload/', views.unload_vehicle, name='unload_vehicle'),

    path('stock-movement-log/', views.stock_movement_log, name='stock_movement_log'),

    path('purchase/detail/<int:purchase_id>/', views.purchase_detail, name='purchase_detail'),

    path('purchase/payment/<int:purchase_id>/', views.make_purchase_payment, name='make_purchase_payment'),

    path('purchase/delete/<int:purchase_id>/', views.delete_purchase, name='delete_purchase'),

    path('pay-credit/', views.pay_credit_bill, name='pay_credit_bill'),

    path('api/add-product-price/', views.add_product_price, name='add_product_price'),

    path('api/set-active-price/', views.set_active_price, name='set_active_price'),
    # ===== SALES RETURN =====
    path('sales-return/', views.create_sales_return, name='create_sales_return'),

    path('sales-return-list/', views.sales_return_list, name='sales_return_list'),

    path('sales-return-detail/<int:return_id>/', views.sales_return_detail, name='sales_return_detail'),
    # ===== SALES RETURN - PHASE 2 =====
    path('reports/sales-return/', views.sales_return_report, name='sales_return_report'),

    path('sales-return-print/<int:return_id>/', views.sales_return_print, name='sales_return_print'),

    path('supplier-return/', views.create_supplier_return, name='create_supplier_return'),

    path('supplier-return-list/', views.supplier_return_list, name='supplier_return_list'),

    path('sales-return/approve/<int:return_id>/', views.approve_return, name='approve_return'),

    path('sales-return/reject/<int:return_id>/', views.reject_return, name='reject_return'),

    path('sales-return/pending/', views.pending_returns_list, name='pending_returns_list'),

    path('reports/return-analytics/', views.return_analytics_report, name='return_analytics_report'),

    path('today-collections/', views.today_collections, name='today_collections'),

    path('reports/vat-bills/', views.vat_bills_report, name='vat_bills_report'),

    path('api/credit-bills/search/', views.api_credit_bills_search, name='api_credit_bills_search'),

    path('api/bills-by-shop/', views.api_bills_by_shop, name='api_bills_by_shop'),
    
    path('pay-multiple-bills/', views.pay_multiple_bills, name='pay_multiple_bills'),

    path('sales/edit/<int:bill_id>/', views.edit_sales_bill, name='edit_sales_bill'),

    path('users/edit_user_permissions/<int:user_id>/', views.edit_user_permissions, name='edit_user_permissions'),

    path('reports/daily-sales-summary/', views.daily_sales_summary, name='daily_sales_summary'),

    path('reports/item-sales/', views.item_sales_report, name='item_sales_report'),

    path('stock-adjustment/', views.stock_adjustment, name='stock_adjustment'),
    
    path('api/get-stock/', views.api_get_stock, name='api_get_stock'),

    path('reports/stock-adjustment/', views.stock_adjustment_report, name='stock_adjustment_report'),

    path('reports/lock-day/', views.lock_day_data, name='lock_day_data'),

    path('services/', views.service_list, name='service_list'),

    path('api/sales/search/', views.api_sales_search, name='api_sales_search'),

    path('reports/profit-loss/', views.profit_loss_report, name='profit_loss_report'),

    path('approve-loading/', views.approve_stock_loading, name='approve_stock_loading'),

    path('api/invoices/search/', views.invoice_search_api, name='invoice_search_api'),

    path('sales-return/delete/<int:return_id>/', views.delete_sales_return, name='delete_sales_return'),

    path('api/edit-product-price/', views.edit_product_price, name='edit_product_price'),

    path('api/delete-product-price/', views.delete_product_price, name='delete_product_price'),


]
