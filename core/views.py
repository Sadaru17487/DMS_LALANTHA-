from asyncio.log import logger
import json
import logging
import random
from decimal import Decimal
from datetime import date, datetime, timedelta
from datetime import datetime, date


from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from functools import wraps
from django.contrib.auth.models import User
from django.db.models import Sum, Count, Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone



from .decorators import permission_required
from .forms import ProductForm, VehicleLoadForm, SalesBillForm, EmployeeForm
from .models import (
    BadStockLog, Category, Employee, PendingVehicleLoad, Product, ProductPrice, SystemSettings, VehicleLoad, WarehouseStock, Vehicle, VehicleStock,
    SalesBill, SalesItem, Payment, Expense, UserProfile, Customer, 
    Cheque, OnlinePayment, MultiPayment, Bank, Supplier, Purchase, PurchasePayment,
    PurchaseItem, StockMovement, StockTransfer, CreditCollection, DailySession,
    SalesReturn, SalesReturnItem, SalesReturnExchangeItem, SupplierReturn, SupplierReturnItem,
    StockAdjustment
)
from openpyxl import Workbook
from openpyxl.styles import Font
from django.http import HttpResponse
from django.http import JsonResponse
from decimal import Decimal
from django.db import transaction
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from .models import Product, WarehouseStock, Vehicle, VehicleStock, VehicleLoad
from .forms import VehicleLoadForm
from .decorators import permission_required
import logging
from .models import StockMovementLog
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from .models import Cheque, Payment, SalesBill, CreditCollection, Expense
from .models import Product, ProductPrice, Service
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import traceback
import logging
logger = logging.getLogger(__name__)
from django.core.exceptions import PermissionDenied
from functools import wraps
from django.db.models import Q, Sum, F
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger




def admin_only(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('/login/')
            
        # Safe check: Handles Superusers, Admins, and missing profiles
        is_admin = False
        if request.user.is_superuser:
            is_admin = True
        elif hasattr(request.user, 'profile') and request.user.profile.role == 'Admin':
            is_admin = True
            
        if not is_admin:
            raise PermissionDenied
            
        return view_func(request, *args, **kwargs)
    return _wrapped_view


@login_required
def dashboard(request):
    """Main Dashboard - Landing page after login"""
    
    today = date.today()
    start_of_month = date(today.year, today.month, 1)
    
    # ---------- TODAY'S DATA ----------
    today_bills = SalesBill.objects.filter(date=today)
    today_sales = today_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
    today_expense = Expense.objects.filter(date=today).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    
    # Today's Purchased (we'll use total sales as purchased since we don't have a purchase model)
    # You can replace this with actual purchase data if you have it
    today_purchased = Decimal('0')
    
    # Today's Profit (Sales - Expenses)
    today_profit = today_sales - today_expense
    
    # ---------- MONTHLY DATA ----------
    month_bills = SalesBill.objects.filter(date__gte=start_of_month, date__lte=today)
    month_sales = month_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
    month_expense = Expense.objects.filter(date__gte=start_of_month, date__lte=today).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    month_purchased = Decimal('0')  # Replace with actual purchase data if available
    
    # Monthly Profit
    month_profit = month_sales - month_expense
    
    # ---------- INVENTORY VALUE ----------
    warehouse_stocks = WarehouseStock.objects.all()
    inventory_value = Decimal('0')
    retail_value = Decimal('0')
    total_items = 0
    
    for stock in warehouse_stocks:
        product = stock.product
        inventory_value += stock.quantity * product.selling_price
        retail_value += stock.quantity * product.selling_price  # Same as inventory value for now
        total_items += 1
    
    # ---------- CREDIT BILLS ----------
    credit_bills = SalesBill.objects.filter(payments__type='Credit', payments__is_reversed=False).distinct()
    
    total_outstanding = Decimal('0')
    for bill in credit_bills:
        # Calculate what was actually paid (excluding the credit placeholder)
        paid_amount = bill.payments.exclude(type='Credit').filter(is_reversed=False).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        
        # Outstanding is Net Total - Paid Amount
        outstanding = bill.net_total - paid_amount
        
        if outstanding > 0:
            total_outstanding += outstanding

    # If you want to include PENDING bills that haven't been settled at all
    pending_bills = SalesBill.objects.filter(status='PENDING')
    for bill in pending_bills:
         # (Ensure you don't double count if it's already in credit_bills)
        if bill not in credit_bills:
             total_outstanding += bill.net_total
    
    # ---------- PURCHASE RETURNS (Monthly) ----------
    # Using Sales Returns as a proxy for purchase returns
    month_return_items = SalesItem.objects.filter(
        bill__in=month_bills,
        quantity__lt=0
    )
    month_purch_returns = month_return_items.aggregate(total=Sum('total'))['total'] or Decimal('0')
    month_purch_returns = abs(month_purch_returns)
    
    # ---------- TOTAL ITEMS ----------
    total_items = Product.objects.count()
    
    # ---------- RECENT PRODUCTS (for the table) ----------
    recent_products = Product.objects.all().order_by('-created_at')[:10]
    
    # ---------- CONTEXT ----------
    context = {
        'today': today,
        'today_sales': today_sales,
        'today_purchased': today_purchased,
        'today_expense': today_expense,
        'today_profit': today_profit,
        'month_sales': month_sales,
        'month_purchased': month_purchased,
        'month_expense': month_expense,
        'month_profit': month_profit,
        'inventory_value': inventory_value,
        'retail_value': retail_value,
        'total_credit_bills': total_outstanding,
        'month_purch_returns': month_purch_returns,
        'total_items': total_items,
        'recent_products': recent_products,
        'start_of_month': start_of_month,
    }
    
    return render(request, 'core/dashboard.html', context)

    # ==================== SALES LIST ====================


@login_required
@permission_required('view_sales_list')
def sales_list(request):
    """List all sales with filters and actions"""
    
    bills = SalesBill.objects.all().select_related('vehicle', 'rep').order_by('-date', '-created_at')
    
    # ---------- FILTERS ----------
    search = request.GET.get('search', '')
    if search:
        bills = bills.filter(
            Q(invoice_no__icontains=search) | 
            Q(shop_name__icontains=search) |
            Q(shop_code__icontains=search)
        )
    
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        bills = bills.filter(date__gte=start_date)
    if end_date:
        bills = bills.filter(date__lte=end_date)
    
    vehicle_id = request.GET.get('vehicle', '')
    if vehicle_id and vehicle_id.isdigit():
        bills = bills.filter(vehicle_id=int(vehicle_id))
    
    vehicles = Vehicle.objects.filter(is_active=True)
    
    # Process each bill to get payment status and display info
    bill_list = []
    for bill in bills:
        # ✅ Calculate total paid (excluding Credit AND reversed payments)
        paid_amount = bill.payments.filter(
            is_reversed=False
        ).exclude(type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')

        # Determine display status
        if paid_amount >= bill.net_total:
            display_status = 'COMPLETE'
        else:
            display_status = 'CREDIT'

        bill.display_status = display_status
        bill.display_customer = bill.shop_name or bill.shop_code or 'N/A'
        bill.total_items = bill.items.count()

        bill_list.append(bill)

    page_number = request.GET.get('page', 1)
    paginator = Paginator(bill_list, 45) # Show 45 items per page
    
    try:
        paginated_bills = paginator.page(page_number)
    except PageNotAnInteger:
        paginated_bills = paginator.page(1)
    except EmptyPage:
        paginated_bills = paginator.page(paginator.num_pages)
        
    context = {
        'bills': paginated_bills,
        'vehicles': vehicles,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_vehicle': vehicle_id,
        'total_count': len(bill_list),
        
    }
    
    return render(request, 'core/sales_list.html', context)

@login_required
@permission_required('view_credit_list')
def credit_list(request):
    
    # ============================================================
    # BUILD THE BASE QUERYSET
    # ============================================================
    credit_bill_ids = Payment.objects.filter(
        type='Credit',
        is_reversed=False
    ).values_list('bill_id', flat=True).distinct()
    
    pending_bill_ids = SalesBill.objects.filter(
        status='PENDING'
    ).values_list('id', flat=True)
    
    bills = SalesBill.objects.filter(
        Q(id__in=credit_bill_ids) | Q(id__in=pending_bill_ids)
    ).select_related('vehicle', 'rep').order_by('date', 'created_at') 
    
    # ============================================================
    # FILTERS (applied AFTER the base queryset is built)
    # ============================================================
    
    # ---------- Bill ID (single bill lookup) ----------
    bill_id = request.GET.get('bill_id', '').strip()
    if bill_id and bill_id.isdigit():
        bills = bills.filter(id=int(bill_id))
    
    # ---------- Shop code / name (from search suggestion click) ----------
    shop_filter = request.GET.get('shop', '').strip()
    shop_code_filter = request.GET.get('shop_code', '').strip()
    
    if shop_code_filter:
        bills = bills.filter(shop_code=shop_code_filter)
    elif shop_filter:
        bills = bills.filter(shop_name=shop_filter)
    
    # ---------- Search (text input) ----------
    search = request.GET.get('search', '')
    if search:
        bills = bills.filter(
            Q(invoice_no__icontains=search) |
            Q(shop_name__icontains=search) |
            Q(shop_code__icontains=search)
        )
    
    # ---------- Date range ----------
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        bills = bills.filter(date__gte=start_date)
    if end_date:
        bills = bills.filter(date__lte=end_date)
    
    # ---------- Vehicle ----------
    vehicle_id = request.GET.get('vehicle', '')
    if vehicle_id and vehicle_id.isdigit():
        bills = bills.filter(vehicle_id=int(vehicle_id))
    
    # ---------- Collection status + rep ----------
    collection_status = request.GET.get('collection_status', '')
    rep_id = request.GET.get('rep', '')
    
    # ============================================================
    # CONTEXT OBJECTS
    # ============================================================
    vehicles = Vehicle.objects.filter(is_active=True)
    reps = Employee.objects.filter(position='Rep', is_active=True)
    banks = Bank.objects.filter(is_active=True)
    
    # ============================================================
    # PROCESS EACH BILL
    # ============================================================
    bill_list = []
    total_credit_outstanding = Decimal('0')
    pending_count = 0
    taken_count = 0
    collected_count = 0
    not_collected_count = 0
    
    for bill in bills:
        credit_amount = bill.payments.filter(
            type='Credit',
            is_reversed=False
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        
        paid_amount = bill.payments.filter(
            is_reversed=False
        ).exclude(type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
        
        if paid_amount >= bill.net_total:
            credit_status = 'PAID'
        elif paid_amount > 0:
            credit_status = 'PARTIAL'
        else:
            credit_status = 'OUTSTANDING'
        
        outstanding = bill.net_total - paid_amount
        
        # Skip fully paid bills
        if outstanding <= 0:
            continue
        
        total_credit_outstanding += outstanding
        
        # Get or create collection record
        try:
            collection, created = CreditCollection.objects.get_or_create(
                sales_bill=bill,
                defaults={'status': 'PENDING'}
            )
        except Exception:
            collection = None
        
        # Apply collection status filter
        if collection_status and collection and collection_status != collection.status:
            continue
        
        # Apply rep filter
        if rep_id and rep_id.isdigit() and collection and collection.rep_id != int(rep_id):
            continue
        
        if collection:
            if collection.status == 'PENDING':
                pending_count += 1
            elif collection.status == 'TAKEN':
                taken_count += 1
            elif collection.status == 'COLLECTED':
                collected_count += 1
            elif collection.status == 'NOT_COLLECTED':
                not_collected_count += 1
        
        display_customer = bill.shop_name or bill.shop_code or 'N/A'
        
        bill_list.append({
            'bill': bill,
            'credit_amount': credit_amount,
            'paid_amount': paid_amount,
            'outstanding': outstanding,
            'credit_status': credit_status,
            'customer': display_customer,
            'total_items': bill.items.count(),
            'collection': collection,
        })

    page_number = request.GET.get('page', 1)
    paginator = Paginator(bill_list, 45) # Show 45 bills per page
    
    try:
        paginated_bills = paginator.page(page_number)
    except PageNotAnInteger:
        paginated_bills = paginator.page(1)
    except EmptyPage:
        paginated_bills = paginator.page(paginator.num_pages)
    
    status_choices = CreditCollection.STATUS_CHOICES if hasattr(CreditCollection, 'STATUS_CHOICES') else [
        ('PENDING', 'Pending'),
        ('TAKEN', 'Taken'),
        ('COLLECTED', 'Collected'),
        ('NOT_COLLECTED', 'Not Collected'),
    ]
    
    # Preserve shop filter in context so checkboxes show conditionally
    active_shop_filter = bool(shop_filter or shop_code_filter)
    
    context = {
        'bills': paginated_bills,
        'vehicles': vehicles,
        'reps': reps,
        'banks': banks,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_vehicle': vehicle_id,
        'selected_collection_status': collection_status,
        'selected_rep': rep_id,
        'total_credit_outstanding': total_credit_outstanding,
        'total_count': len(bill_list),
        'pending_count': pending_count,
        'taken_count': taken_count,
        'collected_count': collected_count,
        'not_collected_count': not_collected_count,
        'status_choices': status_choices,
        'shop_filter': shop_filter,
        'shop_code_filter': shop_code_filter,
        'active_shop_filter': active_shop_filter,
    }
    
    return render(request, 'core/credit_list.html', context)


@login_required
@permission_required('create_sales')
def credit_collection_take(request):
    """Take credit bills for collection (morning) — supports multiple bills."""
    if request.method == 'POST':
        rep_id = request.POST.get('rep')
        bill_ids = request.POST.getlist('bill_ids')          # ✅ gets ALL checked bills
        collection_date = request.POST.get('collection_date', date.today())

        if not rep_id:
            messages.error(request, 'Please select a rep.')
            return redirect('core:credit_list')

        if not bill_ids:
            messages.error(request, 'Please select at least one bill.')
            return redirect('core:credit_list')

        try:
            rep = get_object_or_404(Employee, id=rep_id)
        except (ValueError, Employee.DoesNotExist):
            messages.error(request, 'Invalid rep selected.')
            return redirect('core:credit_list')

        taken_count = 0
        with transaction.atomic():
            for bill_id in bill_ids:
                try:
                    bill = SalesBill.objects.get(id=int(bill_id))
                except (ValueError, SalesBill.DoesNotExist):
                    continue

                # ✅ Calculate remaining outstanding (exclude Credit placeholder + reversed payments)
                paid_total = bill.payments.filter(
                    is_reversed=False
                ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')

                outstanding = (bill.net_total or Decimal('0')) - paid_total
                if outstanding <= Decimal('0.01'):
                    continue   # fully paid, skip

                collection, created = CreditCollection.objects.get_or_create(
                    sales_bill=bill,
                    defaults={
                        'rep': rep,
                        'date_taken': collection_date,
                        'status': 'TAKEN',
                        'collection_amount': outstanding,   # ✅ store outstanding, not net_total
                    }
                )

                if not created:
                    collection.rep = rep
                    collection.date_taken = collection_date
                    collection.status = 'TAKEN'
                    collection.collection_amount = outstanding   # ✅ refresh outstanding each time
                    collection.not_collected_reason = None
                    collection.save()

                taken_count += 1

        messages.success(request, f'✅ Successfully taken {taken_count} credit bill(s) for collection.')
        return redirect('core:credit_list')

    return redirect('core:credit_list')


@login_required
def credit_collection_return(request):
    """
    Handles:
      - action='collected'      → records payment, updates CreditCollection
      - action='not_collected'  → marks reason
    Always redirects back to Today's Collections (or Credit List).
    """
    if request.method != 'POST':
        return redirect('/credit-list/')

    next_url = request.POST.get('next', '') or request.META.get('HTTP_REFERER', '')
    if not next_url or ('today-collections' not in next_url and 'credit-list' not in next_url):
        next_url = '/today-collections/'

    collection_id = (request.POST.get('collection_id') or '').strip()
    action = (request.POST.get('action') or '').strip()

    if not collection_id or not collection_id.isdigit():
        messages.error(request, f'❌ Invalid collection ID received: "{collection_id}"')
        return redirect(next_url)

    try:
        collection = CreditCollection.objects.select_related('sales_bill').get(id=int(collection_id))
    except CreditCollection.DoesNotExist:
        messages.error(request, '❌ Collection record not found.')
        return redirect(next_url)

    bill = collection.sales_bill

    # ================================================================
    # NOT COLLECTED
    # ================================================================
    if action == 'not_collected':
        reason = (
            request.POST.get('not_collected_reason', '').strip()
            or request.POST.get('reason', '').strip()
        )
        if not reason:
            messages.error(request, '❌ Please select a reason.')
            return redirect(next_url)

        collection.status = 'NOT_COLLECTED'
        collection.not_collected_reason = reason
        collection.save()

        messages.warning(request, f'⚠️ Bill {bill.invoice_no} marked as NOT COLLECTED (Reason: {reason}).')
        return redirect(next_url)

    # ================================================================
    # COLLECTED (with payment)
    # ================================================================
    elif action == 'collected':
        try:
            amount = Decimal((request.POST.get('amount') or '0').strip() or '0')
        except Exception:
            messages.error(request, '❌ Invalid amount.')
            return redirect(next_url)

        payment_method = (request.POST.get('payment_method') or 'Cash').strip()

        # Multi Payment can have amount=0 if user only fills sub-amounts,
        # so only validate amount > 0 for non-Multi.
        if payment_method != 'Multi' and amount <= 0:
            messages.error(request, '❌ Amount must be greater than zero.')
            return redirect(next_url)

        # ---- Vehicle ----
        collected_vehicle = None
        v_id = (request.POST.get('collected_by_vehicle') or '').strip()
        if v_id.isdigit():
            try:
                collected_vehicle = Vehicle.objects.get(id=int(v_id))
            except Vehicle.DoesNotExist:
                pass

        # ---- Effective date ----
        session_date_str = (request.POST.get('session_date') or '').strip()
        session_date = None
        if session_date_str:
            try:
                session_date = datetime.strptime(session_date_str, '%Y-%m-%d').date()
            except ValueError:
                session_date = None

        effective_date = session_date or collection.date_taken or date.today()

        # ---- Build payment parts ----
        is_multi = (payment_method == 'Multi')
        parts = []

        if is_multi:
            mt1 = (request.POST.get('multi_type1') or 'Cash').strip()
            ma1 = Decimal((request.POST.get('multi_amount1') or '0').strip() or '0')
            mt2 = (request.POST.get('multi_type2') or 'Cash').strip()
            ma2 = Decimal((request.POST.get('multi_amount2') or '0').strip() or '0')

            if ma1 + ma2 <= 0:
                messages.error(request, '❌ Multi payment amounts must total > 0.')
                return redirect(next_url)

            if ma1 > 0:
                parts.append({'type': mt1, 'amount': ma1, 'idx': 1})
            if ma2 > 0:
                parts.append({'type': mt2, 'amount': ma2, 'idx': 2})

            amount = ma1 + ma2
        else:
            parts.append({'type': payment_method, 'amount': amount, 'idx': None})

        # ============================================================
        # ATOMIC: create payments, cheque records, update collection/bill
        # ============================================================
        with transaction.atomic():
            for part in parts:
                Payment.objects.create(
                    bill=bill,
                    type=part['type'],
                    amount=part['amount'],
                    payment_date=effective_date,
                    collected_by_vehicle=collected_vehicle,
                )

                if part['type'] == 'Cheque':
                    idx = part['idx']
                    if idx is not None:
                        cn = (request.POST.get(f'multi_cheque_no_{idx}') or '').strip()
                        cd = (request.POST.get(f'multi_cheque_date_{idx}') or '').strip()
                        bk = (request.POST.get(f'multi_cheque_bank_{idx}') or '').strip()
                    else:
                        cn = (request.POST.get('cheque_no') or '').strip()
                        cd = (request.POST.get('cheque_date') or '').strip()
                        bk = (request.POST.get('cheque_bank') or '').strip()

                    if cn and cd and bk.isdigit():
                        try:
                            Cheque.objects.create(
                                cheque_no=cn,
                                bank=Bank.objects.get(id=int(bk)),
                                cheque_date=datetime.strptime(cd, '%Y-%m-%d').date(),
                                date=effective_date,
                                amount=part['amount'],
                                sales_bill=bill,
                                customer_name=(bill.shop_name or bill.shop_code or 'N/A')[:200],
                                status='PENDING',
                            )
                        except Exception as e:
                            logger.warning(f"Cheque create failed: {e}")

            # ---- Update collection fields ----
            collection.date_collected = date.today()
            collection.collected_by = request.user
            collection.collection_amount = amount
            collection.payment_method = payment_method

            # ---- Compute outstanding (exclude reversed + Credit) ----
            paid_total = bill.payments.filter(
                is_reversed=False
            ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')

            outstanding = (bill.net_total or Decimal('0')) - paid_total

            if outstanding <= Decimal('0.01'):
                # Fully paid → clear from credit list
                collection.status = 'COLLECTED'
                collection.not_collected_reason = None
                collection.save()

                bill.status = 'COMPLETED'
                bill.save()

                messages.success(
                    request,
                    f'✅ Bill {bill.invoice_no} FULLY PAID — cleared from Credit List.'
                )
            else:
                # Partial → stays in Credit List, can be re-taken later
                collection.status = 'PENDING'
                collection.not_collected_reason = None
                collection.save()

                messages.success(
                    request,
                    f'✅ Payment Rs {amount:.2f} recorded for {bill.invoice_no}. '
                    f'Remaining: Rs {outstanding:.2f} — bill stays in Credit List.'
                )

        return redirect(next_url)

    else:
        messages.error(request, f'❌ Unknown action: "{action}"')
        return redirect(next_url)    


@login_required
@permission_required('view_sales')
def credit_collection_report(request):
    """Collection report by date and rep"""
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    rep_id = request.GET.get('rep', '')
    
    collections = CreditCollection.objects.filter(
        date_taken__gte=start_date,
        date_taken__lte=end_date
    ).select_related('sales_bill', 'rep', 'collected_by')
    
    if rep_id and rep_id.isdigit():
        collections = collections.filter(rep_id=int(rep_id))
    
    # Statistics
    total_taken = collections.count()
    total_collected = collections.filter(status='COLLECTED').count()
    total_not_collected = collections.filter(status='NOT_COLLECTED').count()
    total_pending = collections.filter(status='PENDING').count()
    
    collected_amount = collections.filter(status='COLLECTED').aggregate(total=Sum('collection_amount'))['total'] or 0
    
    # Rep breakdown
    rep_breakdown = collections.values('rep__name').annotate(
        taken=Count('id'),
        collected=Count('id', filter=Q(status='COLLECTED')),
        not_collected=Count('id', filter=Q(status='NOT_COLLECTED')),
        amount=Sum('collection_amount')
    )
    
    reps = Employee.objects.filter(position='Rep', is_active=True)
    
    context = {
        'collections': collections,
        'start_date': start_date,
        'end_date': end_date,
        'selected_rep': rep_id,
        'reps': reps,
        'total_taken': total_taken,
        'total_collected': total_collected,
        'total_not_collected': total_not_collected,
        'total_pending': total_pending,
        'collected_amount': collected_amount,
        'rep_breakdown': rep_breakdown,
        'today': today,
    }
    return render(request, 'core/credit_collection_report.html', context)


@login_required
@permission_required('create_sales')
def mark_credit_paid(request, bill_id):
    """Mark a credit bill as fully paid by adding a Cash payment"""
    bill = get_object_or_404(SalesBill, id=bill_id)
    
    # Check if there's any outstanding amount
    paid_total = bill.payments.exclude(type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
    outstanding = bill.net_total - paid_total
    
    if outstanding <= 0:
        messages.warning(request, 'This bill is already fully paid.')
        return redirect('core:credit_list')
    
    if request.method == 'POST':
        # Add a Cash payment for the outstanding amount
        Payment.objects.create(
            bill=bill,
            type='Cash',
            amount=outstanding
        )
        messages.success(request, f'Credit bill {bill.invoice_no} marked as PAID.')
        return redirect('core:credit_list')
    
    # GET - show confirmation page
    context = {
    'bill': bill,
    'outstanding': outstanding,
    'customer': bill.shop_name or bill.shop_code or 'N/A',
    'paid_amount': bill.net_total - outstanding,  # Add this line
}
    
    return render(request, 'core/credit_pay.html', context)


@login_required
@permission_required('view_sales_detail')
def sales_detail(request, bill_id):
    """View individual sale details"""
    
    bill = get_object_or_404(SalesBill, id=bill_id)
    items = bill.items.all().select_related('product')

    # --- Payments ---
    all_payments = list(bill.payments.all())

    # Separate return deductions from normal payments
    return_adjustments = [p for p in all_payments if p.type == 'Return Adjustment']
    normal_payments = [p for p in all_payments if p.type != 'Return Adjustment']

    # Normal payments (excluding Credit placeholder and Return Adjustment)
    total_paid = bill.payments.filter(is_reversed=False).exclude(
        type__in=['Credit', 'Return Adjustment', 'ReturnAdj']
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

    # Return adjustments applied to this bill
    return_deduction = bill.payments.filter(
        is_reversed=False,
        type__in=['Return Adjustment', 'ReturnAdj']
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

    # Effective paid = normal payments + return deductions
    effective_paid = total_paid + return_deduction

    outstanding = (bill.net_total or Decimal('0')) - effective_paid

    # --- Status (based on effective paid) ---
    if effective_paid >= (bill.net_total or Decimal('0')):
        status = 'COMPLETE'
    elif effective_paid > 0:
        status = 'CREDIT'
    else:
        status = 'CREDIT' if any(p.type == 'Credit' for p in all_payments) else 'PENDING'

    # --- Discounts ---
    bill_discount = bill.bill_discount_amount or Decimal('0')
    gross_items_total = Decimal('0')
    item_discount_total = Decimal('0')

    for item in items:
        line_gross = item.quantity * item.rate
        gross_items_total += line_gross
        line_net = item.total
        if line_gross > line_net:
            item_discount_total += (line_gross - line_net)

    total_discount = item_discount_total + bill_discount

    context = {
        'bill': bill,
        'items': items,
        'payments': normal_payments,          # Only real payments in the Payments table
        'return_adjustments': return_adjustments,
        'status': status,
        'total_paid': total_paid,
        'return_deduction': return_deduction,
        'effective_paid': effective_paid,
        'outstanding': outstanding,
        'total_discount': total_discount,
    }

    return render(request, 'core/sales_detail.html', context)


@login_required
@admin_only
def edit_user_permissions(request, user_id):
    from django.contrib.auth.models import User
    target_user = get_object_or_404(User, id=user_id)
    profile, created = UserProfile.objects.get_or_create(user=target_user)
    
    if request.method == 'POST':
        new_permissions = request.POST.getlist('permissions')
        perm_dict = {perm: True for perm in new_permissions}
        profile.custom_permissions = perm_dict
        profile.save()
        messages.success(request, f'✅ Permissions updated for {target_user.username}')
        return redirect('/admin-dashboard/')# Adjust if your user list URL is different
        
    # Get a simple list of checked permission keys
    active_permissions = [k for k, v in profile.custom_permissions.items() if v]
    
    context = {
        'target_user': target_user,
        'profile': profile,
        'available_permissions': UserProfile.AVAILABLE_PERMISSIONS,
        'active_permissions': active_permissions,
    }
    return render(request, 'core/edit_user_permissions.html', context)


@login_required
@admin_only
def register_user(request):
    if request.method == 'POST':
        try:
            username = request.POST.get('username', '').strip()
            password = request.POST.get('password', '').strip()
            password2 = request.POST.get('password2', '').strip() # If your form has this
            role = request.POST.get('role', 'Users').strip()
            
            # 🛡️ Safety: Force valid roles
            if role not in ['Admin', 'Users']:
                role = 'Users'
                
            if not username or not password:
                messages.error(request, 'Username and password are required.')
                return render(request, 'core/register.html')
                
            if password2 and password != password2:
                messages.error(request, 'Passwords do not match.')
                return render(request, 'core/register.html')
                
            if User.objects.filter(username=username).exists():
                messages.error(request, 'Username already exists.')
                return render(request, 'core/register.html')

            # 1. Create User
            user = User.objects.create_user(username=username, password=password)
            
            # 2. Create Profile (NO PHONE FIELD!)
            profile, created = UserProfile.objects.get_or_create(user=user)
            profile.role = role
            profile.save()
            
            messages.success(request, f'✅ User "{username}" created successfully with role {role}.')
            return redirect('/admin-dashboard/')
            
        except Exception as e:
            messages.error(request, f'❌ Error creating user: {str(e)}')
            return render(request, 'core/register.html')

    return render(request, 'core/register.html')


def login_view(request):
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect('/') # <-- Just redirect to dashboard!
        else:
            messages.error(request, 'Invalid credentials')
    return render(request, 'core/login.html')


def logout_view(request):
    """User Logout"""
    logout(request)
    messages.success(request, 'You have been logged out.')
    return redirect('/login/')  # ✅ FIXED


@login_required
def admin_dashboard(request):
    """Admin panel to manage users"""
    try:
        profile = request.user.profile
        if profile.role != 'Admin':
            messages.error(request, 'Only Admins can access user management.')
            return redirect('/reports/')  # ✅ FIXED
    except UserProfile.DoesNotExist:
        messages.error(request, 'Profile not found.')
        return redirect('/logout/')  # ✅ FIXED
    
    users = User.objects.all().select_related('profile')
    return render(request, 'core/admin_dashboard.html', {'users': users})


@login_required
def toggle_user_status(request, user_id):
    """Enable/Disable a user account (Admin only)"""
    try:
        profile = request.user.profile
        if profile.role != 'Admin':
            messages.error(request, 'Only Admins can manage users.')
            return redirect('/reports/')  # ✅ FIXED
    except UserProfile.DoesNotExist:
        messages.error(request, 'Profile not found.')
        return redirect('/logout/')  # ✅ FIXED
    
    target_user = get_object_or_404(User, id=user_id)
    if target_user == request.user:
        messages.error(request, 'You cannot disable your own account.')
        return redirect('/admin-dashboard/')  # ✅ FIXED
    
    target_user.is_active = not target_user.is_active
    target_user.save()
    status = 'enabled' if target_user.is_active else 'disabled'
    messages.success(request, f'User {target_user.username} has been {status}.')
    return redirect('/admin-dashboard/')  # ✅ FIXED


@login_required
@permission_required('load_vehicle')
def load_vehicle(request):
    products = Product.objects.filter(is_active=True)
    stock_dict = {stock.product_id: stock for stock in WarehouseStock.objects.all()}
    
    product_list = []
    for p in products:
        stock_obj = stock_dict.get(p.id)
        if not stock_obj:
            stock_obj = WarehouseStock.objects.create(product=p, quantity=0)
        product_list.append({
            'product': p,
            'current_stock': stock_obj.quantity if stock_obj else 0
        })

    if request.method == 'POST':
        form = VehicleLoadForm(request.POST)
        if form.is_valid():
            vehicle = form.cleaned_data['vehicle']
            date_str = request.POST.get('date', '')
            
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
            except (ValueError, TypeError):
                date_obj = date.today()
            
            with transaction.atomic():
                requested_count = 0
                for item in product_list:
                    product = item['product']
                    quantity_str = request.POST.get(f'qty_{product.id}', '0')
                    
                    try:
                        quantity = Decimal(quantity_str)
                    except:
                        quantity = Decimal('0')
                    
                    if quantity > 0:
                        # Deduct from warehouse immediately
                        warehouse_stock = WarehouseStock.objects.get(product=product)
                        if warehouse_stock.quantity < quantity:
                            messages.error(request, f'❌ Not enough stock for {product.name}. Available: {warehouse_stock.quantity}')
                            return redirect('/load/')
                        
                        warehouse_stock.quantity -= quantity
                        warehouse_stock.save()
                        
                        # Create PENDING Request
                        PendingVehicleLoad.objects.create(
                            vehicle=vehicle,
                            product=product,
                            quantity=quantity,
                            date=date_obj,
                            requested_by=request.user,
                            status='PENDING'
                        )
                        requested_count += 1
                
                if requested_count > 0:
                    messages.success(request, f'✅ {requested_count} item(s) requested for loading. Waiting for approval.')
                else:
                    messages.warning(request, 'No products were requested.')
                return redirect('/load/')
        else:
            messages.error(request, 'Please select a valid vehicle.')
    else:
        form = VehicleLoadForm()

    return render(request, 'core/load_vehicle.html', {
        'form': form,
        'product_list': product_list,
        'today': date.today(),
    })

@login_required
@permission_required('load_vehicle') # ✅ Users can access this if they have load permission
def approve_stock_loading(request):
    pending_loads = PendingVehicleLoad.objects.filter(status='PENDING').select_related('vehicle', 'product', 'requested_by').order_by('-created_at')
    
    if request.method == 'POST':
        load_id = request.POST.get('load_id')
        action = request.POST.get('action')
        
        try:
            pending = PendingVehicleLoad.objects.get(id=load_id, status='PENDING')
        except PendingVehicleLoad.DoesNotExist:
            messages.error(request, 'Request not found.')
            return redirect('/approve-loading/')
            
        with transaction.atomic():
            if action == 'approve':
                # Update the actual vehicle stock
                vehicle_stock, _ = VehicleStock.objects.get_or_create(vehicle=pending.vehicle, product=pending.product)
                vehicle_stock.quantity += pending.quantity
                vehicle_stock.save()
                
                # Save Log
                StockMovementLog.objects.create(
                    vehicle=pending.vehicle,
                    product=pending.product,
                    quantity=pending.quantity,
                    movement_type='LOAD',
                    date=pending.date,
                    performed_by=request.user,
                    notes=f"Approved load from {pending.requested_by.username}"
                )
                
                pending.status = 'APPROVED'
                pending.save()
                messages.success(request, f'✅ Approved loading of {pending.quantity} {pending.product.name} to {pending.vehicle.vehicle_number}.')
                
            elif action == 'reject':
                # Revert the warehouse stock
                warehouse_stock = WarehouseStock.objects.get(product=pending.product)
                warehouse_stock.quantity += pending.quantity
                warehouse_stock.save()
                
                pending.status = 'REJECTED'
                pending.save()
                messages.warning(request, f'❌ Rejected loading of {pending.quantity} {pending.product.name}. Stock returned to warehouse.')
                
        return redirect('/approve-loading/')

    context = {
        'pending_loads': pending_loads,
        'total_pending': pending_loads.count(),
    }
    return render(request, 'core/approve_loading.html', context)


@login_required
@permission_required('view_reports')
def reports_dashboard(request):
    today = datetime.today().date()
    start_date_str = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date_str = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    
    try:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
    except ValueError:
        start_date = today
        end_date = today
    
    bills = SalesBill.objects.filter(date__range=[start_date, end_date])
    bill_ids = bills.values_list('id', flat=True)
    
    total_sales = bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
    cash_total = Payment.objects.filter(bill__in=bills, type='Cash').aggregate(total=Sum('amount'))['total'] or Decimal('0')
    credit_total = Payment.objects.filter(bill__in=bills, type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
    cheque_total = Payment.objects.filter(bill__in=bills, type='Cheque').aggregate(total=Sum('amount'))['total'] or Decimal('0')
    discount_total = bills.aggregate(total=Sum('discount_total'))['total'] or Decimal('0')
    
    return_items = SalesItem.objects.filter(bill__in=bills, quantity__lt=0)
    return_total = return_items.aggregate(total=Sum('total'))['total'] or Decimal('0')
    return_total_abs = abs(return_total)
    
    expenses = Expense.objects.filter(date__range=[start_date, end_date])
    expense_total = expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    net_profit = total_sales - return_total_abs - expense_total
    
    vehicles = Vehicle.objects.filter(is_active=True)
    vehicle_data = []
    for vehicle in vehicles:
        vehicle_bills = bills.filter(vehicle=vehicle)
        if vehicle_bills.exists():
            veh_sales = vehicle_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
            veh_cash = Payment.objects.filter(bill__in=vehicle_bills, type='Cash').aggregate(total=Sum('amount'))['total'] or Decimal('0')
            veh_credit = Payment.objects.filter(bill__in=vehicle_bills, type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
            veh_cheque = Payment.objects.filter(bill__in=vehicle_bills, type='Cheque').aggregate(total=Sum('amount'))['total'] or Decimal('0')
            veh_discount = vehicle_bills.aggregate(total=Sum('discount_total'))['total'] or Decimal('0')
            veh_returns = SalesItem.objects.filter(bill__in=vehicle_bills, quantity__lt=0).aggregate(total=Sum('total'))['total'] or Decimal('0')
            veh_returns_abs = abs(veh_returns)
            veh_expenses = Expense.objects.filter(vehicle=vehicle, date__range=[start_date, end_date]).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            
            vehicle_data.append({
                'vehicle': vehicle,
                'sales': veh_sales,
                'cash': veh_cash,
                'credit': veh_credit,
                'cheque': veh_cheque,
                'discount': veh_discount,
                'returns': veh_returns_abs,
                'expenses': veh_expenses,
                'net': veh_sales - veh_returns_abs - veh_expenses,
            })
    
    return_products = SalesItem.objects.filter(
        bill__in=bills, 
        quantity__lt=0
    ).values('product__name', 'product__code').annotate(
        total_returned_qty=Sum('quantity'),
        total_returned_value=Sum('total')
    ).order_by('total_returned_value')
    
    expense_by_category = expenses.values('category').annotate(total=Sum('amount')).order_by('-total')
    
    daily_data = []
    if (end_date - start_date).days > 1:
        current_date = start_date
        while current_date <= end_date:
            day_bills = SalesBill.objects.filter(date=current_date)
            if day_bills.exists():
                day_sales = day_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
                day_cash = Payment.objects.filter(bill__in=day_bills, type='Cash').aggregate(total=Sum('amount'))['total'] or Decimal('0')
                day_credit = Payment.objects.filter(bill__in=day_bills, type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
                day_cheque = Payment.objects.filter(bill__in=day_bills, type='Cheque').aggregate(total=Sum('amount'))['total'] or Decimal('0')
                day_expenses = Expense.objects.filter(date=current_date).aggregate(total=Sum('amount'))['total'] or Decimal('0')
                daily_data.append({
                    'date': current_date.strftime('%Y-%m-%d'),
                    'sales': day_sales,
                    'cash': day_cash,
                    'credit': day_credit,
                    'cheque': day_cheque,
                    'expenses': day_expenses,
                })
            current_date += timedelta(days=1)
    
    context = {
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
        'total_sales': total_sales,
        'cash_total': cash_total,
        'credit_total': credit_total,
        'cheque_total': cheque_total,
        'discount_total': discount_total,
        'return_total': return_total_abs,
        'expense_total': expense_total,
        'net_profit': net_profit,
        'vehicle_data': vehicle_data,
        'return_products': return_products,
        'expense_by_category': expense_by_category,
        'daily_data': daily_data,
        'bill_count': bills.count(),
        'today': today,
    }
    
    return render(request, 'core/reports.html', context)


@login_required
@permission_required('view_employees')  # We'll add this permission
def employee_list(request):
    """List all employees with filters"""
    employees = Employee.objects.all()
    
    # Search
    search = request.GET.get('search', '')
    if search:
        employees = employees.filter(
            Q(name__icontains=search) | 
            Q(phone__icontains=search) |
            Q(email__icontains=search)
        )
    
    # Filter by position
    position = request.GET.get('position', '')
    if position:
        employees = employees.filter(position=position)
    
    # Filter by active status
    status = request.GET.get('status', '')
    if status == 'active':
        employees = employees.filter(is_active=True)
    elif status == 'inactive':
        employees = employees.filter(is_active=False)
    
    context = {
        'employees': employees,
        'search': search,
        'selected_position': position,
        'selected_status': status,
        'positions': Employee.POSITION_CHOICES,
        'total_count': employees.count(),
    }
    return render(request, 'core/employee_list.html', context)


@login_required
@permission_required('manage_employees')
def employee_add(request):
    if request.method == 'POST':
        form = EmployeeForm(request.POST)
        if form.is_valid():
            employee = form.save(commit=False)
            # Ensure rep_code is None if position not Rep
            if employee.position != 'Rep':
                employee.rep_code = None
                employee.rep_invoice_counter = 0
            employee.save()
            messages.success(request, f'Employee {employee.name} added successfully!')
            return redirect('core:employee_list')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = EmployeeForm()
    
    return render(request, 'core/employee_form.html', {
        'form': form,
        'action': 'Add',
        'employee': None, 
        'positions': Employee.POSITION_CHOICES, 
        'today': date.today(),
    })


@login_required
@permission_required('manage_employees')
def employee_edit(request, employee_id):
    employee = get_object_or_404(Employee, id=employee_id)
    if request.method == 'POST':
        form = EmployeeForm(request.POST, instance=employee)
        if form.is_valid():
            emp = form.save(commit=False)
            if emp.position != 'Rep':
                emp.rep_code = None
                emp.rep_invoice_counter = 0
            emp.save()
            messages.success(request, f'Employee {employee.name} updated successfully!')
            return redirect('core:employee_list')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = EmployeeForm(instance=employee)
    
    return render(request, 'core/employee_form.html', {
        'form': form,
        'action': 'Edit',
        'employee': employee,
        'positions': Employee.POSITION_CHOICES,
        'today': date.today(),
    })


@login_required
@permission_required('manage_employees')
def employee_toggle_status(request, employee_id):
    """Activate or deactivate an employee"""
    employee = get_object_or_404(Employee, id=employee_id)
    employee.is_active = not employee.is_active
    employee.save()
    status = 'activated' if employee.is_active else 'deactivated'
    messages.success(request, f'Employee {employee.name} has been {status}.')
    return redirect('core:employee_list')


@login_required
@permission_required('manage_employees')
def employee_delete(request, employee_id):
    """Permanently delete an employee (use with caution)"""
    employee = get_object_or_404(Employee, id=employee_id)
    if request.method == 'POST':
        employee.delete()
        messages.success(request, f'Employee {employee.name} deleted permanently.')
        return redirect('core:employee_list')
    
    # GET request - show confirmation
    return render(request, 'core/employee_confirm_delete.html', {'employee': employee})


@csrf_exempt
def add_bank_api(request):
    """API endpoint to add a new bank"""
    if request.method == 'POST':
        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'error': 'Bank name is required.'})
        
        if Bank.objects.filter(name__iexact=name).exists():
            return JsonResponse({'success': False, 'error': 'Bank already exists.'})
        
        bank = Bank.objects.create(name=name)
        return JsonResponse({'success': True, 'id': bank.id, 'name': bank.name})
    
    return JsonResponse({'success': False, 'error': 'Invalid request.'})


@login_required
@admin_only
@permission_required('view_products')
def product_list(request):
    """List all products with search and filter"""
    products = Product.objects.all().select_related('category')
    
    # Search
    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) | 
            Q(code__icontains=search)
        )
    
    # Filter by category
    category_id = request.GET.get('category', '')
    if category_id and category_id.isdigit():
        products = products.filter(category_id=int(category_id))
    
    # Filter by status
    status = request.GET.get('status', '')
    if status == 'active':
        products = products.filter(is_active=True)
    elif status == 'inactive':
        products = products.filter(is_active=False)
    
    categories = Category.objects.filter(is_active=True)
    
    context = {
        'products': products,
        'categories': categories,
        'search': search,
        'selected_category': category_id,
        'selected_status': status,
        'total_count': products.count(),
    }
    return render(request, 'core/product_list.html', context)


@login_required
@admin_only
@permission_required('manage_products')
def product_add(request):
    try:
        if request.method == 'POST':
            form = ProductForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, 'Product added successfully!')
                return redirect('/products/')
        else:
            form = ProductForm()
        return render(request, 'core/product_form.html', {'form': form, 'product': None})
    except Exception as e:
        import traceback
        messages.error(request, f'Error: {e}')
        return render(request, 'core/product_form.html', {'form': ProductForm()})


@login_required
@admin_only
@permission_required('manage_products')
def product_edit(request, product_id):
    try:
        product = get_object_or_404(Product, id=product_id)
        if request.method == 'POST':
            form = ProductForm(request.POST, instance=product)
            if form.is_valid():
                form.save()
                messages.success(request, 'Product updated successfully!')
                return redirect('core:product_list')
        else:
            form = ProductForm(instance=product)
        
        return render(request, 'core/product_form.html', {
            'form': form,
            'product': product,
            'today': date.today(),
        })
    except Exception as e:
        import traceback
        messages.error(request, f'Error loading product: {str(e)}')
        return redirect('core:product_list')


@login_required
@admin_only
@permission_required('manage_products')
def product_delete(request, product_id):
    """Delete a product (with confirmation)"""
    product = get_object_or_404(Product, id=product_id)
    
    if request.method == 'POST':
        product.delete()
        messages.success(request, f'Product "{product.name}" deleted successfully.')
        return redirect('core:product_list')
    
    return render(request, 'core/product_confirm_delete.html', {'product': product})


@login_required
@admin_only
@permission_required('manage_products')
def product_toggle_status(request, product_id):
    """Activate or deactivate a product"""
    product = get_object_or_404(Product, id=product_id)
    product.is_active = not product.is_active
    product.save()
    status = 'activated' if product.is_active else 'deactivated'
    messages.success(request, f'Product "{product.name}" has been {status}.')
    return redirect('core:product_list')


@login_required
@permission_required('view_categories')   # ✅ New permission key
def category_list(request):
    """List all categories"""
    try:
        categories = Category.objects.all().annotate(product_count=Count('product'))
        
        search = request.GET.get('search', '')
        if search:
            categories = categories.filter(name__icontains=search)
        
        context = {
            'categories': categories,
            'search': search,
            'total_count': categories.count(),
        }
        return render(request, 'core/category_list.html', context)
    
    except Exception as e:
        import traceback
        from django.http import HttpResponse
        error_msg = traceback.format_exc()
        logger.error(f"CATEGORY LIST ERROR: {e}\n{error_msg}")
        return HttpResponse(
            f"<html><body style='font-family:monospace;padding:20px;'>"
            f"<h1 style='color:red;'>Category List Error</h1>"
            f"<h2>{type(e).__name__}: {e}</h2>"
            f"<pre style='background:#f5f5f5;padding:15px;'>{error_msg}</pre>"
            f"</body></html>",
            status=500
        )


@login_required
@permission_required('manage_products')
def category_add(request):
    """Add a new category"""
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description', '')
        
        if not name:
            messages.error(request, 'Category name is required.')
            return render(request, 'core/category_form.html', {'action': 'Add', 'category': None})
        
        if Category.objects.filter(name__iexact=name).exists():
            messages.error(request, f'Category "{name}" already exists.')
            return render(request, 'core/category_form.html', {'action': 'Add', 'category': None})
        
        Category.objects.create(name=name, description=description)
        messages.success(request, f'Category "{name}" added successfully!')
        return redirect('core:category_list')
    
    return render(request, 'core/category_form.html', {'action': 'Add', 'category': None})


@login_required
@permission_required('manage_products')
def category_edit(request, category_id):
    """Edit an existing category"""
    category = get_object_or_404(Category, id=category_id)
    
    if request.method == 'POST':
        name = request.POST.get('name')
        description = request.POST.get('description', '')
        
        if not name:
            messages.error(request, 'Category name is required.')
            return render(request, 'core/category_form.html', {'action': 'Edit', 'category': category})
        
        if Category.objects.filter(name__iexact=name).exclude(id=category_id).exists():
            messages.error(request, f'Category "{name}" already exists.')
            return render(request, 'core/category_form.html', {'action': 'Edit', 'category': category})
        
        category.name = name
        category.description = description
        category.save()
        
        messages.success(request, f'Category "{category.name}" updated successfully!')
        return redirect('core:category_list')
    
    return render(request, 'core/category_form.html', {'action': 'Edit', 'category': category})


@login_required
@permission_required('manage_products')
def category_delete(request, category_id):
    """Delete a category (with confirmation)"""
    category = get_object_or_404(Category, id=category_id)
    
    if request.method == 'POST':
        category.delete()
        messages.success(request, f'Category "{category.name}" deleted successfully.')
        return redirect('core:category_list')
    
    return render(request, 'core/category_confirm_delete.html', {'category': category})


@login_required
@permission_required('view_products')
def stock_view(request):
    """View all stock (warehouse + vehicles)"""
    products = Product.objects.filter(is_active=True).select_related('category')
    
    # Search
    search = request.GET.get('search', '')
    if search:
        products = products.filter(
            Q(name__icontains=search) | 
            Q(code__icontains=search)
        )
    
    # Filter by category
    category_id = request.GET.get('category', '')
    if category_id and category_id.isdigit():
        products = products.filter(category_id=int(category_id))
    
    # Prepare stock data
    stock_data = []
    for product in products:
        warehouse_stock = product.get_warehouse_stock()
        vehicle_stock = product.get_vehicle_stock()
        total_stock = warehouse_stock + vehicle_stock
        
        # Get vehicle stock details
        vehicle_stocks = VehicleStock.objects.filter(product=product).select_related('vehicle')
        vehicle_details = []
        for vs in vehicle_stocks:
            vehicle_details.append({
                'vehicle': vs.vehicle.vehicle_number,
                'driver': vs.vehicle.driver_name,
                'quantity': vs.quantity,
            })
        
        stock_data.append({
            'product': product,
            'warehouse_stock': warehouse_stock,
            'vehicle_stock': vehicle_stock,
            'total_stock': total_stock,
            'vehicle_details': vehicle_details,
            'profit_margin': product.get_profit_margin(),
        })
    
    # Calculate totals
    total_warehouse = sum(item['warehouse_stock'] for item in stock_data)
    total_vehicle = sum(item['vehicle_stock'] for item in stock_data)
    total_stock_all = sum(item['total_stock'] for item in stock_data)
    
    categories = Category.objects.filter(is_active=True)
    
    context = {
        'stock_data': stock_data,
        'categories': categories,
        'search': search,
        'selected_category': category_id,
        'total_warehouse': total_warehouse,
        'total_vehicle': total_vehicle,
        'total_stock_all': total_stock_all,
        'total_products': len(stock_data),
    }
    return render(request, 'core/stock_view.html', context)


@login_required
@permission_required('view_purchases')
def purchase_list(request):
    """List all purchases with filters"""
    purchases = Purchase.objects.all().select_related('supplier', 'rep')
    
    # Search by Invoice No or PO Number
    search = request.GET.get('search', '')
    if search:
        purchases = purchases.filter(
            Q(invoice_no__icontains=search) | 
            Q(po_number__icontains=search) |
            Q(supplier__name__icontains=search)
        )
    
    # Date filter
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        purchases = purchases.filter(purchase_date__gte=start_date)
    if end_date:
        purchases = purchases.filter(purchase_date__lte=end_date)
    
    # Supplier filter
    supplier_id = request.GET.get('supplier', '')
    if supplier_id and supplier_id.isdigit():
        purchases = purchases.filter(supplier_id=int(supplier_id))
    
    # Payment Status filter
    payment_status = request.GET.get('payment_status', '')
    if payment_status:
        purchases = purchases.filter(payment_status=payment_status)
    
    # Status filter
    status = request.GET.get('status', '')
    if status:
        purchases = purchases.filter(status=status)
    
    suppliers = Supplier.objects.filter(is_active=True)
    

    outstanding_purchases = purchases.filter(paid_amount__lt=F('total'))
    total_cost_sum = outstanding_purchases.aggregate(total=Sum('total'))['total'] or Decimal('0')
    
    context = {
        'purchases': purchases,
        'suppliers': suppliers,
        'payment_status_choices': Purchase.PAYMENT_STATUS_CHOICES,
        'status_choices': Purchase.STATUS_CHOICES,
        'selected_supplier': supplier_id,
        'selected_payment_status': payment_status,
        'selected_status': status,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'total_count': purchases.count(),
        'total_cost_sum': total_cost_sum,
        'today': date.today(),  # ✅ ADD THIS
    }
    return render(request, 'core/purchase_list.html', context)


@login_required
@permission_required('manage_purchases')
def purchase_add(request):
    suppliers = Supplier.objects.filter(is_active=True)
    reps = Employee.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    
    if request.method == 'POST':
        # Debug – you can keep or remove after testing
        print("===== PURCHASE DATE DEBUG =====")
        print("POST data:", request.POST)
        print("purchase_date raw:", request.POST.get('purchase_date'))
        
        supplier_id = request.POST.get('supplier')
        rep_id = request.POST.get('rep')
        po_number = request.POST.get('po_number')
        invoice_no = request.POST.get('invoice_no')
        
        # ✅ Date parsing with proper error handling
        purchase_date_str = request.POST.get('purchase_date')
        if purchase_date_str:
            try:
                purchase_date = datetime.strptime(purchase_date_str, '%Y-%m-%d').date()
                print(f"Parsed purchase_date: {purchase_date}")
            except ValueError:
                purchase_date = date.today()
                print("Date parse error – using today")
        else:
            purchase_date = date.today()
            print("No purchase_date submitted – using today")
        
        due_date_str = request.POST.get('due_date')
        due_date = None
        if due_date_str:
            try:
                due_date = datetime.strptime(due_date_str, '%Y-%m-%d').date()
            except ValueError:
                pass
        
        tax_rate = int(request.POST.get('tax_rate', 0))
        is_vat_bill = request.POST.get('is_vat_bill') == 'on'
        paid_amount = Decimal(request.POST.get('paid_amount', '0') or '0')
        notes = request.POST.get('notes', '')
        payment_status = request.POST.get('payment_status', 'PENDING')
        
        # Validate
        if not supplier_id or not invoice_no:
            messages.error(request, 'Supplier and Invoice Number are required.')
            return render(request, 'core/purchase_add.html', {
                'suppliers': suppliers,
                'reps': reps,
                'products': products,
                'tax_rates': Purchase.TAX_RATE_CHOICES,
                'today': date.today(),
            })
        
        supplier = get_object_or_404(Supplier, id=supplier_id)
        rep = None
        if rep_id:
            rep = get_object_or_404(Employee, id=rep_id)
        
        # === CREATE PURCHASE ===
        purchase = Purchase.objects.create(
            supplier=supplier,
            rep=rep,
            po_number=po_number or '',
            invoice_no=invoice_no,
            purchase_date=purchase_date,  # ✅ Use the parsed date
            due_date=due_date,
            tax_rate=tax_rate,
            is_vat_bill=is_vat_bill,
            paid_amount=paid_amount,
            payment_status=payment_status,
            notes=notes,
            status='PENDING',
            created_by=request.user,
        )
        
        
        print(f"Purchase created with date: {purchase.purchase_date}")
        
        # Process items
        subtotal = Decimal('0')
        foc_value = Decimal('0')
        items_data = []
        
        item_count = int(request.POST.get('item_count', 0))
        for i in range(item_count):
            product_id = request.POST.get(f'product_{i}')
            quantity = Decimal(request.POST.get(f'qty_{i}', '0') or '0')
            cost_price = Decimal(request.POST.get(f'cost_{i}', '0') or '0')
            retail_price = Decimal(request.POST.get(f'retail_{i}', '0') or '0')
            wholesale_price = Decimal(request.POST.get(f'wholesale_{i}', '0') or '0')
            is_foc = request.POST.get(f'is_foc_{i}', 'false') == 'true'

            if quantity != quantity.to_integral_value():
                messages.error(request, '❌ Quantity cannot contain decimals. Please use whole numbers.')
                return redirect('/purchase/add/')
            
            if not product_id or quantity <= 0:
                continue
            
            product = get_object_or_404(Product, id=product_id)

            if is_foc:
                
                if cost_price is None or cost_price == '':
                    cost_price = Decimal('0')
                if wholesale_price is None or wholesale_price == '':
                    wholesale_price = Decimal('0')
                if retail_price is None or retail_price == '':
                    retail_price = Decimal('0')
                
                total = Decimal('0')
                retail_total = Decimal('0')
                wholesale_total = Decimal('0')
                
            else:
                
                if cost_price <= 0:
                    continue
                total = quantity * cost_price
                retail_total = quantity * retail_price
                wholesale_total = quantity * wholesale_price
            
            PurchaseItem.objects.create(
                purchase=purchase,
                product=product,
                quantity=quantity,
                cost_price=cost_price,
                retail_price=retail_price,
                wholesale_price=wholesale_price,
                total=total,
                retail_total=quantity * retail_price,
                wholesale_total=quantity * wholesale_price,
                is_foc=is_foc,
            )
            
            if not is_foc:
                subtotal += total
            
            if is_foc:
                foc_value += total
            
            items_data.append({
                'product': product,
                'quantity': quantity,
                'cost_price': cost_price,
                'retail_price': retail_price,
                'wholesale_price': wholesale_price,
                'total': total,
                'is_foc': is_foc,
            })
        
        if items_data:
            purchase.subtotal = subtotal
            purchase.tax_amount = (subtotal * tax_rate) / 100
            purchase.total = subtotal + purchase.tax_amount
            purchase.foc_value = foc_value
            purchase.save()
            
            messages.success(request, f'Purchase #{purchase.invoice_no} created successfully!')
            return redirect('core:purchase_list')
        else:
            purchase.delete()
            messages.error(request, 'Please add at least one item to the purchase.')
            return render(request, 'core/purchase_add.html', {
                'suppliers': suppliers,
                'reps': reps,
                'products': products,
                'tax_rates': Purchase.TAX_RATE_CHOICES,
                'today': date.today(),
            })
    
    # GET request
    return render(request, 'core/purchase_add.html', {
        'suppliers': suppliers,
        'reps': reps,
        'products': products,
        'tax_rates': Purchase.TAX_RATE_CHOICES,
        'today': date.today(),
        'random_po': f"{random.randint(100000, 999999)}",
    })

@login_required
@permission_required('view_purchases')
def purchase_detail(request, purchase_id):
    purchase = get_object_or_404(Purchase, id=purchase_id)
    items = purchase.items.all()
    
    # Calculate outstanding balance
    outstanding = purchase.total - purchase.paid_amount
    
    # Get payment history
    payments = purchase.payments.all()
    
    # Check if overdue
    is_overdue = False
    if purchase.due_date and purchase.due_date < date.today() and outstanding > 0:
        is_overdue = True
    
    context = {
        'purchase': purchase,
        'items': items,
        'outstanding': outstanding,
        'payments': payments,
        'is_overdue': is_overdue,
        'today': date.today(),
    }
    return render(request, 'core/purchase_detail.html', context)


@login_required
@permission_required('manage_purchases')
def make_purchase_payment(request, purchase_id):
    try:
        purchase = get_object_or_404(Purchase, id=purchase_id)
        
        # Calculate outstanding
        outstanding = purchase.total - purchase.paid_amount
        
        if request.method == 'POST':
            amount = Decimal(request.POST.get('amount', '0'))
            payment_date = request.POST.get('payment_date', str(date.today()))
            payment_method = request.POST.get('payment_method', 'CASH')
            reference_no = request.POST.get('reference_no', '')
            notes = request.POST.get('notes', '')
            
            # Validate
            if amount <= 0:
                messages.error(request, 'Payment amount must be greater than zero.')
                return redirect('core:purchase_detail', purchase_id=purchase.id)
            
            if amount > outstanding:
                messages.error(request, f'Payment amount cannot exceed outstanding balance (Rs {outstanding}).')
                return redirect('core:purchase_detail', purchase_id=purchase.id)
            
            with transaction.atomic():
                # Create payment record
                payment = PurchasePayment.objects.create(
                    purchase=purchase,
                    amount=amount,
                    payment_date=payment_date,
                    payment_method=payment_method,
                    reference_no=reference_no,
                    notes=notes,
                    created_by=request.user,
                )
                
                # Update purchase paid_amount
                purchase.paid_amount += amount
                purchase.save()
                
                # Check if fully paid
                if purchase.paid_amount >= purchase.total:
                    purchase.payment_status = 'COMPLETE'
                    purchase.save()
                    messages.success(request, f'✅ Purchase #{purchase.invoice_no} fully paid!')
                else:
                    messages.success(request, f'✅ Payment of Rs {amount} recorded for purchase #{purchase.invoice_no}.')
            
            return redirect('core:purchase_detail', purchase_id=purchase.id)
        
        # GET request - redirect to detail
        return redirect('core:purchase_detail', purchase_id=purchase.id)
    
    except Exception as e:
        import traceback
        error_msg = traceback.format_exc()
        logger.error(f"make_purchase_payment error: {e}\n{error_msg}")
        messages.error(request, f'❌ Error making payment: {str(e)}')
        return redirect('core:purchase_detail', purchase_id=purchase_id)



@login_required
@permission_required('manage_purchases')
def purchase_receive(request, purchase_id):
    """Mark purchase as received - updates stock"""
    purchase = get_object_or_404(Purchase, id=purchase_id)
    items = purchase.items.all().select_related('product')
    
    if request.method == 'POST':
        with transaction.atomic():
            for item in items:
                # Update product cost price (if changed)
                if item.cost_price != item.product.cost_price:
                    item.product.cost_price = item.cost_price
                    item.product.save()
                
                # Get current warehouse stock
                warehouse_stock, created = WarehouseStock.objects.get_or_create(
                    product=item.product
                )
                
                old_stock = warehouse_stock.quantity
                
                # Add quantity to warehouse stock
                warehouse_stock.quantity += item.quantity
                warehouse_stock.save()
                
                # Create stock movement log
                StockMovement.objects.create(
                    product=item.product,
                    movement_type='PURCHASE',
                    quantity=item.quantity,
                    previous_stock=old_stock,
                    new_stock=warehouse_stock.quantity,
                    reference=f"PO: {purchase.invoice_no}",
                    notes=f"Purchase received from {purchase.supplier.name}",
                    created_by=request.user,
                )
            
            # Update purchase status
            purchase.status = 'RECEIVED'
            purchase.received_at = timezone.now()
            purchase.received_by = request.user
            purchase.save()
            
            messages.success(request, f'Purchase #{purchase.invoice_no} received successfully! Stock updated.')
            return redirect('core:purchase_list')
    
    return render(request, 'core/purchase_receive.html', {
        'purchase': purchase,
        'items': items,
    })


@login_required
@permission_required('manage_purchases')
def purchase_edit(request, purchase_id):
    """Edit a purchase (only if not received)"""
    purchase = get_object_or_404(Purchase, id=purchase_id)
    suppliers = Supplier.objects.filter(is_active=True)
    reps = Employee.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    
    if purchase.status == 'RECEIVED':
        messages.error(request, 'Cannot edit a received purchase.')
        return redirect('core:purchase_list')
    
    if request.method == 'POST':
        # Update header
        purchase.supplier_id = request.POST.get('supplier')
        purchase.rep_id = request.POST.get('rep') or None
        purchase.po_number = request.POST.get('po_number', '')
        purchase.invoice_no = request.POST.get('invoice_no')
        purchase.purchase_date = request.POST.get('purchase_date') or date.today()
        purchase.due_date = request.POST.get('due_date') or None
        purchase.tax_rate = int(request.POST.get('tax_rate', 0))
        purchase.tax_invoice_no = request.POST.get('tax_invoice_no', '')
        purchase.paid_amount = Decimal(request.POST.get('paid_amount', '0') or '0')
        purchase.payment_status = request.POST.get('payment_status', 'PENDING')
        purchase.notes = request.POST.get('notes', '')
        
        # Delete old items
        purchase.items.all().delete()
        
        # Process new items
        subtotal = Decimal('0')
        item_count = int(request.POST.get('item_count', 0))
        for i in range(item_count):
            product_id = request.POST.get(f'product_{i}')
            quantity = Decimal(request.POST.get(f'qty_{i}', '0') or '0')
            cost_price = Decimal(request.POST.get(f'cost_{i}', '0') or '0')
            retail_price = Decimal(request.POST.get(f'retail_{i}', '0') or '0')
            wholesale_price = Decimal(request.POST.get(f'wholesale_{i}', '0') or '0')
            
            if not product_id or quantity <= 0 or cost_price <= 0:
                continue
            
            product = get_object_or_404(Product, id=product_id)
            total = quantity * cost_price
            retail_total = quantity * retail_price
            wholesale_total = quantity * wholesale_price
            
            PurchaseItem.objects.create(
                purchase=purchase,
                product=product,
                quantity=quantity,
                cost_price=cost_price,
                retail_price=retail_price,
                wholesale_price=wholesale_price,
                total=total,
                retail_total=retail_total,
                wholesale_total=wholesale_total,
            )
            
            subtotal += total
        
        purchase.subtotal = subtotal
        purchase.tax_amount = (subtotal * purchase.tax_rate) / 100
        purchase.total = subtotal + purchase.tax_amount
        purchase.save()
        
        messages.success(request, f'Purchase #{purchase.invoice_no} updated successfully!')
        return redirect('core:purchase_list')
    
    context = {
        'purchase': purchase,
        'items': purchase.items.all().select_related('product'),
        'suppliers': suppliers,
        'reps': reps,
        'products': products,
        'tax_rates': Purchase.TAX_RATE_CHOICES,
    }
    return render(request, 'core/purchase_edit.html', context)


@login_required
@permission_required('manage_purchases')
def delete_purchase(request, purchase_id):
    """
    Delete a purchase (only if not received).
    Shows confirmation page on GET, deletes on POST.
    """
    purchase = get_object_or_404(Purchase, id=purchase_id)
    
    # Prevent deletion of received purchases
    if purchase.status == 'RECEIVED':
        messages.error(request, f'❌ Cannot delete purchase #{purchase.invoice_no} – it has already been received.')
        return redirect('core:purchase_list')
    
    if request.method == 'POST':
        invoice_no = purchase.invoice_no
        purchase.delete()
        messages.success(request, f'✅ Purchase #{invoice_no} deleted successfully.')
        return redirect('core:purchase_list')
    
    # GET request – show confirmation page
    return render(request, 'core/purchase_confirm_delete.html', {'purchase': purchase})


@login_required
@permission_required('manage_purchases')
def supplier_list(request):
    """List all suppliers"""
    suppliers = Supplier.objects.all()
    
    search = request.GET.get('search', '')
    if search:
        suppliers = suppliers.filter(
            Q(name__icontains=search) | 
            Q(contact_person__icontains=search) |
            Q(phone__icontains=search)
        )
    
    context = {
        'suppliers': suppliers,
        'search': search,
        'total_count': suppliers.count(),
    }
    return render(request, 'core/supplier_list.html', context)


@login_required
@permission_required('manage_purchases')
def supplier_add(request):
    """Add a new supplier"""
    if request.method == 'POST':
        name = request.POST.get('name')
        contact_person = request.POST.get('contact_person')
        phone = request.POST.get('phone')
        email = request.POST.get('email')
        address = request.POST.get('address')
        tax_number = request.POST.get('tax_number')
        notes = request.POST.get('notes')
        
        if not name:
            messages.error(request, 'Supplier name is required.')
            return render(request, 'core/supplier_form.html', {'action': 'Add', 'supplier': None})
        
        if Supplier.objects.filter(name__iexact=name).exists():
            messages.error(request, f'Supplier "{name}" already exists.')
            return render(request, 'core/supplier_form.html', {'action': 'Add', 'supplier': None})
        
        Supplier.objects.create(
            name=name,
            contact_person=contact_person,
            phone=phone,
            email=email,
            address=address,
            tax_number=tax_number,
            notes=notes,
            is_active=True
        )
        
        messages.success(request, f'Supplier "{name}" added successfully!')
        return redirect('core:supplier_list')
    
    return render(request, 'core/supplier_form.html', {'action': 'Add', 'supplier': None})


@login_required
@permission_required('manage_purchases')
def supplier_edit(request, supplier_id):
    """Edit a supplier"""
    supplier = get_object_or_404(Supplier, id=supplier_id)
    
    if request.method == 'POST':
        supplier.name = request.POST.get('name')
        supplier.contact_person = request.POST.get('contact_person')
        supplier.phone = request.POST.get('phone')
        supplier.email = request.POST.get('email')
        supplier.address = request.POST.get('address')
        supplier.tax_number = request.POST.get('tax_number')
        supplier.notes = request.POST.get('notes')
        supplier.is_active = request.POST.get('is_active') == 'on'
        supplier.save()
        
        messages.success(request, f'Supplier "{supplier.name}" updated successfully!')
        return redirect('core:supplier_list')
    
    return render(request, 'core/supplier_form.html', {'action': 'Edit', 'supplier': supplier})


@login_required
@permission_required('manage_purchases')
def supplier_delete(request, supplier_id):
    """Delete a supplier"""
    supplier = get_object_or_404(Supplier, id=supplier_id)
    
    if supplier.purchases.exists():
        messages.error(request, f'Cannot delete "{supplier.name}" as it has purchase records.')
        return redirect('core:supplier_list')
    
    if request.method == 'POST':
        supplier.delete()
        messages.success(request, f'Supplier "{supplier.name}" deleted successfully.')
        return redirect('core:supplier_list')
    
    return render(request, 'core/supplier_confirm_delete.html', {'supplier': supplier})


@login_required
@permission_required('view_sales')
def cheque_list(request):
    """List all cheques with filters. Hides Cleared & Bounced cheques."""
    # ✅ Only show PENDING and DEPOSITED cheques
    cheques = Cheque.objects.filter(status__in=['PENDING', 'DEPOSITED']).select_related('bank', 'sales_bill')
    
    # Search
    search = request.GET.get('search', '')
    if search:
        cheques = cheques.filter(
            Q(cheque_no__icontains=search) | 
            Q(customer_name__icontains=search) |
            Q(sales_bill__invoice_no__icontains=search)
        )
    
    # Date filter (✅ FIXED: using created_at date, not cheque_date)
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        cheques = cheques.filter(date__gte=start_date) 
    if end_date:
        cheques = cheques.filter(date__lte=end_date)
    
    # Bank filter
    bank_id = request.GET.get('bank', '')
    if bank_id and bank_id.isdigit():
        cheques = cheques.filter(bank_id=int(bank_id))
    
    # Status filter (Will only filter within PENDING/DEPOSITED)
    status = request.GET.get('status', '')
    if status:
        cheques = cheques.filter(status=status)
    
    # ✅ Order strictly by the date written on the cheque
    cheques = cheques.order_by('cheque_date', 'created_at')
    
    banks = Bank.objects.filter(is_active=True)
    
    # Totals
    total_cheques = cheques.count()
    total_amount = cheques.aggregate(total=Sum('amount'))['total'] or 0
    pending_amount = cheques.filter(status='PENDING').aggregate(total=Sum('amount'))['total'] or 0
    deposited_amount = cheques.filter(status='DEPOSITED').aggregate(total=Sum('amount'))['total'] or 0
    cleared_amount = cheques.filter(status='CLEARED').aggregate(total=Sum('amount'))['total'] or 0
    bounced_amount = cheques.filter(status='BOUNCED').aggregate(total=Sum('amount'))['total'] or 0

    page_number = request.GET.get('page', 1)
    paginator = Paginator(cheques, 45) # Show 45 cheques per page
    
    try:
        paginated_cheques = paginator.page(page_number)
    except PageNotAnInteger:
        paginated_cheques = paginator.page(1)
    except EmptyPage:
        paginated_cheques = paginator.page(paginator.num_pages)
    
    context = {
        'cheques': paginated_cheques, 
        'banks': banks,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_bank': bank_id,
        'selected_status': status,
        'total_cheques': total_cheques,
        'total_amount': total_amount,
        'pending_amount': pending_amount,
        'deposited_amount': deposited_amount,
        'cleared_amount': cleared_amount,
        'bounced_amount': bounced_amount,
        'status_choices': Cheque.STATUS_CHOICES,
    }
    return render(request, 'core/cheque_list.html', context)


@login_required
@permission_required('view_sales')
def cheque_detail(request, cheque_id):
    """View cheque details"""
    cheque = get_object_or_404(Cheque, id=cheque_id)
    
    context = {
        'cheque': cheque,
    }
    return render(request, 'core/cheque_detail.html', context)


@login_required
@permission_required('create_sales')
def cheque_deposit(request, cheque_id):
    """Mark cheque as deposited"""
    cheque = get_object_or_404(Cheque, id=cheque_id)
    
    if cheque.status != 'PENDING':
        messages.error(request, f'Cannot deposit a cheque with status: {cheque.get_status_display()}')
        return redirect('core:cheque_list')
    
    if request.method == 'POST':
        deposit_date = request.POST.get('deposit_date')
        notes = request.POST.get('notes', '')
        
        if not deposit_date:
            messages.error(request, 'Please enter a deposit date.')
            return render(request, 'core/cheque_deposit.html', {'cheque': cheque})
        
        cheque.status = 'DEPOSITED'
        cheque.deposit_date = deposit_date
        cheque.notes = notes
        cheque.save()
        
        messages.success(request, f'Cheque #{cheque.cheque_no} marked as DEPOSITED.')
        return redirect('core:cheque_list')
    
    return render(request, 'core/cheque_deposit.html', {'cheque': cheque})


@login_required
@permission_required('create_sales')
def cheque_clear(request, cheque_id):
    """Mark cheque as cleared"""
    cheque = get_object_or_404(Cheque, id=cheque_id)
    
    if cheque.status != 'DEPOSITED':
        messages.error(request, f'Cannot clear a cheque with status: {cheque.get_status_display()}')
        return redirect('core:cheque_list')
    
    if request.method == 'POST':
        cleared_date = request.POST.get('cleared_date')
        notes = request.POST.get('notes', '')
        
        if not cleared_date:
            messages.error(request, 'Please enter a cleared date.')
            return render(request, 'core/cheque_clear.html', {'cheque': cheque})
        
        cheque.status = 'CLEARED'
        cheque.cleared_date = cleared_date
        cheque.notes = notes
        cheque.save()
        
        # Update sales bill payment status if all payments complete
        # This is optional - you can add logic to check if the bill is fully paid
        
        messages.success(request, f'Cheque #{cheque.cheque_no} marked as CLEARED.')
        return redirect('core:cheque_list')
    
    return render(request, 'core/cheque_clear.html', {'cheque': cheque})


@login_required
@permission_required('manage_cheques')
def bounce_cheque(request, cheque_id):
    cheque = get_object_or_404(Cheque, id=cheque_id)
    bill = cheque.sales_bill

    if request.method == 'POST':
        bounce_reason = request.POST.get('bounce_reason')
        add_bank_charge = request.POST.get('add_bank_charge') == 'on'
        try:
            bank_charge_amount = Decimal(request.POST.get('bank_charge_amount', '0') or '0')
        except Exception:
            bank_charge_amount = Decimal('0')
        notes = request.POST.get('notes', '')

        if not bounce_reason:
            messages.error(request, 'Please provide a bounce reason.')
            return render(request, 'core/cheque_bounce.html', {'cheque': cheque})

        try:
            with transaction.atomic():
                # ===== 1. Mark cheque as bounced =====
                cheque.status = 'BOUNCED'
                cheque.bounce_reason = bounce_reason
                if hasattr(cheque, 'bounced_at'):
                    cheque.bounced_at = timezone.now()
                if hasattr(cheque, 'bounced_by'):
                    cheque.bounced_by = request.user
                cheque.notes = notes
                cheque.save()
                logger.info(f"Cheque {cheque.cheque_no} marked as BOUNCED")

                # ===== 2. Reverse the correct Cheque payment =====
                payment = Payment.objects.filter(
                    bill=bill, type='Cheque', amount=cheque.amount, is_reversed=False
                ).order_by('-id').first()
                if not payment:
                    payment = Payment.objects.filter(
                        bill=bill, type='Cheque', is_reversed=False
                    ).order_by('-id').first()

                if payment:
                    payment.is_reversed = True
                    if hasattr(payment, 'reversed_at'):
                        payment.reversed_at = timezone.now()
                    if hasattr(payment, 'reversed_by'):
                        payment.reversed_by = request.user
                    if hasattr(payment, 'reversed_cheque'):
                        payment.reversed_cheque = cheque
                    payment.save()
                    logger.info(f"Payment {payment.id} reversed")
                else:
                    logger.warning(f"No matching Cheque payment found for bill {bill.invoice_no}")

                # ===== 3. Ensure Credit payment reflects the actual shortfall =====
                real_paid = Payment.objects.filter(
                    bill=bill, is_reversed=False
                ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')

                existing_credit = Payment.objects.filter(
                    bill=bill, type='Credit', is_reversed=False
                ).aggregate(t=Sum('amount'))['t'] or Decimal('0')

                required_credit = (bill.net_total or Decimal('0')) - real_paid
                if required_credit > 0:
                    diff = required_credit - existing_credit
                    if diff > 0:
                        Payment.objects.create(bill=bill, type='Credit', amount=diff, payment_date=bill.date)
                        logger.info(f"Credit payment increased by {diff}")
                    elif diff < 0:
                        cp = Payment.objects.filter(bill=bill, type='Credit', is_reversed=False).order_by('-id').first()
                        if cp:
                            cp.amount = max(Decimal('0'), cp.amount + diff)
                            cp.save()
                            logger.info(f"Credit payment reduced by {abs(diff)}")

                # ===== 4/5. Recalculate & set status =====
                outstanding = (bill.net_total or Decimal('0')) - real_paid
                if outstanding > 0:
                    bill.status = 'PENDING'
                else:
                    bill.status = 'COMPLETED'
                bill.save()
 
                # ===== 6. Reset Credit Collection =====
                try:
                    collection = CreditCollection.objects.filter(sales_bill=bill).first()
                    if collection:
                        collection.status = 'PENDING'
                        if hasattr(collection, 'date_taken'):
                            collection.date_taken = None
                        collection.save()
                    else:
                        CreditCollection.objects.create(
                            sales_bill=bill,
                            status='PENDING'
                        )
                    logger.info(f"CreditCollection set to PENDING")
                except Exception as cc_err:
                    logger.warning(f"CreditCollection error (non-fatal): {cc_err}")

                # ===== 7. Add bank charge (SAFE) =====
                if add_bank_charge and bank_charge_amount > 0:
                    try:
                        # Find a valid category from Expense model
                        valid_cats = []
                        if hasattr(Expense, 'CATEGORY_CHOICES'):
                            valid_cats = [c[0] for c in Expense.CATEGORY_CHOICES]
                        
                        # Try candidates in order of preference
                        category_value = None
                        for candidate in ['Bank Charges', 'BANK_CHARGES', 'Bank_Charges', 'BANK', 'OTHER', 'Other', 'OTHER_EXPENSE']:
                            if candidate in valid_cats:
                                category_value = candidate
                                break
                        
                        # Fallback: use first valid category
                        if not category_value:
                            category_value = valid_cats[0] if valid_cats else 'OTHER'
                        
                        logger.info(f"Using category '{category_value}' for bank charge")

                        # Build the expense safely
                        expense_kwargs = {
                            'date': timezone.now().date(),
                            'category': category_value,
                            'amount': bank_charge_amount,
                        }
                        
                        # Only set fields if they exist on the model
                        expense_fields = [f.name for f in Expense._meta.fields]
                        if 'vehicle' in expense_fields:
                            expense_kwargs['vehicle'] = None
                        if 'note' in expense_fields:
                            expense_kwargs['note'] = f'Bank charge for bounced cheque {cheque.cheque_no}'
                        elif 'notes' in expense_fields:
                            expense_kwargs['notes'] = f'Bank charge for bounced cheque {cheque.cheque_no}'
                        if 'status' in expense_fields:
                            expense_kwargs['status'] = 'PAID'
                        if 'created_by' in expense_fields:
                            expense_kwargs['created_by'] = request.user
                        if 'employee' in expense_fields:
                            expense_kwargs['employee'] = None

                        expense = Expense.objects.create(**expense_kwargs)
                        logger.info(f"Expense {expense.id} created for bank charge {bank_charge_amount}")

                        # Link to cheque if fields exist
                        if hasattr(cheque, 'bank_charge_amount'):
                            cheque.bank_charge_amount = bank_charge_amount
                        if hasattr(cheque, 'bank_charge_expense'):
                            cheque.bank_charge_expense = expense
                        cheque.save()

                        messages.success(request, f'Bank charge Rs {bank_charge_amount} recorded.')
                    except Exception as exp_err:
                        import traceback
                        logger.error(f"Bank charge expense failed: {exp_err}")
                        logger.error(traceback.format_exc())
                        messages.warning(request, 'Payment reversed, but bank charge could not be recorded.')

                # ===== SUCCESS =====
                messages.success(
                    request,
                    f'✅ Cheque {cheque.cheque_no} bounced. Bill {bill.invoice_no} moved to Credit List (Outstanding: Rs {outstanding:.2f})'
                )
                return redirect('/cheques/')

        except Exception as e:
            import traceback
            logger.error(f"Bounce error FATAL: {e}")
            logger.error(traceback.format_exc())
            messages.error(request, f'❌ Error bouncing cheque: {str(e)}')
            return render(request, 'core/cheque_bounce.html', {'cheque': cheque})

    return render(request, 'core/cheque_bounce.html', {'cheque': cheque})



@login_required
@permission_required('view_reports')
def bounced_cheque_report(request):
    from datetime import date, datetime
    today = date.today()
    
    # ✅ If no date is selected, show ALL bounced cheques (default)
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    
    bounced_cheques = Cheque.objects.filter(
        status='BOUNCED'
    ).select_related('bank', 'bounced_by', 'sales_bill')
    
    # Apply dates only if selected
    if start_date:
        try:
            start_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
            bounced_cheques = bounced_cheques.filter(bounced_at__date__gte=start_obj)
        except ValueError:
            pass
    if end_date:
        try:
            end_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
            bounced_cheques = bounced_cheques.filter(bounced_at__date__lte=end_obj)
        except ValueError:
            pass
            
    # ✅ Auto-hide if the bill is now COMPLETED (means they paid the bounce)
    bounced_cheques = bounced_cheques.exclude(sales_bill__status='COMPLETED')
    
    # Calculate totals
    total_count = bounced_cheques.count()
    total_amount = bounced_cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    total_bank_charges = bounced_cheques.aggregate(total=Sum('bank_charge_amount'))['total'] or Decimal('0')
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'bounced_cheques': bounced_cheques,
        'total_count': total_count,
        'total_amount': total_amount,
        'total_bank_charges': total_bank_charges,
        'today': today,
    }
    return render(request, 'core/bounced_cheque_report.html', context)


@login_required
@permission_required('view_customers')
def customer_list(request):
    """List all customers with filters"""
    customers = Customer.objects.all()
    
    # Search
    search = request.GET.get('search', '')
    if search:
        customers = customers.filter(
            Q(name__icontains=search) | 
            Q(code__icontains=search) |
            Q(phone__icontains=search) |
            Q(email__icontains=search)
        )
    
    # Filter by type
    customer_type = request.GET.get('customer_type', '')
    if customer_type:
        customers = customers.filter(customer_type=customer_type)
    
    # Filter by status
    status = request.GET.get('status', '')
    if status == 'active':
        customers = customers.filter(is_active=True)
    elif status == 'inactive':
        customers = customers.filter(is_active=False)
    
    # Filter by credit (has outstanding)
    credit_filter = request.GET.get('credit_filter', '')
    if credit_filter == 'has_credit':
        # Get customers with outstanding balance > 0
        customer_list = []
        for c in customers:
            if c.get_outstanding_balance() > 0:
                customer_list.append(c.id)
        customers = customers.filter(id__in=customer_list)
    elif credit_filter == 'no_credit':
        customer_list = []
        for c in customers:
            if c.get_outstanding_balance() == 0:
                customer_list.append(c.id)
        customers = customers.filter(id__in=customer_list)
    
    # Annotate with calculated fields
    for customer in customers:
        customer.outstanding = customer.get_outstanding_balance()
        customer.total_sales = customer.get_total_sales()
    
    # Statistics
    total_customers = Customer.objects.count()
    active_customers = Customer.objects.filter(is_active=True).count()
    customers_with_credit = 0
    total_outstanding = 0
    
    for c in customers:
        if c.outstanding > 0:
            customers_with_credit += 1
        total_outstanding += c.outstanding
    
    context = {
        'customers': customers,
        'search': search,
        'selected_type': customer_type,
        'selected_status': status,
        'selected_credit_filter': credit_filter,
        'total_customers': total_customers,
        'active_customers': active_customers,
        'customers_with_credit': customers_with_credit,
        'total_outstanding': total_outstanding,
        'customer_types': Customer.CUSTOMER_TYPES,
    }
    return render(request, 'core/customer_list.html', context)


@login_required
@permission_required('manage_products')
def customer_add(request):
    """Add a new customer"""
    if request.method == 'POST':
        name = request.POST.get('name')
        code = request.POST.get('code', '')
        customer_type = request.POST.get('customer_type', 'RETAIL')
        phone = request.POST.get('phone', '')
        email = request.POST.get('email', '')
        address = request.POST.get('address', '')
        city = request.POST.get('city', '')
        tax_number = request.POST.get('tax_number', '')
        credit_limit = request.POST.get('credit_limit', '0')
        notes = request.POST.get('notes', '')
        is_active = request.POST.get('is_active') == 'on'
        
        if not name:
            messages.error(request, 'Customer name is required.')
            return render(request, 'core/customer_form.html', {
                'action': 'Add',
                'customer': None,
                'customer_types': Customer.CUSTOMER_TYPES,
            })
        
        # Check if code already exists (if provided)
        if code and Customer.objects.filter(code=code).exists():
            messages.error(request, f'Customer code "{code}" already exists.')
            return render(request, 'core/customer_form.html', {
                'action': 'Add',
                'customer': None,
                'customer_types': Customer.CUSTOMER_TYPES,
            })
        
        # Create customer
        customer = Customer.objects.create(
            name=name,
            code=code if code else '',
            customer_type=customer_type,
            phone=phone,
            email=email,
            address=address,
            city=city,
            tax_number=tax_number,
            credit_limit=credit_limit,
            notes=notes,
            is_active=is_active
        )
        
        messages.success(request, f'Customer "{customer.name}" added successfully! Code: {customer.code}')
        return redirect('core:customer_list')
    
    return render(request, 'core/customer_form.html', {
        'action': 'Add',
        'customer': None,
        'customer_types': Customer.CUSTOMER_TYPES,
    })


@login_required
@permission_required('manage_products')
def customer_edit(request, customer_id):
    """Edit an existing customer"""
    customer = get_object_or_404(Customer, id=customer_id)
    
    if request.method == 'POST':
        customer.name = request.POST.get('name')
        customer.code = request.POST.get('code')
        customer.customer_type = request.POST.get('customer_type')
        customer.phone = request.POST.get('phone', '')
        customer.email = request.POST.get('email', '')
        customer.address = request.POST.get('address', '')
        customer.city = request.POST.get('city', '')
        customer.tax_number = request.POST.get('tax_number', '')
        customer.credit_limit = request.POST.get('credit_limit', '0')
        customer.notes = request.POST.get('notes', '')
        customer.is_active = request.POST.get('is_active') == 'on'
        
        # Check if code is unique (excluding current customer)
        if Customer.objects.filter(code=customer.code).exclude(id=customer.id).exists():
            messages.error(request, f'Customer code "{customer.code}" already exists.')
            return render(request, 'core/customer_form.html', {
                'action': 'Edit',
                'customer': customer,
                'customer_types': Customer.CUSTOMER_TYPES,
            })
        
        customer.save()
        messages.success(request, f'Customer "{customer.name}" updated successfully!')
        return redirect('core:customer_list')
    
    return render(request, 'core/customer_form.html', {
        'action': 'Edit',
        'customer': customer,
        'customer_types': Customer.CUSTOMER_TYPES,
    })


@login_required
@permission_required('manage_products')
def customer_delete(request, customer_id):
    """Delete a customer (with confirmation)"""
    customer = get_object_or_404(Customer, id=customer_id)
    
    # Check if customer has sales
    if SalesBill.objects.filter(shop_code=customer.code).exists():
        messages.error(request, f'Cannot delete "{customer.name}" as it has sales records.')
        return redirect('core:customer_list')
    
    if request.method == 'POST':
        customer.delete()
        messages.success(request, f'Customer "{customer.name}" deleted successfully.')
        return redirect('core:customer_list')
    
    return render(request, 'core/customer_confirm_delete.html', {'customer': customer})


@login_required
@permission_required('manage_products')
def customer_toggle_status(request, customer_id):
    """Activate or deactivate a customer"""
    customer = get_object_or_404(Customer, id=customer_id)
    customer.is_active = not customer.is_active
    customer.save()
    status = 'activated' if customer.is_active else 'deactivated'
    messages.success(request, f'Customer "{customer.name}" has been {status}.')
    return redirect('core:customer_list')


@login_required
@permission_required('view_sales')
def customer_detail(request, customer_id):
    """View customer details with sales history"""
    customer = get_object_or_404(Customer, id=customer_id)
    
    # Get sales bills for this customer
    sales_bills = SalesBill.objects.filter(shop_code=customer.code).order_by('-date', '-created_at')
    
    # Get payment history
    payments = Payment.objects.filter(bill__shop_code=customer.code).select_related('bill')
    
    # Calculate totals
    total_sales = customer.get_total_sales()
    outstanding = customer.get_outstanding_balance()
    
    context = {
        'customer': customer,
        'sales_bills': sales_bills,
        'payments': payments,
        'total_sales': total_sales,
        'outstanding': outstanding,
        'available_credit': customer.get_available_credit(),
    }
    return render(request, 'core/customer_detail.html', context)


@login_required
def customer_search_api(request):
    query = request.GET.get('q', '').strip()
    
    # If query is too short, return empty list (don't show all customers)
    if len(query) < 2:
        return JsonResponse({'customers': []})
    
    # Filter customers by name, code, or phone (case-insensitive)
    customers = Customer.objects.filter(
        Q(name__icontains=query) |
        Q(code__icontains=query) |
        Q(phone__icontains=query)
    ).filter(is_active=True)[:20]  # Limit to 20 results
    
    data = [{
        'id': c.id,
        'code': c.code,
        'name': c.name,
        'phone': c.phone or '',
        'address': c.address or '',
        'city': c.city or '',
        'customer_type': c.get_customer_type_display(),
        'is_active': c.is_active,
        'total_sales': float(c.get_total_sales()),
        'outstanding': float(c.get_outstanding_balance()),
    } for c in customers]
    
    return JsonResponse({'customers': data})

@login_required
@permission_required('manage_customers')
def customer_check_duplicate(request):
    """Check if a customer with the same name or code already exists."""
    name = request.GET.get('name', '').strip()
    code = request.GET.get('code', '').strip()
    exclude_id = request.GET.get('exclude_id', '')
    
    if not name and not code:
        return JsonResponse({'exists': False})
    
    q = Q()
    if name:
        q |= Q(name__iexact=name)
    if code:
        q |= Q(code__iexact=code)
    
    customers = Customer.objects.filter(q)
    if exclude_id and exclude_id.isdigit():
        customers = customers.exclude(id=int(exclude_id))
    
    exists = customers.exists()
    duplicate = customers.first()
    
    return JsonResponse({
        'exists': exists,
        'duplicate': {
            'id': duplicate.id if duplicate else None,
            'name': duplicate.name if duplicate else None,
            'code': duplicate.code if duplicate else None,
        } if duplicate else None,
    })



def build_product_list_for_template(selected_vehicle=None):
    """Build product_list with prices for template rendering."""
    products = Product.objects.filter(is_active=True)
    
    vehicle_stock_dict = {}
    if selected_vehicle:
        try:
            vehicle = Vehicle.objects.get(id=int(selected_vehicle))
            for stock in VehicleStock.objects.filter(vehicle=vehicle):
                vehicle_stock_dict[stock.product_id] = stock.quantity
        except (ValueError, TypeError, Vehicle.DoesNotExist):
            pass
    
    product_list = []
    for product in products:
        try:
            selling_prices = product.get_selling_prices()
            price_options = [{
                'id': p.id,
                'amount': float(p.amount),
                'effective_date': p.effective_date.strftime('%Y-%m-%d'),
                'is_active': p.is_active
            } for p in selling_prices]
        except Exception:
            price_options = []
        
        product_list.append({
            'id': product.id,
            'name': product.name,
            'code': product.code,
            'selling_price': product.selling_price,
            'unit': product.unit,
            'vehicle_stock': vehicle_stock_dict.get(product.id, 0),
            'prices': price_options,
        })
    
    return product_list

@login_required
@permission_required('create_sales')
def create_sales_bill(request):
    MAX_ITEMS = 20
    
    # ===== VEHICLE & REP PERSISTENCE =====
    selected_vehicle = request.GET.get('vehicle')
    selected_rep = request.GET.get('rep')

    if not selected_vehicle:
        session_vehicle = request.session.get('last_vehicle_id')
        selected_vehicle = str(session_vehicle) if session_vehicle else ''
    if not selected_rep:
        session_rep = request.session.get('last_rep_id')
        selected_rep = str(session_rep) if session_rep else ''
    
    if request.method == 'POST':

        bill_date_str = request.POST.get('bill_date')
        if bill_date_str:
            try:
                bill_date_obj = datetime.strptime(bill_date_str, '%Y-%m-%d').date()
                if is_date_locked(bill_date_obj):
                    messages.error(request, f'❌ Cannot save! Data entry is locked for {bill_date_obj}.')
                    return redirect('/sales/')
            except ValueError:
                pass

        form = SalesBillForm(request.POST)
        
        if form.is_valid():
            try:
                with transaction.atomic():
                    bill = form.save(commit=False)
                    
                    subtotal = Decimal('0')
                    items_to_save = []
                    vehicle = bill.vehicle
                    
                    # ===== GET RETURN TYPE =====
                    is_return = request.POST.get('is_return') == 'true'
                    return_type = request.POST.get('return_type', 'NONE')
                    return_reason = request.POST.get('return_reason') or None
                    
                    # ===== GET CUSTOMER =====
                    customer_id = request.POST.get('customer')
                    customer_name = request.POST.get('shop_name', '').strip()
                    customer_code = request.POST.get('shop_code', '').strip()
                    
                    if customer_id and customer_id.isdigit():
                        try:
                            customer = Customer.objects.get(id=customer_id)
                            bill.shop_name = customer.name
                            bill.shop_code = customer.code
                        except Customer.DoesNotExist:
                            if customer_name:
                                bill.shop_name = customer_name
                                bill.shop_code = customer_code
                    else:
                        if customer_name:
                            bill.shop_name = customer_name
                        if customer_code:
                            bill.shop_code = customer_code
                        else:
                            bill.shop_code = ''

                    # ============================================================
                    # ✅ PASS 1: COLLECT AND VALIDATE ALL ITEMS FIRST
                    # ============================================================
                    validation_errors = []
                    parsed_items = []
                    
                    for i in range(1, MAX_ITEMS + 1):
                        product_id = request.POST.get(f'product_{i}')
                        quantity_str = request.POST.get(f'qty_{i}', '0')
                        rate_str = request.POST.get(f'rate_{i}', '0')
                        is_foc_str = request.POST.get(f'is_foc_{i}', 'false')
                        is_foc = is_foc_str.lower() == 'true'
                        
                        price_id = request.POST.get(f'price_id_{i}', '')
                        discount_type = request.POST.get(f'discount_type_{i}', '')
                        discount_value_str = request.POST.get(f'discount_value_{i}', '0')
                        
                        if not product_id or not quantity_str or quantity_str == '0':
                            continue
                        
                        try:
                            product = Product.objects.get(id=product_id)
                        except Product.DoesNotExist:
                            continue
                        
                        quantity = Decimal(quantity_str)
                        if quantity != quantity.to_integral_value():
                            messages.error(request, '❌ Quantity cannot contain decimals (e.g., 1.01). Please use whole numbers.')
                            return redirect('/sales/')
                        
                        rate = Decimal(rate_str)
                        
                        if price_id and price_id.isdigit():
                            try:
                                price = ProductPrice.objects.get(id=price_id, product=product)
                                rate = price.amount
                            except ProductPrice.DoesNotExist:
                                if not is_foc and rate == 0:
                                    rate = product.selling_price
                        else:
                            if not is_foc and rate == 0:
                                rate = product.selling_price
                        
                        discount_value = Decimal(discount_value_str) if discount_value_str else Decimal('0')
                        
                        line_total = quantity * rate
                        if discount_type == 'PERCENTAGE' and discount_value > 0:
                            line_total = line_total - (line_total * discount_value / 100)
                        elif discount_type == 'FIXED' and discount_value > 0:
                            line_total = line_total - discount_value
                            
                        if quantity > 0 and line_total < 0:
                            line_total = Decimal('0')
                            
                        discounted_rate = line_total / quantity if quantity != 0 else Decimal('0')
                        total = line_total
                        
                        # ✅ STOCK VALIDATION (No stock is modified here!)
                        if quantity > 0:
                            vehicle_stock = VehicleStock.objects.filter(vehicle=vehicle, product=product).first()
                            if not vehicle_stock:
                                validation_errors.append(f"❌ {product.name} is not loaded on {vehicle.vehicle_number}.")
                                continue
                            if vehicle_stock.quantity < quantity:
                                validation_errors.append(f"❌ Not enough stock on {vehicle.vehicle_number} for {product.name}. Available: {vehicle_stock.quantity}")
                                continue
                        
                        parsed_items.append({
                            'product': product,
                            'quantity': quantity,
                            'rate': rate,
                            'discounted_rate': discounted_rate,
                            'total': total,
                            'is_foc': is_foc,
                            'discount_type': discount_type if discount_value > 0 else None,
                            'discount_value': discount_value if discount_value > 0 else Decimal('0'),
                            'price_id': price_id if price_id else None,
                            'is_return': is_return and quantity < 0,
                            'return_type': return_type if is_return and quantity < 0 else 'NONE',
                            'return_reason': return_reason if is_return and quantity < 0 else None,
                        })
                    
                    # ✅ If validation failed, STOP HERE. No stock was changed.
                    if validation_errors:
                        for err in validation_errors:
                            messages.error(request, err)
                        return redirect('/sales/')
                    
                    if not parsed_items:
                        messages.error(request, '❌ No valid items were found in the bill.')
                        return redirect('/sales/')
                    
                    # ============================================================
                    # ✅ PASS 2: DEDUCT STOCK & SAVE ITEMS (Only runs if validation passed)
                    # ============================================================
                    for item in parsed_items:
                        product = item['product']
                        quantity = item['quantity']
                        
                        # Deduct stock
                        if quantity > 0:
                            vehicle_stock = VehicleStock.objects.filter(vehicle=vehicle, product=product).first()
                            vehicle_stock.quantity -= quantity
                            vehicle_stock.save()
                        elif quantity < 0:
                            abs_qty = abs(quantity)
                            if return_type == 'GOOD':
                                vehicle_stock, created = VehicleStock.objects.get_or_create(vehicle=vehicle, product=product)
                                vehicle_stock.quantity += abs_qty
                                vehicle_stock.save()
                        
                        subtotal += item['total']
                        items_to_save.append(item)
                    
                    # ===== CALCULATE BILL DISCOUNT =====
                    bill.subtotal = subtotal
                    bill_discount_type = request.POST.get('bill_discount_type', '')
                    bill_discount_value_str = request.POST.get('bill_discount_value', '0')
                    bill_discount_value = Decimal(bill_discount_value_str) if bill_discount_value_str else Decimal('0')
                    
                    if bill_discount_type == 'PERCENTAGE' and bill_discount_value > 0:
                        bill_discount_amount = (subtotal * bill_discount_value) / 100
                    elif bill_discount_type == 'FIXED' and bill_discount_value > 0:
                        bill_discount_amount = min(bill_discount_value, subtotal)
                    else:
                        bill_discount_amount = Decimal('0')
                    
                    bill.bill_discount_type = bill_discount_type if bill_discount_value > 0 else None
                    bill.bill_discount_value = bill_discount_value if bill_discount_value > 0 else Decimal('0')
                    bill.bill_discount_amount = bill_discount_amount
                    bill.net_total = subtotal - bill_discount_amount
                    
                    # ===== SET BILL STATUS & RETURN INFO =====
                    bill.status = request.POST.get('bill_status', 'DRAFT')
                    bill.is_return = is_return
                    bill.return_type = return_type
                    bill.return_reason = return_reason
                    
                    bill_date = request.POST.get('bill_date')
                    if bill_date:
                        try:
                            bill.date = datetime.strptime(bill_date, '%Y-%m-%d').date()
                        except ValueError:
                            bill.date = date.today()
                    else:
                        bill.date = date.today()
                        
                    bill.is_vat_bill = request.POST.get('is_vat_bill') == 'on'
                    
                    rep_id = request.POST.get('rep')
                    if rep_id and rep_id.isdigit():
                        try:
                            bill.rep = Employee.objects.get(id=rep_id, position='Rep')
                        except Employee.DoesNotExist:
                            pass
                    
                    user_invoice = request.POST.get('invoice_no', '').strip()
                    if not user_invoice:
                        messages.error(request, '❌ Invoice Number is required.')
                        return redirect('/sales/')
                    
                    if SalesBill.objects.filter(invoice_no=user_invoice).exists():
                        messages.error(request, f'❌ Invoice number "{user_invoice}" already exists.')
                        return redirect('/sales/')
                    
                    bill.invoice_no = user_invoice
                    bill.save()
                    
                    if bill.status == 'COMPLETED':
                        bill.completed_by = request.user
                        bill.completed_at = timezone.now()
                        bill.save()
                    
                    for item_data in items_to_save:
                        SalesItem.objects.create(
                            bill=bill,
                            product=item_data['product'],
                            quantity=item_data['quantity'],
                            rate=item_data['rate'],
                            discounted_rate=item_data['discounted_rate'],
                            total=item_data['total'],
                            is_foc=item_data['is_foc'],
                            discount_type=item_data['discount_type'],
                            discount_value=item_data['discount_value'],
                            is_return=item_data.get('is_return', False),
                            return_type=item_data.get('return_type', 'NONE'),
                            return_reason=item_data.get('return_reason', None),
                        )
                    
                    # ===== PAYMENT PROCESSING =====
                    payment_method = request.POST.get('payment_method', '')
                    cheque_amount = Decimal(request.POST.get('cheque_amount', '0') or '0')
                    cash_amount = Decimal(request.POST.get('cash_amount', '0') or '0')
                    credit_amount = Decimal(request.POST.get('credit_amount', '0') or '0')
                    online_amount = Decimal(request.POST.get('online_amount', '0') or '0')
                    
                    net_total = bill.net_total
                    total_paid = Decimal('0')

                    if payment_method == 'multi':
                        multi_amt1 = Decimal(request.POST.get('multi_amount1', '0') or '0')
                        multi_amt2 = Decimal(request.POST.get('multi_amount2', '0') or '0')
                        total_paid = multi_amt1 + multi_amt2
                    else:
                        total_paid = cash_amount + credit_amount + cheque_amount + online_amount

                    if net_total > 0 and abs(total_paid - net_total) > Decimal('0.01'):
                        messages.error(request, f'❌ Payment total ({total_paid}) does not match Bill Total ({net_total})!')
                        return redirect('/sales/')
                    
                    if payment_method == 'cheque' or cheque_amount > 0:
                        if cheque_amount > 0:
                            Payment.objects.create(bill=bill, type='Cheque', amount=cheque_amount, payment_date=bill.date)
                            cheque_no = request.POST.get('cheque_no', '')
                            cheque_date = request.POST.get('cheque_date', '')
                            bank_id = request.POST.get('cheque_bank', '')
                            if cheque_no and cheque_date and bank_id:
                                try:
                                    bank = Bank.objects.get(id=bank_id)
                                    Cheque.objects.create(
                                        cheque_no=cheque_no,
                                        bank=bank,
                                        cheque_date=cheque_date,
                                        date=bill.date,
                                        amount=cheque_amount, 
                                        customer_name=bill.shop_name or 'N/A',
                                        sales_bill=bill, 
                                        status='PENDING'
                                    )
                                except Bank.DoesNotExist:
                                    pass
                    elif payment_method == 'cash' and cash_amount > 0:
                        Payment.objects.create(bill=bill, type='Cash', amount=cash_amount, payment_date=bill.date)
                    elif payment_method == 'credit' and credit_amount > 0:
                        Payment.objects.create(bill=bill, type='Credit', amount=credit_amount, payment_date=bill.date)
                    elif payment_method == 'online' and online_amount > 0:
                        Payment.objects.create(bill=bill, type='Online', amount=online_amount, payment_date=bill.date)
                    elif payment_method == 'multi':
                        multi_type1 = request.POST.get('multi_type1', '')
                        multi_amount1 = Decimal(request.POST.get('multi_amount1', '0') or '0')
                        multi_type2 = request.POST.get('multi_type2', '')
                        multi_amount2 = Decimal(request.POST.get('multi_amount2', '0') or '0')

                        if multi_type1 and multi_type2 and multi_amount1 > 0 and multi_amount2 > 0:
                            Payment.objects.create(bill=bill, type=multi_type1, amount=multi_amount1, payment_date=bill.date)
                            if multi_type1 == 'Cheque':
                                try:
                                    bank = Bank.objects.get(id=request.POST.get('multi_cheque_bank_1', ''))
                                    Cheque.objects.create(
                                        cheque_no=request.POST.get('multi_cheque_no_1', ''), 
                                        bank=bank, 
                                        cheque_date=request.POST.get('multi_cheque_date_1', ''),
                                        date=bill.date, # 👈 ADD THIS
                                        amount=multi_amount1, 
                                        sales_bill=bill, 
                                        customer_name=(bill.shop_name or bill.shop_code or 'N/A'),
                                        status='PENDING'
                                    )
                                except Exception: pass
                                
                            Payment.objects.create(bill=bill, type=multi_type2, amount=multi_amount2, payment_date=bill.date)
                            if multi_type2 == 'Cheque':
                                try:
                                    bank = Bank.objects.get(id=request.POST.get('multi_cheque_bank_2', ''))
                                    Cheque.objects.create(
                                        cheque_no=request.POST.get('multi_cheque_no_2', ''), 
                                        bank=bank, 
                                        cheque_date=request.POST.get('multi_cheque_date_2', ''),
                                        date=bill.date, # 👈 ADD THIS
                                        amount=multi_amount2, 
                                        sales_bill=bill,
                                        customer_name=(bill.shop_name or bill.shop_code or 'N/A'), 
                                        status='PENDING'
                                    )
                                except Exception: pass

                    # SAVE TO SESSION =====
                    try:
                        if bill.vehicle: request.session['last_vehicle_id'] = int(bill.vehicle.id)
                        if bill.rep: request.session['last_rep_id'] = int(bill.rep.id)
                        request.session.modified = True
                    except: pass
                    
                    messages.success(request, f'✅ Bill {bill.invoice_no} saved successfully! Total: {bill.net_total}')
                    return redirect('/sales/')
            
            except Exception as e:
                import traceback
                logger.error(traceback.format_exc())
                messages.error(request, f'❌ Error saving bill: {str(e)}')
                return redirect('/sales/')
        
        else:
            messages.error(request, 'Please correct the errors in the form.')
            return redirect('/sales/')
    
    # ===== GET REQUEST =====
    form = SalesBillForm()
    products = Product.objects.filter(is_active=True)
    customers = Customer.objects.filter(is_active=True)
    vehicles = Vehicle.objects.filter(is_active=True)
    reps = Employee.objects.filter(position='Rep', is_active=True)
    banks = Bank.objects.filter(is_active=True)
    
    vehicle_stock_dict = {}
    if selected_vehicle:
        try:
            vehicle = Vehicle.objects.get(id=int(selected_vehicle))
            for stock in VehicleStock.objects.filter(vehicle=vehicle):
                vehicle_stock_dict[stock.product_id] = stock.quantity
        except Exception: pass
    
    product_list = []
    for product in products:
        selling_prices = product.get_selling_prices()
        price_options = [{'id': p.id, 'amount': float(p.amount), 'effective_date': p.effective_date.strftime('%Y-%m-%d'), 'is_active': p.is_active} for p in selling_prices]
        
        product_list.append({
            'id': product.id,
            'name': product.name,
            'code': product.code or '',
            'selling_price': product.selling_price or 0,
            'unit': product.unit or '',
            'vehicle_stock': vehicle_stock_dict.get(product.id, 0),
            'prices': price_options,
        })
    
    context = {
        'form': form,
        'products': product_list,
        'customers': customers,
        'vehicles': vehicles,
        'reps': reps,
        'banks': banks,
        'max_items': MAX_ITEMS,
        'today': date.today(),
        'random_invoice': request.GET.get('invoice_no', ''),
        'selected_vehicle': selected_vehicle,
        'selected_rep': selected_rep,
        'shop_name': request.GET.get('shop_name', ''),
        'shop_code': request.GET.get('shop_code', ''),
        'customer_id': request.GET.get('customer_id', ''),
        'cart_items': [],
        'return_mode': False,
        'duplicate_error': False,
    }
    return render(request, 'core/sales_bill.html', context)



@login_required
@permission_required('view_expenses')
def expense_list(request):
    """List all expenses with filters"""
    expenses = Expense.objects.all().order_by('-date', '-id')
    
    # Search
    search = request.GET.get('search', '')
    if search:
        expenses = expenses.filter(
            Q(category__icontains=search) |
            Q(note__icontains=search) |
            Q(invoice_no__icontains=search)
        )
    
    # Date filter
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        expenses = expenses.filter(date__gte=start_date)
    if end_date:
        expenses = expenses.filter(date__lte=end_date)
    
    # Category filter
    category = request.GET.get('category', '')
    if category:
        expenses = expenses.filter(category=category)
    
    # Vehicle filter
    vehicle_id = request.GET.get('vehicle', '')
    if vehicle_id and vehicle_id.isdigit():
        expenses = expenses.filter(vehicle_id=int(vehicle_id))
    
    # Employee filter
    employee_id = request.GET.get('employee', '')
    if employee_id and employee_id.isdigit():
        expenses = expenses.filter(employee_id=int(employee_id))
    
    # Status filter
    status = request.GET.get('status', '')
    if status:
        expenses = expenses.filter(status=status)
    
    # Payment method filter
    payment_method = request.GET.get('payment_method', '')
    if payment_method:
        expenses = expenses.filter(payment_method=payment_method)
    
    # ✅ Calculate totals with safe aggregation
    total_expenses = 0
    for exp in expenses:
        try:
            total_expenses += float(exp.amount)
        except:
            pass
    
    # Category-wise breakdown
    category_breakdown = []
    for exp in expenses:
        try:
            amount = float(exp.amount)
        except:
            amount = 0
        # Simple manual grouping
        found = False
        for item in category_breakdown:
            if item['category'] == exp.category:
                item['total'] += amount
                found = True
                break
        if not found:
            category_breakdown.append({
                'category': exp.category,
                'total': amount
            })
    category_breakdown.sort(key=lambda x: x['total'], reverse=True)
    
    # Status-wise breakdown
    status_breakdown = []
    for exp in expenses:
        try:
            amount = float(exp.amount)
        except:
            amount = 0
        found = False
        for item in status_breakdown:
            if item['status'] == exp.status:
                item['total'] += amount
                item['count'] += 1
                found = True
                break
        if not found:
            status_breakdown.append({
                'status': exp.status,
                'total': amount,
                'count': 1
            })
    
    # Vehicles list for filter
    vehicles = Vehicle.objects.filter(is_active=True)
    employees = Employee.objects.filter(is_active=True)
    
    context = {
        'expenses': expenses,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_category': category,
        'selected_vehicle': vehicle_id,
        'selected_employee': employee_id,
        'selected_status': status,
        'selected_payment_method': payment_method,
        'total_expenses': total_expenses,
        'category_breakdown': category_breakdown,
        'status_breakdown': status_breakdown,
        'vehicles': vehicles,
        'employees': employees,
        'categories': Expense.CATEGORY_CHOICES,
        'payment_methods': Expense.PAYMENT_METHODS,
        'status_choices': Expense.STATUS_CHOICES,
    }
    return render(request, 'core/expense_list.html', context)


@login_required
@permission_required('manage_expenses')
def expense_add(request):
    """Add a new expense"""
    vehicles = Vehicle.objects.filter(is_active=True)
    employees = Employee.objects.filter(is_active=True)
    
    if request.method == 'POST':

        bill_date_str = request.POST.get('date')
        if bill_date_str:
            try:
                bill_date_obj = datetime.strptime(bill_date_str, '%Y-%m-%d').date()
                if is_date_locked(bill_date_obj):
                    messages.error(request, f'❌ Cannot save! Data entry is locked for {bill_date_obj}.')
                    return redirect('/sales/')
            except ValueError:
                pass
        
        form = SalesBillForm(request.POST)

        # Get form data
        expense_date = request.POST.get('date')  # Renamed to expense_date
        category = request.POST.get('category')
        vehicle_id = request.POST.get('vehicle')
        employee_id = request.POST.get('employee')
        amount_str = request.POST.get('amount')
        payment_method = request.POST.get('payment_method', 'Cash')
        invoice_no = request.POST.get('invoice_no', '')
        note = request.POST.get('note', '')
        status = request.POST.get('status', 'PENDING')
        
        # Validation
        errors = []
        if not expense_date:
            errors.append('Please select a date.')
        if not category:
            errors.append('Please select a category.')
        if not amount_str:
            errors.append('Please enter an amount.')
        
        if errors:
            for error in errors:
                messages.error(request, error)
            return render(request, 'core/expense_form.html', {
                'action': 'Add',
                'expense': None,
                'vehicles': vehicles,
                'employees': employees,
                'categories': Expense.CATEGORY_CHOICES,
                'payment_methods': Expense.PAYMENT_METHODS,
                'status_choices': Expense.STATUS_CHOICES,
                'today': date.today(),
            })
        
        # Validate amount
        try:
            amount = Decimal(amount_str)
            if amount <= 0:
                messages.error(request, 'Amount must be greater than 0.')
                return render(request, 'core/expense_form.html', {
                    'action': 'Add',
                    'expense': None,
                    'vehicles': vehicles,
                    'employees': employees,
                    'categories': Expense.CATEGORY_CHOICES,
                    'payment_methods': Expense.PAYMENT_METHODS,
                    'status_choices': Expense.STATUS_CHOICES,
                    'today': date.today(),
                })
        except:
            messages.error(request, 'Please enter a valid amount.')
            return render(request, 'core/expense_form.html', {
                'action': 'Add',
                'expense': None,
                'vehicles': vehicles,
                'employees': employees,
                'categories': Expense.CATEGORY_CHOICES,
                'payment_methods': Expense.PAYMENT_METHODS,
                'status_choices': Expense.STATUS_CHOICES,
                'today': date.today(),
            })
        
        # Get vehicle and employee
        vehicle = None
        if vehicle_id and vehicle_id.isdigit():
            vehicle = get_object_or_404(Vehicle, id=vehicle_id)
        
        employee = None
        if employee_id and employee_id.isdigit():
            employee = get_object_or_404(Employee, id=employee_id)
        
        # Create expense
        expense = Expense.objects.create(
            date=expense_date,
            category=category,
            vehicle=vehicle,
            employee=employee,
            amount=amount,
            payment_method=payment_method,
            invoice_no=invoice_no,
            note=note,
            status=status,
        )
        
        messages.success(request, f'Expense added successfully!')
        return redirect('core:expense_list')
    
    # GET request
    return render(request, 'core/expense_form.html', {
        'action': 'Add',
        'expense': None,
        'vehicles': vehicles,
        'employees': employees,
        'categories': Expense.CATEGORY_CHOICES,
        'payment_methods': Expense.PAYMENT_METHODS,
        'status_choices': Expense.STATUS_CHOICES,
        'today': date.today(),
    })


@login_required
@permission_required('manage_expenses')
def expense_edit(request, expense_id):
    """Edit an existing expense"""
    expense = get_object_or_404(Expense, id=expense_id)
    vehicles = Vehicle.objects.filter(is_active=True)
    employees = Employee.objects.filter(is_active=True)
    
    if request.method == 'POST':
        expense_date = request.POST.get('date')
        category = request.POST.get('category')
        vehicle_id = request.POST.get('vehicle')
        employee_id = request.POST.get('employee')
        amount_str = request.POST.get('amount')
        payment_method = request.POST.get('payment_method', 'Cash')
        invoice_no = request.POST.get('invoice_no', '')
        note = request.POST.get('note', '')
        status = request.POST.get('status', 'PENDING')
        
        # Validation
        errors = []
        if not expense_date:
            errors.append('Please select a date.')
        if not category:
            errors.append('Please select a category.')
        if not amount_str:
            errors.append('Please enter an amount.')
        
        if errors:
            for error in errors:
                messages.error(request, error)
            return render(request, 'core/expense_form.html', {
                'action': 'Edit',
                'expense': expense,
                'vehicles': vehicles,
                'employees': employees,
                'categories': Expense.CATEGORY_CHOICES,
                'payment_methods': Expense.PAYMENT_METHODS,
                'status_choices': Expense.STATUS_CHOICES,
                'today': date.today(),
            })
        
        # Validate amount
        try:
            amount = Decimal(amount_str)
            if amount <= 0:
                messages.error(request, 'Amount must be greater than 0.')
                return render(request, 'core/expense_form.html', {
                    'action': 'Edit',
                    'expense': expense,
                    'vehicles': vehicles,
                    'employees': employees,
                    'categories': Expense.CATEGORY_CHOICES,
                    'payment_methods': Expense.PAYMENT_METHODS,
                    'status_choices': Expense.STATUS_CHOICES,
                    'today': date.today(),
                })
        except:
            messages.error(request, 'Please enter a valid amount.')
            return render(request, 'core/expense_form.html', {
                'action': 'Edit',
                'expense': expense,
                'vehicles': vehicles,
                'employees': employees,
                'categories': Expense.CATEGORY_CHOICES,
                'payment_methods': Expense.PAYMENT_METHODS,
                'status_choices': Expense.STATUS_CHOICES,
                'today': date.today(),
            })
        
        # Get vehicle and employee
        vehicle = None
        if vehicle_id and vehicle_id.isdigit():
            vehicle = get_object_or_404(Vehicle, id=vehicle_id)
        
        employee = None
        if employee_id and employee_id.isdigit():
            employee = get_object_or_404(Employee, id=employee_id)
        
        # Update expense
        expense.date = expense_date
        expense.category = category
        expense.vehicle = vehicle
        expense.employee = employee
        expense.amount = amount
        expense.payment_method = payment_method
        expense.invoice_no = invoice_no
        expense.note = note
        expense.status = status
        expense.save()
        
        messages.success(request, f'Expense updated successfully!')
        return redirect('core:expense_list')
    
    # GET request
    return render(request, 'core/expense_form.html', {
        'action': 'Edit',
        'expense': expense,
        'vehicles': vehicles,
        'employees': employees,
        'categories': Expense.CATEGORY_CHOICES,
        'payment_methods': Expense.PAYMENT_METHODS,
        'status_choices': Expense.STATUS_CHOICES,
        'today': date.today(),
    })


@login_required
@permission_required('manage_expenses')
def expense_detail(request, expense_id):
    """View expense details"""
    expense = get_object_or_404(Expense, id=expense_id)
    return render(request, 'core/expense_detail.html', {'expense': expense})


@login_required
@permission_required('manage_expenses')
def expense_delete(request, expense_id):
    """Delete an expense (with confirmation)"""
    expense = get_object_or_404(Expense, id=expense_id)
    if request.method == 'POST':
        expense.delete()
        messages.success(request, 'Expense deleted successfully.')
        return redirect('core:expense_list')
    return render(request, 'core/expense_confirm_delete.html', {'expense': expense})


@login_required
@permission_required('manage_expenses')
def expense_approve(request, expense_id):
    """Approve an expense"""
    expense = get_object_or_404(Expense, id=expense_id)
    if expense.status != 'PENDING':
        messages.error(request, 'Only pending expenses can be approved.')
        return redirect('core:expense_list')
    
    expense.status = 'APPROVED'
    expense.approved_by = request.user
    expense.approved_at = timezone.now()
    expense.save()
    messages.success(request, f'Expense #{expense.id} approved successfully!')
    return redirect('core:expense_list')


@login_required
@permission_required('manage_expenses')
def expense_pay(request, expense_id):
    """Mark expense as paid"""
    expense = get_object_or_404(Expense, id=expense_id)
    if expense.status not in ['APPROVED', 'PENDING']:
        messages.error(request, 'Only approved or pending expenses can be marked as paid.')
        return redirect('core:expense_list')
    
    expense.status = 'PAID'
    expense.paid_at = timezone.now()
    expense.save()
    messages.success(request, f'Expense #{expense.id} marked as paid!')
    return redirect('core:expense_list')


@login_required
@permission_required('manage_expenses')
def expense_reject(request, expense_id):
    """Reject an expense with reason"""
    expense = get_object_or_404(Expense, id=expense_id)
    if expense.status != 'PENDING':
        messages.error(request, 'Only pending expenses can be rejected.')
        return redirect('core:expense_list')
    
    if request.method == 'POST':
        reason = request.POST.get('reason', '')
        if not reason:
            messages.error(request, 'Please provide a rejection reason.')
            return render(request, 'core/expense_reject.html', {'expense': expense})
        
        expense.status = 'REJECTED'
        expense.rejected_reason = reason
        expense.save()
        messages.warning(request, f'Expense #{expense.id} rejected.')
        return redirect('core:expense_list')
    
    return render(request, 'core/expense_reject.html', {'expense': expense})


@login_required
def expense_summary_api(request):
    """API endpoint for dashboard expense summary"""
    today = date.today()
    start_of_month = date(today.year, today.month, 1)
    
    today_expenses = Expense.objects.filter(date=today).aggregate(total=Sum('amount'))['total'] or 0
    month_expenses = Expense.objects.filter(date__gte=start_of_month, date__lte=today).aggregate(total=Sum('amount'))['total'] or 0
    
    return JsonResponse({
        'today_expense': today_expenses,
        'month_expense': month_expenses,
    })


@login_required
@permission_required('view_vehicles')
def vehicle_list(request):
    """List all vehicles with filters"""
    vehicles = Vehicle.objects.all()
    
    # Search
    search = request.GET.get('search', '')
    if search:
        vehicles = vehicles.filter(
            Q(vehicle_number__icontains=search) |
            Q(driver_name__icontains=search) |
            Q(registration_number__icontains=search)
        )
    
    # Filter by type
    vehicle_type = request.GET.get('vehicle_type', '')
    if vehicle_type:
        vehicles = vehicles.filter(vehicle_type=vehicle_type)
    
    # Filter by status
    status = request.GET.get('status', '')
    if status:
        vehicles = vehicles.filter(status=status)
    
    # Filter by fuel type
    fuel_type = request.GET.get('fuel_type', '')
    if fuel_type:
        vehicles = vehicles.filter(fuel_type=fuel_type)
    
    # Statistics
    total_vehicles = vehicles.count()
    active_vehicles = vehicles.filter(status='ACTIVE').count()
    maintenance_vehicles = vehicles.filter(status='MAINTENANCE').count()
    
    # Expiry alerts
    from datetime import date, timedelta
    today = date.today()
    insurance_expiring = vehicles.filter(
        insurance_expiry__gte=today,
        insurance_expiry__lte=today + timedelta(days=30)
    ).count()
    registration_expiring = vehicles.filter(
        registration_expiry__gte=today,
        registration_expiry__lte=today + timedelta(days=30)
    ).count()
    
    context = {
        'vehicles': vehicles,
        'search': search,
        'selected_type': vehicle_type,
        'selected_status': status,
        'selected_fuel': fuel_type,
        'total_vehicles': total_vehicles,
        'active_vehicles': active_vehicles,
        'maintenance_vehicles': maintenance_vehicles,
        'insurance_expiring': insurance_expiring,
        'registration_expiring': registration_expiring,
        'vehicle_types': Vehicle.VEHICLE_TYPES,
        'fuel_types': Vehicle.FUEL_TYPES,
        'status_choices': Vehicle.STATUS_CHOICES,
    }
    return render(request, 'core/vehicle_list.html', context)


@login_required
@permission_required('manage_vehicles')
def vehicle_add(request):
    """Add a new vehicle"""
    if request.method == 'POST':
        vehicle_number = request.POST.get('vehicle_number')
        vehicle_type = request.POST.get('vehicle_type')
        driver_name = request.POST.get('driver_name')
        status = request.POST.get('status', 'ACTIVE')
        registration_number = request.POST.get('registration_number', '')
        registration_expiry = request.POST.get('registration_expiry') or None
        insurance_expiry = request.POST.get('insurance_expiry') or None
        last_service_date = request.POST.get('last_service_date') or None
        mileage = request.POST.get('mileage') or None
        fuel_type = request.POST.get('fuel_type', 'Diesel')
        capacity = request.POST.get('capacity') or None
        notes = request.POST.get('notes', '')
        purchase_date = request.POST.get('purchase_date') or None
        purchase_price = request.POST.get('purchase_price') or None
        current_value = request.POST.get('current_value') or None
        is_active = request.POST.get('is_active') == 'on'
        
        if not vehicle_number or not driver_name:
            messages.error(request, 'Vehicle Number and Driver Name are required.')
            return render(request, 'core/vehicle_form.html', {
                'action': 'Add',
                'vehicle': None,
                'vehicle_types': Vehicle.VEHICLE_TYPES,
                'fuel_types': Vehicle.FUEL_TYPES,
                'status_choices': Vehicle.STATUS_CHOICES,
            })
        
        if Vehicle.objects.filter(vehicle_number=vehicle_number).exists():
            messages.error(request, f'Vehicle "{vehicle_number}" already exists.')
            return render(request, 'core/vehicle_form.html', {
                'action': 'Add',
                'vehicle': None,
                'vehicle_types': Vehicle.VEHICLE_TYPES,
                'fuel_types': Vehicle.FUEL_TYPES,
                'status_choices': Vehicle.STATUS_CHOICES,
            })
        
        vehicle = Vehicle.objects.create(
            vehicle_number=vehicle_number,
            vehicle_type=vehicle_type,
            driver_name=driver_name,
            status=status,
            registration_number=registration_number,
            registration_expiry=registration_expiry,
            insurance_expiry=insurance_expiry,
            last_service_date=last_service_date,
            mileage=mileage,
            fuel_type=fuel_type,
            capacity=capacity,
            notes=notes,
            purchase_date=purchase_date,
            purchase_price=purchase_price,
            current_value=current_value,
            is_active=is_active,
        )
        
        messages.success(request, f'Vehicle "{vehicle.vehicle_number}" added successfully!')
        return redirect('core:vehicle_list')
    
    return render(request, 'core/vehicle_form.html', {
        'action': 'Add',
        'vehicle': None,
        'vehicle_types': Vehicle.VEHICLE_TYPES,
        'fuel_types': Vehicle.FUEL_TYPES,
        'status_choices': Vehicle.STATUS_CHOICES,
    })


@login_required
@permission_required('manage_vehicles')
def vehicle_edit(request, vehicle_id):
    """Edit an existing vehicle"""
    vehicle = get_object_or_404(Vehicle, id=vehicle_id)
    
    if request.method == 'POST':
        vehicle.vehicle_number = request.POST.get('vehicle_number')
        vehicle.vehicle_type = request.POST.get('vehicle_type')
        vehicle.driver_name = request.POST.get('driver_name')
        vehicle.status = request.POST.get('status', 'ACTIVE')
        vehicle.registration_number = request.POST.get('registration_number', '')
        vehicle.registration_expiry = request.POST.get('registration_expiry') or None
        vehicle.insurance_expiry = request.POST.get('insurance_expiry') or None
        vehicle.last_service_date = request.POST.get('last_service_date') or None
        vehicle.mileage = request.POST.get('mileage') or None
        vehicle.fuel_type = request.POST.get('fuel_type', 'Diesel')
        vehicle.capacity = request.POST.get('capacity') or None
        vehicle.notes = request.POST.get('notes', '')
        vehicle.purchase_date = request.POST.get('purchase_date') or None
        vehicle.purchase_price = request.POST.get('purchase_price') or None
        vehicle.current_value = request.POST.get('current_value') or None
        vehicle.is_active = request.POST.get('is_active') == 'on'
        
        # Check if vehicle number is unique (excluding current)
        if Vehicle.objects.filter(vehicle_number=vehicle.vehicle_number).exclude(id=vehicle.id).exists():
            messages.error(request, f'Vehicle "{vehicle.vehicle_number}" already exists.')
            return render(request, 'core/vehicle_form.html', {
                'action': 'Edit',
                'vehicle': vehicle,
                'vehicle_types': Vehicle.VEHICLE_TYPES,
                'fuel_types': Vehicle.FUEL_TYPES,
                'status_choices': Vehicle.STATUS_CHOICES,
            })
        
        vehicle.save()
        messages.success(request, f'Vehicle "{vehicle.vehicle_number}" updated successfully!')
        return redirect('core:vehicle_list')
    
    return render(request, 'core/vehicle_form.html', {
        'action': 'Edit',
        'vehicle': vehicle,
        'vehicle_types': Vehicle.VEHICLE_TYPES,
        'fuel_types': Vehicle.FUEL_TYPES,
        'status_choices': Vehicle.STATUS_CHOICES,
    })


@login_required
@permission_required('view_vehicles')
def vehicle_detail(request, vehicle_id):
    """View vehicle details with related data"""
    vehicle = get_object_or_404(Vehicle, id=vehicle_id)
    
    # Get expenses
    expenses = Expense.objects.filter(vehicle=vehicle).order_by('-date')
    
    # Get sales
    sales = SalesBill.objects.filter(vehicle=vehicle).order_by('-date')
    
    # Get loads (VehicleStock)
    loads = VehicleStock.objects.filter(vehicle=vehicle).select_related('product')
    
    # Statistics
    total_expenses = vehicle.get_total_expenses()
    total_sales = vehicle.get_total_sales()
    net_performance = vehicle.get_net_performance()
    
    context = {
        'vehicle': vehicle,
        'expenses': expenses,
        'sales': sales,
        'loads': loads,
        'total_expenses': total_expenses,
        'total_sales': total_sales,
        'net_performance': net_performance,
        'expense_count': expenses.count(),
        'sale_count': sales.count(),
    }
    return render(request, 'core/vehicle_detail.html', context)


@login_required
@permission_required('manage_vehicles')
def vehicle_toggle_status(request, vehicle_id):
    """Activate or deactivate a vehicle"""
    vehicle = get_object_or_404(Vehicle, id=vehicle_id)
    vehicle.is_active = not vehicle.is_active
    vehicle.status = 'ACTIVE' if vehicle.is_active else 'INACTIVE'
    vehicle.save()
    status = 'activated' if vehicle.is_active else 'deactivated'
    messages.success(request, f'Vehicle "{vehicle.vehicle_number}" has been {status}.')
    return redirect('core:vehicle_list')


@login_required
@permission_required('manage_vehicles')
def vehicle_delete(request, vehicle_id):
    """Delete a vehicle (with confirmation)"""
    vehicle = get_object_or_404(Vehicle, id=vehicle_id)
    
    # Check if vehicle has related records
    has_expenses = Expense.objects.filter(vehicle=vehicle).exists()
    has_sales = SalesBill.objects.filter(vehicle=vehicle).exists()
    has_stock = VehicleStock.objects.filter(vehicle=vehicle).exists()
    
    if has_expenses or has_sales or has_stock:
        messages.error(request, f'Cannot delete "{vehicle.vehicle_number}" as it has related records.')
        return redirect('core:vehicle_list')
    
    if request.method == 'POST':
        vehicle.delete()
        messages.success(request, f'Vehicle "{vehicle.vehicle_number}" deleted successfully.')
        return redirect('core:vehicle_list')
    
    return render(request, 'core/vehicle_confirm_delete.html', {'vehicle': vehicle})


@login_required
@permission_required('view_stock')
def transfer_create(request):
    """Create a new stock transfer between vehicles"""
    vehicles = Vehicle.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    
    if request.method == 'POST':
        source_id = request.POST.get('source_vehicle')
        dest_id = request.POST.get('destination_vehicle')
        product_id = request.POST.get('product')
        quantity = request.POST.get('quantity')
        reason = request.POST.get('reason', 'STOCK_BALANCE')
        notes = request.POST.get('notes', '')

        date_str = request.POST.get('date')
        if date_str:
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                date_obj = date.today()
        else:
            date_obj = date.today()
        
        if not source_id or not dest_id or not product_id or not quantity:
            messages.error(request, 'Please fill in all required fields.')
            return render(request, 'core/transfer_create.html', {
                'vehicles': vehicles,
                'products': products,
                'reasons': StockTransfer.REASON_CHOICES,
            })
        
        if source_id == dest_id:
            messages.error(request, 'Source and destination vehicles cannot be the same.')
            return render(request, 'core/transfer_create.html', {
                'vehicles': vehicles,
                'products': products,
                'reasons': StockTransfer.REASON_CHOICES,
            })
        
        source = get_object_or_404(Vehicle, id=source_id)
        dest = get_object_or_404(Vehicle, id=dest_id)
        product = get_object_or_404(Product, id=product_id)
        quantity = Decimal(quantity)
        
        if quantity <= 0:
            messages.error(request, 'Quantity must be greater than zero.')
            return render(request, 'core/transfer_create.html', {
                'vehicles': vehicles,
                'products': products,
                'reasons': StockTransfer.REASON_CHOICES,
            })
        
        # Check if source vehicle has enough stock
        source_stock = VehicleStock.objects.filter(vehicle=source, product=product).first()
        if not source_stock or source_stock.quantity < quantity:
            messages.error(request, f'Source vehicle does not have enough {product.name}. Available: {source_stock.quantity if source_stock else 0}')
            return render(request, 'core/transfer_create.html', {
                'vehicles': vehicles,
                'products': products,
                'reasons': StockTransfer.REASON_CHOICES,
            })
        
        with transaction.atomic():
            # Deduct from source
            source_stock.quantity -= quantity
            source_stock.save()
            
            # Add to destination
            dest_stock, created = VehicleStock.objects.get_or_create(
                vehicle=dest,
                product=product
            )
            dest_stock.quantity += quantity
            dest_stock.save()
            
            # Create transfer record
            transfer = StockTransfer.objects.create(
                source_vehicle=source,
                destination_vehicle=dest,
                product=product,
                quantity=quantity,
                transferred_by=request.user,
                date=date_obj,
                reason=reason,
                notes=notes,
            )
        
        messages.success(request, f'Successfully transferred {quantity} {product.unit} of {product.name} from {source.vehicle_number} to {dest.vehicle_number}.')
        return redirect('core:transfer_list')
    
    return render(request, 'core/transfer_create.html', {
        'vehicles': vehicles,
        'products': products,
        'reasons': StockTransfer.REASON_CHOICES,
    })


@login_required
@permission_required('view_transfers')
def transfer_list(request):
    """List all transfers with filters"""
    transfers = StockTransfer.objects.all().select_related('source_vehicle', 'destination_vehicle', 'product', 'transferred_by')
    
    search = request.GET.get('search', '')
    if search:
        transfers = transfers.filter(
            Q(source_vehicle__vehicle_number__icontains=search) |
            Q(destination_vehicle__vehicle_number__icontains=search) |
            Q(product__name__icontains=search)
        )
    
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        transfers = transfers.filter(transfer_date__date__gte=start_date)
    if end_date:
        transfers = transfers.filter(transfer_date__date__lte=end_date)
    
    source_id = request.GET.get('source_vehicle', '')
    if source_id and source_id.isdigit():
        transfers = transfers.filter(source_vehicle_id=int(source_id))
    
    dest_id = request.GET.get('destination_vehicle', '')
    if dest_id and dest_id.isdigit():
        transfers = transfers.filter(destination_vehicle_id=int(dest_id))
    
    vehicles = Vehicle.objects.filter(is_active=True)
    
    context = {
        'transfers': transfers,
        'vehicles': vehicles,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_source': source_id,
        'selected_dest': dest_id,
        'total_transfers': transfers.count(),
    }
    return render(request, 'core/transfer_list.html', context)


@login_required
@permission_required('view_transfers')
def transfer_detail(request, transfer_id):
    transfer = get_object_or_404(StockTransfer, id=transfer_id)
    return render(request, 'core/transfer_detail.html', {'transfer': transfer})


@login_required
@permission_required('manage_transfers')
def transfer_delete(request, transfer_id):
    transfer = get_object_or_404(StockTransfer, id=transfer_id)
    # Allow deletion only within 1 hour? Or let admin decide.
    if request.method == 'POST':
        transfer.delete()
        messages.success(request, 'Transfer record deleted.')
        return redirect('core:transfer_list')
    return render(request, 'core/transfer_confirm_delete.html', {'transfer': transfer})


@login_required
@permission_required('view_vehicles')
def vehicle_stock(request):
    """View current stock on all vehicles"""
    vehicles = Vehicle.objects.filter(is_active=True)
    stock_data = []
    
    for vehicle in vehicles:
        stocks = VehicleStock.objects.filter(vehicle=vehicle).select_related('product')
        total_items = stocks.aggregate(total=Sum('quantity'))['total'] or 0
        stock_data.append({
            'vehicle': vehicle,
            'stocks': stocks,
            'total_items': total_items,
        })
    
    context = {
        'stock_data': stock_data,
    }
    return render(request, 'core/vehicle_stock.html', context)


@login_required
@permission_required('view_sales')
def sales_print(request, bill_id):
    """Print a sales bill as a printable invoice"""
    bill = get_object_or_404(SalesBill, id=bill_id)
    items = bill.items.all().select_related('product')
    payments = bill.payments.all()
    
    # Determine status
    if payments.exists():
        payment_types = [p.type for p in payments]
        if 'Credit' in payment_types and 'Cash' not in payment_types and 'Cheque' not in payment_types:
            status = 'CREDIT'
        elif 'Cash' in payment_types or 'Cheque' in payment_types:
            status = 'COMPLETE'
        else:
            status = 'PENDING'
    else:
        status = 'PENDING'
    
    context = {
        'bill': bill,
        'items': items,
        'payments': payments,
        'status': status,
    }
    return render(request, 'core/sales_print.html', context)


@login_required
@admin_only
@permission_required('delete_sales')
def sales_delete(request, bill_id):
    """Delete a sales bill and restore stock to vehicle"""
    bill = get_object_or_404(SalesBill, id=bill_id)
    invoice_no = bill.invoice_no
    vehicle = bill.vehicle
    
    with transaction.atomic():
        # 1. Restore stock to vehicle (for all items)
        for item in bill.items.all():
            try:
                vehicle_stock = VehicleStock.objects.get(vehicle=vehicle, product=item.product)
                vehicle_stock.quantity += abs(item.quantity)  # Always add back (even for returns)
                vehicle_stock.save()
            except VehicleStock.DoesNotExist:
                # If stock record doesn't exist, create it
                VehicleStock.objects.create(
                    vehicle=vehicle,
                    product=item.product,
                    quantity=abs(item.quantity)
                )
        
        # 2. Delete cheque records linked to this bill
        Cheque.objects.filter(sales_bill=bill).delete()
        
        # 3. Delete online payment records
        OnlinePayment.objects.filter(bill=bill).delete()
        
        # 4. Delete multi payment records
        MultiPayment.objects.filter(bill=bill).delete()
        
        # 5. Delete payments
        bill.payments.all().delete()
        
        # 6. Delete items
        bill.items.all().delete()
        
        # 7. Delete the bill
        bill.delete()
    
    messages.success(request, f'✅ Bill {invoice_no} deleted successfully! Stock restored to {vehicle.vehicle_number}.')
    return redirect('core:sales_list')


@login_required
def api_vehicle_stock(request):
    vehicle_id = request.GET.get('vehicle')
    if not vehicle_id or not vehicle_id.isdigit():
        return JsonResponse({'stocks': {}})
    try:
        vehicle = Vehicle.objects.get(id=vehicle_id)
        stocks = VehicleStock.objects.filter(vehicle=vehicle).values('product_id', 'quantity')
        stock_dict = {str(s['product_id']): float(s['quantity']) for s in stocks}
        return JsonResponse({'stocks': stock_dict})
    except Vehicle.DoesNotExist:
        return JsonResponse({'stocks': {}})
        

@login_required
@permission_required('create_sales')
def session_check(request):
    """Check if there's an open session for the user or vehicle"""
    vehicle_id = request.GET.get('vehicle')
    rep_id = request.GET.get('rep')
    
    response = {
        'has_open_session': False,
        'session': None,
        'conflict': None,
        'is_active_session': False,
    }
    
    # Check if there's an open session for this rep
    if rep_id and rep_id.isdigit():
        existing_session = DailySession.objects.filter(
            rep_id=int(rep_id),
            status='OPEN'
        ).first()
        if existing_session:
            response['has_open_session'] = True
            response['session'] = {
                'id': existing_session.id,
                'session_id': existing_session.session_id,
                'vehicle': existing_session.vehicle.vehicle_number,
                'rep': existing_session.rep.name,
                'started_at': existing_session.started_at.strftime('%Y-%m-%d %H:%M'),
                'total_bills': existing_session.total_bills,
            }
            response['conflict'] = f"Rep {existing_session.rep.name} already has an open session."
            return JsonResponse(response)
    
    # Check if there's an open session for this vehicle
    if vehicle_id and vehicle_id.isdigit():
        existing_session = DailySession.objects.filter(
            vehicle_id=int(vehicle_id),
            status='OPEN'
        ).first()
        if existing_session:
            response['has_open_session'] = True
            response['session'] = {
                'id': existing_session.id,
                'session_id': existing_session.session_id,
                'vehicle': existing_session.vehicle.vehicle_number,
                'rep': existing_session.rep.name,
                'started_at': existing_session.started_at.strftime('%Y-%m-%d %H:%M'),
                'total_bills': existing_session.total_bills,
            }
            response['conflict'] = f"Vehicle {existing_session.vehicle.vehicle_number} is already in use."
            return JsonResponse(response)
    
    return JsonResponse(response)


@login_required
@permission_required('create_sales')
def session_start(request):
    """Start a new daily session"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid request method.'})
    
    vehicle_id = request.POST.get('vehicle')
    rep_id = request.POST.get('rep')
    
    if not vehicle_id or not rep_id:
        return JsonResponse({'success': False, 'error': 'Vehicle and Rep are required.'})
    
    # Check for conflicts
    existing_session = DailySession.objects.filter(
        rep_id=rep_id,
        status='OPEN'
    ).first()
    if existing_session:
        return JsonResponse({
            'success': False, 
            'error': f"Rep {existing_session.rep.name} already has an open session.",
            'session_id': existing_session.session_id
        })
    
    existing_session = DailySession.objects.filter(
        vehicle_id=vehicle_id,
        status='OPEN'
    ).first()
    if existing_session:
        return JsonResponse({
            'success': False, 
            'error': f"Vehicle {existing_session.vehicle.vehicle_number} is already in use.",
            'session_id': existing_session.session_id
        })
    
    # Create session
    vehicle = get_object_or_404(Vehicle, id=vehicle_id)
    rep = get_object_or_404(Employee, id=rep_id)
    
    session = DailySession.objects.create(
        vehicle=vehicle,
        rep=rep,
        status='OPEN',
        started_by=request.user,
    )
    
    return JsonResponse({
        'success': True,
        'session_id': session.session_id,
        'session_id_display': session.session_id,
    })


@login_required
@permission_required('create_sales')
def session_summary(request):
    """Generate daily session summary report"""
    session_id = request.GET.get('session_id')
    if not session_id:
        messages.error(request, 'No session specified.')
        return redirect('core:sales')
    
    session = get_object_or_404(DailySession, id=session_id)
    
    # Only allow if status is OPEN or PENDING
    if session.status == 'COMPLETED':
        messages.warning(request, f'Session {session.session_id} is already completed.')
        return redirect('core:sales')
    
    # Get all pending items
    pending_bills = session.get_pending_bills().select_related('vehicle', 'rep')
    pending_expenses = session.get_pending_expenses().select_related('vehicle', 'employee')
    
    # Get completed bills (for reference)
    completed_bills = session.get_completed_bills()
    
    # Calculate totals
    total_sales = pending_bills.aggregate(total=Sum('net_total'))['total'] or 0
    total_foc = pending_bills.aggregate(total=Sum('foc_value'))['total'] or 0
    total_expenses = pending_expenses.aggregate(total=Sum('amount'))['total'] or 0
    net_collection = total_sales - total_expenses
    
    context = {
        'session': session,
        'pending_bills': pending_bills,
        'pending_expenses': pending_expenses,
        'completed_bills': completed_bills,
        'total_sales': total_sales,
        'total_foc': total_foc,
        'total_expenses': total_expenses,
        'net_collection': net_collection,
        'bill_count': pending_bills.count(),
        'expense_count': pending_expenses.count(),
        'today': date.today(),
    }
    return render(request, 'core/session_summary.html', context)


@login_required
@permission_required('create_sales')
def session_complete(request):
    if request.method != 'POST':
        messages.error(request, 'Invalid request method.')
        return redirect('core:sales')
    
    session_id = request.POST.get('session_id')
    if not session_id:
        messages.error(request, 'No session specified.')
        return redirect('core:sales')
    
    try:
        session = DailySession.objects.get(id=session_id)
    except DailySession.DoesNotExist:
        messages.error(request, f'Session not found (ID: {session_id}).')
        return redirect('core:sales')
    
    if session.status == 'COMPLETED':
        messages.warning(request, f'Session {session.session_id} is already completed.')
        return redirect('core:sales')
    
    if session.status == 'CANCELLED':
        messages.error(request, f'Session {session.session_id} has been cancelled.')
        return redirect('core:sales')
    
    try:
        with transaction.atomic():
            # 1. Complete all pending bills
            pending_bills = session.get_pending_bills()
            bill_count = pending_bills.count()
            for bill in pending_bills:
                bill.status = 'COMPLETED'
                bill.completed_by = request.user
                bill.completed_at = timezone.now()
                bill.save()
                print(f"✅ Bill {bill.invoice_no} completed.")  # Debug
            
            # 2. Mark all pending expenses as PAID
            pending_expenses = session.get_pending_expenses()
            expense_count = pending_expenses.count()
            for expense in pending_expenses:
                expense.status = 'PAID'
                expense.paid_at = timezone.now()
                expense.save()
                print(f"✅ Expense {expense.id} paid.")  # Debug
            
            # 3. Update session
            session.status = 'COMPLETED'
            session.completed_at = timezone.now()
            session.completed_by = request.user
            session.update_summary()
            session.save()
            print(f"✅ Session {session.session_id} completed.")  # Debug
        
        messages.success(
            request, 
            f'✅ Session {session.session_id} completed! '
            f'{bill_count} bills and {expense_count} expenses finalized.'
        )
    except Exception as e:
        messages.error(request, f'❌ Error completing session: {str(e)}')
        print(f"❌ Error: {e}")  # Debug
        return redirect('core:sales')
    
    return redirect('core:sales')


@login_required
@permission_required('pay_now')
def pay_credit_bill(request):
    if request.method != 'POST':
        return redirect('/credit-list/')

    try:
        bill_id = request.POST.get('bill_id', '').strip()
        payment_date_str = request.POST.get('payment_date', '').strip()
        payment_method = request.POST.get('payment_method', 'Cash').strip()
        reference_no = request.POST.get('reference_no', '').strip()
        notes = request.POST.get('notes', '').strip()

        if not bill_id or not bill_id.isdigit():
            messages.error(request, '❌ Invalid bill ID.')
            return redirect('/credit-list/')

        try:
            bill = SalesBill.objects.get(id=int(bill_id))
        except SalesBill.DoesNotExist:
            messages.error(request, '❌ Bill not found.')
            return redirect('/credit-list/')

        # ---- Vehicle (define BEFORE any payment creation) ----
        vehicle_id = request.POST.get('collected_by_vehicle', '').strip()
        collected_vehicle = None
        if vehicle_id and vehicle_id.isdigit():
            try:
                collected_vehicle = Vehicle.objects.get(id=int(vehicle_id))
            except Vehicle.DoesNotExist:
                pass

        # ---- Payment date ----
        payment_date = date.today()
        if payment_date_str:
            try:
                payment_date = datetime.strptime(payment_date_str, '%Y-%m-%d').date()
            except ValueError:
                pass

        # ---- Outstanding ----
        non_credit_total = bill.payments.filter(
            is_reversed=False
        ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
        outstanding = (bill.net_total or Decimal('0')) - non_credit_total

        # ---- Determine payment parts (single vs Multi) ----
        is_multi = (payment_method == 'Multi')
        parts = []   # list of (type, amount, cheque_info_dict_or_None)

        if is_multi:
            mt1 = (request.POST.get('multi_type1') or 'Cash').strip()
            ma1 = Decimal((request.POST.get('multi_amount1') or '0').strip() or '0')
            mt2 = (request.POST.get('multi_type2') or 'Cash').strip()
            ma2 = Decimal((request.POST.get('multi_amount2') or '0').strip() or '0')

            if ma1 + ma2 <= 0:
                messages.error(request, '❌ Multi payment amounts must total > 0.')
                return redirect('/credit-list/')

            if ma1 > 0:
                parts.append({
                    'type': mt1,
                    'amount': ma1,
                    'cheque': {
                        'no': (request.POST.get('multi_cheque_no_1') or '').strip(),
                        'date': (request.POST.get('multi_cheque_date_1') or '').strip(),
                        'bank': (request.POST.get('multi_cheque_bank_1') or '').strip(),
                    } if mt1 == 'Cheque' else None,
                })
            if ma2 > 0:
                parts.append({
                    'type': mt2,
                    'amount': ma2,
                    'cheque': {
                        'no': (request.POST.get('multi_cheque_no_2') or '').strip(),
                        'date': (request.POST.get('multi_cheque_date_2') or '').strip(),
                        'bank': (request.POST.get('multi_cheque_bank_2') or '').strip(),
                    } if mt2 == 'Cheque' else None,
                })

            total_amount = ma1 + ma2
        else:
            try:
                amount = Decimal((request.POST.get('amount') or '0').strip() or '0')
            except Exception:
                messages.error(request, '❌ Invalid amount.')
                return redirect('/credit-list/')

            if amount <= 0:
                messages.error(request, '❌ Amount must be greater than zero.')
                return redirect('/credit-list/')

            parts.append({
                'type': payment_method,
                'amount': amount,
                'cheque': {
                    'no': (request.POST.get('cheque_no') or '').strip(),
                    'date': (request.POST.get('cheque_date') or '').strip(),
                    'bank': (request.POST.get('cheque_bank') or '').strip(),
                } if payment_method == 'Cheque' else None,
            })
            total_amount = amount

        # ---- Validate total vs outstanding ----
        if total_amount > outstanding + Decimal('0.01'):
            messages.error(
                request,
                f'❌ Total payment Rs {total_amount:.2f} exceeds outstanding Rs {outstanding:.2f}.'
            )
            return redirect('/credit-list/')

        # ---- Create payments atomically ----
        with transaction.atomic():
            for part in parts:
                Payment.objects.create(
                    bill=bill,
                    type=part['type'],
                    amount=part['amount'],
                    collected_by_vehicle=collected_vehicle,
                    payment_date=payment_date,
                )

                # Cheque record if applicable
                if part['type'] == 'Cheque' and part['cheque']:
                    c = part['cheque']
                    if c['no'] and c['date'] and c['bank'].isdigit():
                        try:
                            cd = datetime.strptime(c['date'], '%Y-%m-%d').date()
                            bank = Bank.objects.get(id=int(c['bank']))
                            Cheque.objects.create(
                                cheque_no=c['no'],
                                bank=bank,
                                cheque_date=cd,
                                date=payment_date,
                                amount=part['amount'],
                                sales_bill=bill,
                                customer_name=(bill.shop_name or bill.shop_code or 'N/A')[:200],
                                status='PENDING',
                                notes=f"Credit payment via cheque - {notes}" if notes else "Credit payment via cheque",
                            )
                        except Exception as e:
                            logger.warning(f"Cheque create failed: {e}")

            # ---- Update bill status ----
            new_paid = non_credit_total + total_amount
            new_outstanding = (bill.net_total or Decimal('0')) - new_paid

            if new_outstanding <= Decimal('0.01'):
                bill.status = 'COMPLETED'
                bill.save()
                messages.success(request, f'✅ Bill {bill.invoice_no} fully paid!')
            else:
                messages.success(
                    request,
                    f'✅ Payment Rs {total_amount:.2f} recorded. Remaining: Rs {new_outstanding:.2f}'
                )

            if hasattr(bill, 'paid_amount'):
                bill.paid_amount = new_paid
                bill.save()

        return redirect('/credit-list/')

    except Exception as e:
        logger.error(f"pay_credit_bill FATAL: {e}")
        messages.error(request, f'❌ Payment error: {str(e)}')
        return redirect('/credit-list/')


@login_required
@permission_required('view_reports')
def discount_history_report(request):
    from datetime import date
    start_date = request.GET.get('start_date', date.today().strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', date.today().strftime('%Y-%m-%d'))

    bills = SalesBill.objects.filter(
        date__gte=start_date,
        date__lte=end_date,
        status='COMPLETED'
    ).select_related('vehicle', 'rep')

    total_bill_discounts = 0
    total_product_discounts = 0
    discount_data = []

    for bill in bills:
        bill_discount = bill.bill_discount_amount or 0
        product_discounts = 0
        for item in bill.items.all():
            if item.discount_value > 0:
                product_discounts += (item.rate - item.discounted_rate) * item.quantity

        if bill_discount > 0 or product_discounts > 0:
            total_bill_discounts += bill_discount
            total_product_discounts += product_discounts
            discount_data.append({
                'bill': bill,
                'bill_discount': bill_discount,
                'product_discounts': product_discounts,
            })

    context = {
        'discount_data': discount_data,
        'start_date': start_date,
        'end_date': end_date,
        'total_bill_discounts': total_bill_discounts,
        'total_product_discounts': total_product_discounts,
        'total_discounts': total_bill_discounts + total_product_discounts,
        'count': len(discount_data),
    }
    return render(request, 'core/discount_history_report.html', context)


@login_required
@permission_required('view_reports')
def day_selling_report(request):
    """Day Selling Report with filterable statuses and Excel export"""
    
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    vehicle_id = request.GET.get('vehicle', '')
    
    # Parse dates
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today
    
    # Get status filters from request (checkboxes)
    show_complete = request.GET.get('show_complete', 'on') == 'on'
    show_credit = request.GET.get('show_credit', 'on') == 'on'
    show_credit_payments = request.GET.get('show_credit_payments', 'on') == 'on'
    show_returns = request.GET.get('show_returns', 'on') == 'on'
    show_expenses = request.GET.get('show_expenses', 'on') == 'on'
    
    # Filter bills
    bills = SalesBill.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj,
        status='COMPLETED'
    ).select_related('vehicle', 'rep')
    
    if vehicle_id and vehicle_id.isdigit():
        bills = bills.filter(vehicle_id=int(vehicle_id))
    
    # ====== COMPUTE STATUS FOR EACH BILL ======
    for bill in bills:
        paid_amount = bill.payments.exclude(type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
        if paid_amount >= bill.net_total:
            bill.display_status = 'COMPLETE'
            bill.display_status_color = '#28a745'
        else:
            bill.display_status = 'CREDIT'
            bill.display_status_color = '#fd7e14'
        bill.paid_amount = paid_amount
    
    # ====== CALCULATIONS (with filters applied) ======
    complete_sales = Decimal('0')
    complete_bills = []
    if show_complete:
        for bill in bills:
            if bill.display_status == 'COMPLETE':
                complete_sales += bill.net_total
                complete_bills.append(bill)
    
    # Credit Sales
    credit_bill_ids = Payment.objects.filter(bill__in=bills, type='Credit').values_list('bill_id', flat=True).distinct()
    credit_bills = SalesBill.objects.filter(id__in=credit_bill_ids)
    credit_sales = credit_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0') if show_credit else Decimal('0')
    
    # Credit Payments
    credit_payments = Decimal('0')
    if show_credit_payments:
        credit_payments = Payment.objects.filter(
            bill__in=credit_bill_ids,
            type__in=['Cash', 'Cheque', 'Online']
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    
    # Returns
    returns_total = Decimal('0')
    if show_returns:
        return_items = SalesItem.objects.filter(bill__in=bills, quantity__lt=0)
        returns_total = abs(return_items.aggregate(total=Sum('total'))['total'] or Decimal('0'))
    
    # Expenses
    expense_total = Decimal('0')
    if show_expenses:
        expenses = Expense.objects.filter(date__gte=start_date_obj, date__lte=end_date_obj)
        if vehicle_id and vehicle_id.isdigit():
            expenses = expenses.filter(vehicle_id=int(vehicle_id))
        expense_total = expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    
    # ====== EXCEL EXPORT ======
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Day Selling Report"
        
        # Headers
        headers = ['Metric', 'Amount (Rs)']
        ws.append(headers)
        for col in range(1, 3):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        # Data rows
        ws.append(['Complete Sales', float(complete_sales)])
        ws.append(['Credit Sales', float(credit_sales)])
        ws.append(['Credit Payments', float(credit_payments)])
        ws.append(['Returns', float(returns_total)])
        ws.append(['Expenses', float(expense_total)])
        
        # Add bill details
        ws.append([])
        ws.append(['Invoice', 'Customer', 'Amount (Rs)', 'Date', 'Status'])
        for col in range(1, 6):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        for bill in bills:
            ws.append([
                bill.invoice_no,
                bill.shop_name,
                float(bill.net_total),
                bill.date.strftime('%Y-%m-%d'),
                bill.display_status
            ])
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            adjusted_width = max_length + 2
            ws.column_dimensions[column].width = min(adjusted_width, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Day_Selling_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    vehicles = Vehicle.objects.filter(is_active=True)
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'selected_vehicle': vehicle_id,
        'vehicles': vehicles,
        'complete_sales': complete_sales,
        'credit_sales': credit_sales,
        'credit_payments': credit_payments,
        'returns_total': returns_total,
        'expense_total': expense_total,
        'complete_bills_count': len(complete_bills),
        'credit_bills_count': credit_bills.count(),
        'show_complete': show_complete,
        'show_credit': show_credit,
        'show_credit_payments': show_credit_payments,
        'show_returns': show_returns,
        'show_expenses': show_expenses,
        'bills': bills,
    }
    
    return render(request, 'core/day_selling_report.html', context)


@login_required
@permission_required('view_reports')
def sold_items_report(request):
    """Sold Items Report with optional grouping by vehicle"""
    
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    vehicle_id = request.GET.get('vehicle', '')
    product_id = request.GET.get('product', '')
    category_id = request.GET.get('category', '')
    group_by_vehicle = request.GET.get('group_by_vehicle', 'off') == 'on'
    
    # Parse dates
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today
    
    # Base query: SalesBill completed, date range
    bills = SalesBill.objects.filter(
    date__gte=start_date_obj,
    date__lte=end_date_obj
    ).exclude(status='CANCELLED')
    
    if vehicle_id and vehicle_id.isdigit():
        bills = bills.filter(vehicle_id=int(vehicle_id))
    
    # SalesItems from those bills
    items = SalesItem.objects.filter(bill__in=bills).select_related('product', 'bill__vehicle')
    
    # Product filter
    if product_id and product_id.isdigit():
        items = items.filter(product_id=int(product_id))
    
    # Category filter (via product)
    if category_id and category_id.isdigit():
        items = items.filter(product__category_id=int(category_id))
    
    # ====== Aggregation ======
    # Total summary (across all items)
    total_qty = items.filter(is_foc=False).aggregate(total=Sum('quantity'))['total'] or Decimal('0')
    total_amount = items.filter(is_foc=False).aggregate(total=Sum('total'))['total'] or Decimal('0')
    total_foc_qty = items.filter(is_foc=True).aggregate(total=Sum('quantity'))['total'] or Decimal('0')
    total_foc_value = items.filter(is_foc=True).aggregate(total=Sum('total'))['total'] or Decimal('0')
    invoice_count = bills.count()
    unique_products = items.values('product_id').distinct().count()
    
    # ====== Group by Vehicle ======
    if group_by_vehicle:
        # Get all vehicles involved
        vehicle_ids = bills.values_list('vehicle_id', flat=True).distinct()
        vehicles = Vehicle.objects.filter(id__in=vehicle_ids)
        grouped_data = []
        
        for vehicle in vehicles:
            vehicle_items = items.filter(bill__vehicle=vehicle)
            # Group by product within this vehicle
            product_rows = []
            # Use values + annotate
            product_agg = vehicle_items.values('product_id', 'product__name', 'product__unit', 'product__category__name').annotate(
                qty_sold=Sum('quantity', filter=Q(is_foc=False)),
                amount=Sum('total', filter=Q(is_foc=False)),
                foc_qty=Sum('quantity', filter=Q(is_foc=True)),
                foc_value=Sum('total', filter=Q(is_foc=True)),
            )
            for row in product_agg:
                qty_sold = row.get('qty_sold') or Decimal('0')
                amount = row.get('amount') or Decimal('0')
                foc_qty = row.get('foc_qty') or Decimal('0')
                foc_value = row.get('foc_value') or Decimal('0')
                avg_rate = (amount / qty_sold) if qty_sold > 0 else Decimal('0')
                product_rows.append({
                    'name': row['product__name'],
                    'category': row['product__category__name'] or 'Uncategorized',
                    'unit': row['product__unit'],
                    'qty_sold': qty_sold,
                    'amount': amount,
                    'foc_qty': foc_qty,
                    'foc_value': foc_value,
                    'avg_rate': avg_rate,
                })
            # Sort by amount descending
            product_rows.sort(key=lambda x: x['amount'], reverse=True)
            grouped_data.append({
                'vehicle': vehicle,
                'rows': product_rows,
                'vehicle_total_qty': sum(r['qty_sold'] for r in product_rows),
                'vehicle_total_amount': sum(r['amount'] for r in product_rows),
            })
    else:
        # Flat list (no grouping)
        product_agg = items.values('product_id', 'product__name', 'product__unit', 'product__category__name').annotate(
            qty_sold=Sum('quantity', filter=Q(is_foc=False)),
            amount=Sum('total', filter=Q(is_foc=False)),
            foc_qty=Sum('quantity', filter=Q(is_foc=True)),
            foc_value=Sum('total', filter=Q(is_foc=True)),
        )
        flat_rows = []
        for row in product_agg:
            qty_sold = row.get('qty_sold') or Decimal('0')
            amount = row.get('amount') or Decimal('0')
            foc_qty = row.get('foc_qty') or Decimal('0')
            foc_value = row.get('foc_value') or Decimal('0')
            avg_rate = (amount / qty_sold) if qty_sold > 0 else Decimal('0')
            flat_rows.append({
                'name': row['product__name'],
                'category': row['product__category__name'] or 'Uncategorized',
                'unit': row['product__unit'],
                'qty_sold': qty_sold,
                'amount': amount,
                'foc_qty': foc_qty,
                'foc_value': foc_value,
                'avg_rate': avg_rate,
            })
        flat_rows.sort(key=lambda x: x['amount'], reverse=True)
        grouped_data = [{'vehicle': None, 'rows': flat_rows, 'vehicle_total_qty': total_qty, 'vehicle_total_amount': total_amount}]
    
    # ====== Excel Export ======
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Sold Items Report"
        
        # Headers
        headers = ['Product', 'Category', 'Unit', 'Qty Sold', 'Amount (Rs)', 'FOC Qty', 'FOC Value (Rs)', 'Avg Rate (Rs)']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        # Data rows
        if group_by_vehicle:
            for group in grouped_data:
                # Add vehicle header
                ws.append([f"Vehicle: {group['vehicle'].vehicle_number} - {group['vehicle'].driver_name}"])
                for row in group['rows']:
                    ws.append([
                        row['name'],
                        row['category'],
                        row['unit'],
                        float(row['qty_sold']),
                        float(row['amount']),
                        float(row['foc_qty']),
                        float(row['foc_value']),
                        float(row['avg_rate']),
                    ])
                ws.append([])  # blank row between vehicles
        else:
            for row in flat_rows:
                ws.append([
                    row['name'],
                    row['category'],
                    row['unit'],
                    float(row['qty_sold']),
                    float(row['amount']),
                    float(row['foc_qty']),
                    float(row['foc_value']),
                    float(row['avg_rate']),
                ])
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            adjusted_width = max_length + 2
            ws.column_dimensions[column].width = min(adjusted_width, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Sold_Items_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    # Context for template
    vehicles = Vehicle.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    categories = Category.objects.filter(is_active=True)
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'selected_vehicle': vehicle_id,
        'selected_product': product_id,
        'selected_category': category_id,
        'group_by_vehicle': group_by_vehicle,
        'vehicles': vehicles,
        'products': products,
        'categories': categories,
        'grouped_data': grouped_data,
        'total_qty': total_qty,
        'total_amount': total_amount,
        'total_foc_qty': total_foc_qty,
        'total_foc_value': total_foc_value,
        'invoice_count': invoice_count,
        'unique_products': unique_products,
    }
    return render(request, 'core/sold_items_report.html', context)


@login_required
@permission_required('view_reports')
def free_issue_report(request):

    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    selected_vehicle = request.GET.get('vehicle', '')
    selected_product = request.GET.get('product', '')
    
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today

    # Get all FOC items from completed bills
    foc_items = SalesItem.objects.filter(
        is_foc=True,
        bill__status='COMPLETED',
        bill__date__gte=start_date_obj,
        bill__date__lte=end_date_obj
    ).select_related('product', 'bill', 'bill__vehicle', 'bill__rep')

    if selected_vehicle:
        foc_items = foc_items.filter(bill__vehicle_id=selected_vehicle)

    # ✅ Apply Product Filter
    if selected_product:
        foc_items = foc_items.filter(product_id=selected_product)

    total_foc_qty = foc_items.aggregate(total=Sum('quantity'))['total'] or Decimal('0')
    total_foc_value = foc_items.aggregate(total=Sum('total'))['total'] or Decimal('0')
    total_invoices = foc_items.values('bill_id').distinct().count()
    unique_products = foc_items.values('product_id').distinct().count()

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Free Issue Report"

        headers = ['Date', 'Invoice', 'Customer', 'Vehicle', 'Rep', 'Product', 'Unit', 'Qty', 'Rate', 'Total Value']
        ws.append(headers)
        for col in range(1, 11):
            ws.cell(row=1, column=col).font = Font(bold=True)

        for item in foc_items:
            ws.append([
                item.bill.date.strftime('%Y-%m-%d'),
                item.bill.invoice_no,
                item.bill.shop_name or 'N/A',
                item.bill.vehicle.vehicle_number if item.bill.vehicle else 'N/A',
                item.bill.rep.name if item.bill.rep else 'N/A',
                item.product.name,
                item.product.unit,
                float(item.quantity),
                float(item.rate),
                float(item.total),
            ])

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Free_Issue_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    # Product-wise aggregation
    product_agg = foc_items.values('product_id', 'product__name', 'product__unit').annotate(
        total_qty=Sum('quantity'),
        total_value=Sum('total')
    ).order_by('-total_value')

    vehicles = Vehicle.objects.all().order_by('vehicle_number')
    products = Product.objects.all().order_by('name')

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'foc_items': foc_items,
        'total_foc_qty': total_foc_qty,
        'total_foc_value': total_foc_value,
        'total_invoices': total_invoices,
        'unique_products': unique_products,
        'product_agg': product_agg,
        'today': today,
        'selected_vehicle': selected_vehicle, # ✅ Pass back to template
        'selected_product': selected_product, # ✅ Pass back to template
        'vehicles': vehicles,                 # ✅ Pass to populate dropdown
        'products': products,
        
    }
    return render(request, 'core/free_issue_report.html', context)


@login_required
@permission_required('view_reports')
def discount_report(request):

    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    
    category_id = request.GET.get('category', '')
    vehicle_id = request.GET.get('vehicle', '')
    
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today
    
    # ✅ FIX: Include PENDING (credit) bills, and search for BOTH bill discounts and item discounts
    bills = SalesBill.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    ).exclude(status='DRAFT').filter(
        Q(bill_discount_amount__gt=0) | Q(items__discount_value__gt=0, items__is_foc=False)
    ).distinct().select_related('vehicle', 'rep')
    
    # Apply Vehicle Filter
    if vehicle_id and vehicle_id.isdigit():
        bills = bills.filter(vehicle_id=int(vehicle_id))
        
    # Apply Category Filter
    if category_id and category_id.isdigit():
        bills = bills.filter(items__product__category_id=int(category_id)).distinct()
        
    # Calculate Totals
    total_bill_discounts = Decimal('0')
    total_item_discounts = Decimal('0')
    total_original_value = Decimal('0')
    total_net_value = Decimal('0')
    
    discount_data = []
    
    for bill in bills:
        bill_disc = bill.bill_discount_amount or Decimal('0')
        item_disc = Decimal('0')
        
        # Calculate item-level discounts for this bill
        for item in bill.items.all():
            if not item.is_foc and item.discount_value > 0:
                # Original = rate * quantity, Actual = item.total
                item_disc += (item.rate * item.quantity) - item.total
        
        total_bill_discounts += bill_disc
        total_item_discounts += item_disc
        total_net_value += bill.net_total
        
        bill_original = bill.net_total + bill_disc + item_disc
        total_original_value += bill_original
        
        discount_data.append({
            'bill': bill,
            'bill_discount': bill_disc,
            'item_discount': item_disc,
            'total_discount': bill_disc + item_disc,
        })
        
    total_discount_amount = total_bill_discounts + total_item_discounts
    total_bills = len(discount_data)
    
    # Group by discount type (for the summary cards)
    percent_count = bills.filter(bill_discount_type='PERCENTAGE').count()
    fixed_count = bills.filter(bill_discount_type='FIXED').count()
    percent_total = bills.filter(bill_discount_type='PERCENTAGE').aggregate(total=Sum('bill_discount_amount'))['total'] or Decimal('0')
    fixed_total = bills.filter(bill_discount_type='FIXED').aggregate(total=Sum('bill_discount_amount'))['total'] or Decimal('0')
    
    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Discount Report"
        
        headers = ['Invoice', 'Customer', 'Vehicle', 'Date', 'Bill Discount', 'Item Discount', 'Total Discount', 'Net Total']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        for d in discount_data:
            b = d['bill']
            ws.append([
                b.invoice_no,
                b.shop_name or 'N/A',
                b.vehicle.vehicle_number if b.vehicle else 'N/A',
                b.date.strftime('%Y-%m-%d'),
                float(d['bill_discount']),
                float(d['item_discount']),
                float(d['total_discount']),
                float(b.net_total),
            ])
        
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Discount_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'discount_data': discount_data,
        'total_discount_amount': total_discount_amount,
        'total_bills': total_bills,
        'total_value_after_discount': total_net_value,
        'total_original_value': total_original_value,
        'percent_count': percent_count,
        'fixed_count': fixed_count,
        'percent_total': percent_total,
        'fixed_total': fixed_total,
        'categories': Category.objects.filter(is_active=True).order_by('name'),
        'vehicles': Vehicle.objects.filter(is_active=True),
        'selected_category': category_id,
        'selected_vehicle': vehicle_id,
    }
    return render(request, 'core/discount_report.html', context)


@login_required
@permission_required('view_reports')
def expense_by_vehicle_report(request):
    """Expense by Vehicle & Category report with filters"""
    
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    category = request.GET.get('category', '')
    user_id = request.GET.get('user', '')
    vehicle_id = request.GET.get('vehicle', '')
    
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today
    
    # Base queryset
    expenses = Expense.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    )
    
    # Apply filters
    if category:
        expenses = expenses.filter(category=category)
    if user_id and user_id.isdigit():
        expenses = expenses.filter(employee_id=int(user_id))
    if vehicle_id and vehicle_id.isdigit():
        expenses = expenses.filter(vehicle_id=int(vehicle_id))
    
    # Group by vehicle and category
    # Get all distinct vehicles in the filtered expenses (or all active if none)
    if expenses.exists():
        vehicle_ids = expenses.values_list('vehicle_id', flat=True).distinct()
        vehicles = Vehicle.objects.filter(id__in=vehicle_ids)
    else:
        vehicles = Vehicle.objects.filter(is_active=True)
    
    # Category list from model choices
    category_choices = Expense.CATEGORY_CHOICES
    category_keys = [c[0] for c in category_choices]
    category_labels = {c[0]: c[1] for c in category_choices}
    
    # Build pivot table
    pivot_data = []
    grand_total = Decimal('0')
    category_totals = {cat: Decimal('0') for cat in category_keys}
    
    for vehicle in vehicles:
        row = {
            'vehicle': vehicle,
            'categories': {},
            'total': Decimal('0'),
        }
        # Get expenses for this vehicle
        veh_expenses = expenses.filter(vehicle=vehicle)
        for cat in category_keys:
            cat_total = veh_expenses.filter(category=cat).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            row['categories'][cat] = cat_total
            row['total'] += cat_total
            category_totals[cat] += cat_total
        grand_total += row['total']
        pivot_data.append(row)
    
    # Sort by total descending
    pivot_data.sort(key=lambda x: x['total'], reverse=True)
    
    # Get options for filters
    categories = category_choices
    users = Employee.objects.filter(is_active=True)
    vehicles_list = Vehicle.objects.filter(is_active=True)
    
    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Expense by Vehicle & Category"
        
        # Headers: Vehicle, Driver, then each category, then Total
        headers = ['Vehicle', 'Driver']
        headers.extend([category_labels[cat] for cat in category_keys])
        headers.append('Total')
        ws.append(headers)
        for col in range(1, len(headers)+1):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        # Data rows
        for row in pivot_data:
            row_data = [
                row['vehicle'].vehicle_number,
                row['vehicle'].driver_name,
            ]
            for cat in category_keys:
                row_data.append(float(row['categories'][cat]))
            row_data.append(float(row['total']))
            ws.append(row_data)
        
        # Add category totals row
        total_row = ['Grand Total', '']
        for cat in category_keys:
            total_row.append(float(category_totals[cat]))
        total_row.append(float(grand_total))
        ws.append(total_row)
        # Make grand total row bold
        for col in range(1, len(total_row)+1):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_len:
                        max_len = len(str(cell.value))
                except:
                    pass
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Expense_by_Vehicle_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'selected_category': category,
        'selected_user': user_id,
        'selected_vehicle': vehicle_id,
        'categories': categories,
        'users': users,
        'vehicles': vehicles_list,
        'pivot_data': pivot_data,
        'category_keys': category_keys,
        'category_labels': category_labels,
        'grand_total': grand_total,
        'category_totals': category_totals,
        'total_vehicles': len(pivot_data),
    }
    return render(request, 'core/expense_by_vehicle_report.html', context)


@login_required
@permission_required('view_reports')
def sales_by_rep_report(request):
    """Sales by Rep Report with date range and rep filters"""
    
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    rep_id = request.GET.get('rep', '')
    
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today
    
    # Filter bills by date range
    bills = SalesBill.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj,
        status='COMPLETED'
    ).select_related('rep', 'vehicle')
    
    # Filter by rep
    if rep_id and rep_id.isdigit():
        bills = bills.filter(rep_id=int(rep_id))
    
    # ====== Group by Rep ======
    rep_data = {}
    
    for bill in bills:
        rep_name = bill.rep.name if bill.rep else 'Unassigned'
        if rep_name not in rep_data:
            rep_data[rep_name] = {
                'rep': bill.rep,
                'total_sales': Decimal('0'),
                'total_foc': Decimal('0'),
                'bill_count': 0,
                'bills': [],
            }
        rep_data[rep_name]['total_sales'] += bill.net_total
        rep_data[rep_name]['total_foc'] += bill.foc_value or Decimal('0')
        rep_data[rep_name]['bill_count'] += 1
        rep_data[rep_name]['bills'].append(bill)
    
    # Sort by total sales descending
    rep_list = sorted(rep_data.values(), key=lambda x: x['total_sales'], reverse=True)
    
    # Overall totals
    total_sales = sum(r['total_sales'] for r in rep_list)
    total_foc = sum(r['total_foc'] for r in rep_list)
    total_bills = sum(r['bill_count'] for r in rep_list)
    
    # Get reps for filter dropdown
    reps = Employee.objects.filter(position='Rep', is_active=True)
    
    # ====== Excel Export ======
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Sales by Rep Report"
        
        # Headers
        headers = ['Rep', 'Total Sales (Rs)', 'FOC Value (Rs)', 'Bill Count']
        ws.append(headers)
        for col in range(1, 5):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        # Data rows
        for rep in rep_list:
            ws.append([
                rep_name,
                float(rep['total_sales']),
                float(rep['total_foc']),
                rep['bill_count'],
            ])
        
        # Add bill details
        ws.append([])
        ws.append(['Invoice', 'Customer', 'Vehicle', 'Amount (Rs)', 'Date'])
        for col in range(1, 6):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        
        for rep in rep_list:
            ws.append([f"--- {rep['rep'].name if rep['rep'] else 'Unassigned'} ---"])
            for bill in rep['bills']:
                ws.append([
                    bill.invoice_no,
                    bill.shop_name or 'N/A',
                    bill.vehicle.vehicle_number if bill.vehicle else 'N/A',
                    float(bill.net_total),
                    bill.date.strftime('%Y-%m-%d'),
                ])
            ws.append([])  # blank row between reps
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_len:
                        max_len = len(str(cell.value))
                except:
                    pass
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Sales_by_Rep_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'selected_rep': rep_id,
        'reps': reps,
        'rep_list': rep_list,
        'total_sales': total_sales,
        'total_foc': total_foc,
        'total_bills': total_bills,
        'today': today,
    }
    
    return render(request, 'core/sales_by_rep_report.html', context)


@login_required
@permission_required('view_reports')
def return_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    return_type_filter = request.GET.get('return_type', '')
    vehicle_id = request.GET.get('vehicle', '') 

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today

    # 1. Get item-level returns from bills (Exclude COMPLETED status restriction)
    items = SalesItem.objects.filter(
        quantity__lt=0,
        bill__date__gte=start_date_obj,
        bill__date__lte=end_date_obj
    ).select_related('product', 'bill', 'bill__vehicle', 'bill__rep')

    # 2. Get dedicated SalesReturns (from the Sales Return page)
    sales_returns = SalesReturn.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    ).select_related('vehicle', 'customer')

    if return_type_filter in ['GOOD', 'BAD']:
        items = items.filter(return_type=return_type_filter)
        sales_returns = sales_returns.filter(return_type=return_type_filter)

    if vehicle_id and vehicle_id.isdigit():
        items = items.filter(bill__vehicle_id=int(vehicle_id))
        sales_returns = sales_returns.filter(vehicle_id=int(vehicle_id))

    # --- Calculations ---
    total_qty = 0
    total_value = Decimal('0')
    invoices_set = set()
    products_set = set()
    reason_dict = {}
    good_count = 0
    bad_count = 0
    
    # We will combine them into one list for the template
    return_items = []

    # Process item-level returns
    for item in items:
        qty = abs(item.quantity)
        value = abs(item.total)
        total_qty += qty
        total_value += value
        invoices_set.add(item.bill.id)
        products_set.add(item.product.id)
        
        if item.return_type == 'GOOD': good_count += 1
        elif item.return_type == 'BAD': bad_count += 1
        
        reason = item.return_reason or getattr(item.bill, 'return_reason', 'OTHER')
        if reason not in reason_dict: reason_dict[reason] = {'count': 0, 'value': Decimal('0')}
        reason_dict[reason]['count'] += 1
        reason_dict[reason]['value'] += value
        
        # Format for template
        return_items.append({
            'date': item.bill.date,
            'invoice': item.bill.invoice_no,
            'bill_id': item.bill.id,
            'customer': item.bill.shop_name or item.bill.shop_code or 'N/A',
            'vehicle': item.bill.vehicle.vehicle_number if item.bill.vehicle else '-',
            'rep': item.bill.rep.name if item.bill.rep else '-',
            'product': item.product.name,
            'qty': qty,
            'rate': item.rate,
            'total': value,
            'return_type': item.return_type,
            'reason': reason,
        })

    # Process dedicated SalesReturns
    for sr in sales_returns:
        sr_value = sr.return_value
        total_value += sr_value
        invoices_set.add(sr.id)
        
        if sr.return_type == 'GOOD': good_count += 1
        elif sr.return_type == 'BAD': bad_count += 1
        
        reason = sr.return_reason or 'OTHER'
        if reason not in reason_dict: reason_dict[reason] = {'count': 0, 'value': Decimal('0')}
        reason_dict[reason]['count'] += 1
        reason_dict[reason]['value'] += sr_value

        # Format for template (using the first item for product display, or a summary)
        first_item = sr.returned_items.first()
        return_items.append({
            'date': sr.date,
            'invoice': sr.return_no,
            'bill_id': sr.original_invoice.id if sr.original_invoice else None,
            'customer': sr.shop_name or sr.customer.name if sr.customer else 'N/A',
            'vehicle': sr.vehicle.vehicle_number if sr.vehicle else '-',
            'rep': sr.rep.name if sr.rep else '-',
            'product': f"{first_item.product.name} (and {sr.returned_items.count()-1} more)" if sr.returned_items.count() > 1 else (first_item.product.name if first_item else '-'),
            'qty': first_item.quantity if first_item else 0,
            'rate': first_item.rate if first_item else 0,
            'total': sr_value,
            'return_type': sr.return_type,
            'reason': reason,
        })

    # Sort combined list by date descending
    return_items.sort(key=lambda x: x['date'], reverse=True)

    total_return_qty = Decimal(total_qty)
    total_invoices = len(invoices_set)
    unique_products = len(products_set)

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Return Report"
        headers = ['Date', 'Invoice/Return No', 'Customer', 'Vehicle', 'Rep', 'Product', 'Qty Returned', 'Rate', 'Total Value', 'Return Type', 'Reason']
        ws.append(headers)
        for col in range(1, 12):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        for item in return_items:
            ws.append([
                item['date'].strftime('%Y-%m-%d'),
                item['invoice'],
                item['customer'],
                item['vehicle'],
                item['rep'],
                item['product'],
                float(item['qty']),
                float(item['rate']),
                float(item['total']),
                item['return_type'] or 'N/A',
                item['reason'] or 'Other',
            ])
            
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value: max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
            
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Return_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    return_types = [
        ('', 'All Returns'),
        ('GOOD', 'Good Return (Stock Added Back)'),
        ('BAD', 'Bad Return (Stock NOT Added)'),
    ]

    vehicles = Vehicle.objects.filter(is_active=True)

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'return_items': return_items, # Using the combined list
        'total_return_qty': total_return_qty,
        'total_return_value': total_value,
        'total_invoices': total_invoices,
        'unique_products': unique_products,
        'reason_breakdown': reason_dict,
        'good_count': good_count,
        'bad_count': bad_count,
        'return_types': return_types,
        'selected_return_type': return_type_filter,
        'vehicles': vehicles,               
        'selected_vehicle': vehicle_id,     
        'today': today,
    }
    return render(request, 'core/return_report.html', context)


@login_required
@permission_required('view_reports')
def cheque_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    status_filter = request.GET.get('status', '')
    vehicle_id = request.GET.get('vehicle', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today

    cheques = Cheque.objects.filter(
        created_at__date__gte=start_date_obj,
        created_at__date__lte=end_date_obj
    ).select_related('bank', 'sales_bill')

    if status_filter:
        cheques = cheques.filter(status=status_filter)

    if vehicle_id and vehicle_id.isdigit():
        cheques = cheques.filter(sales_bill__vehicle_id=int(vehicle_id))

    # Summaries
    total_cheques = cheques.count()
    total_amount = cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')

    pending_cheques = cheques.filter(status='PENDING')
    deposited_cheques = cheques.filter(status='DEPOSITED')
    cleared_cheques = cheques.filter(status='CLEARED')
    bounced_cheques = cheques.filter(status='BOUNCED')

    pending_count = pending_cheques.count()
    pending_amount = pending_cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    deposited_count = deposited_cheques.count()
    deposited_amount = deposited_cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    cleared_count = cleared_cheques.count()
    cleared_amount = cleared_cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    bounced_count = bounced_cheques.count()
    bounced_amount = bounced_cheques.aggregate(total=Sum('amount'))['total'] or Decimal('0')

    total_received = cleared_count + deposited_count + bounced_count + pending_count
    total_received_amount = cleared_amount + deposited_amount + bounced_amount + pending_amount

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Cheque Report"
        ws.append(['Cheque Status Summary'])
        ws.append(['Status', 'Count', 'Total Amount (Rs)'])
        for col in range(1, 4):
            ws.cell(row=1, column=col).font = Font(bold=True)
        ws.append(['Pending', pending_count, float(pending_amount)])
        ws.append(['Deposited', deposited_count, float(deposited_amount)])
        ws.append(['Cleared', cleared_count, float(cleared_amount)])
        ws.append(['Bounced', bounced_count, float(bounced_amount)])
        ws.append(['Total', total_cheques, float(total_amount)])
        ws.append([])
        ws.append(['Cheque Details'])
        headers = ['Cheque No', 'Bank', 'Customer', 'Amount (Rs)', 'Cheque Date', 'Status', 'Invoice']
        ws.append(headers)
        for col in range(1, 8):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        for cheque in cheques:
            ws.append([
                cheque.cheque_no,
                cheque.bank.name,
                cheque.customer_name,
                float(cheque.amount),
                cheque.cheque_date.strftime('%Y-%m-%d'),
                cheque.get_status_display(),
                cheque.sales_bill.invoice_no if cheque.sales_bill else 'N/A',
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Cheque_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    status_choices = Cheque.STATUS_CHOICES

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'selected_status': status_filter,
        'status_choices': status_choices,
        'cheques': cheques,
        'total_cheques': total_cheques,
        'total_amount': total_amount,
        'pending_count': pending_count,
        'pending_amount': pending_amount,
        'deposited_count': deposited_count,
        'deposited_amount': deposited_amount,
        'cleared_count': cleared_count,
        'cleared_amount': cleared_amount,
        'bounced_count': bounced_count,
        'bounced_amount': bounced_amount,
        'total_received': total_received,
        'total_received_amount': total_received_amount,
        'today': today,
        'vehicles': Vehicle.objects.filter(is_active=True),
        'selected_vehicle': vehicle_id,
    }
    return render(request, 'core/cheque_report.html', context)


@login_required
@permission_required('view_reports')
def online_payment_report(request):
    try:
        today = date.today()
        start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
        end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
        method_filter = request.GET.get('method', '')

        try:
            start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
            end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
        except ValueError:
            start_date_obj = today
            end_date_obj = today

        # Build queryset
        online_payments = OnlinePayment.objects.filter(
            created_at__date__gte=start_date_obj,
            created_at__date__lte=end_date_obj
        ).select_related('bill', 'bill__vehicle', 'bill__rep')

        if method_filter:
            online_payments = online_payments.filter(payment_method=method_filter)

        total_payments = online_payments.count()
        total_amount = online_payments.aggregate(total=Sum('amount'))['total'] or Decimal('0')

        method_breakdown = online_payments.values('payment_method').annotate(
            count=Count('id'),
            total=Sum('amount')
        ).order_by('-total')

        # Excel export
        if request.GET.get('export') == 'xlsx':
            wb = Workbook()
            ws = wb.active
            ws.title = "Online Payment Report"

            ws.append(['Online Payment Report'])
            ws.append([])
            ws.append(['Total Payments', total_payments])
            ws.append(['Total Amount', float(total_amount)])
            ws.append([])
            ws.append(['Payment Method', 'Count', 'Total Amount (Rs)'])
            for col in range(1, 4):
                ws.cell(row=5, column=col).font = Font(bold=True)

            row = 6
            for item in method_breakdown:
                ws.append([item['payment_method'], item['count'], float(item['total'])])
                row += 1

            ws.append([])
            ws.append(['Transaction Details'])
            headers = ['Date', 'Invoice', 'Customer', 'Vehicle', 'Rep', 'Payment Method', 'Reference', 'Amount (Rs)']
            ws.append(headers)
            for col in range(1, 9):
                ws.cell(row=ws.max_row, column=col).font = Font(bold=True)

            for payment in online_payments:
                ws.append([
                    payment.created_at.strftime('%Y-%m-%d %H:%M'),
                    payment.bill.invoice_no if payment.bill else 'N/A',
                    payment.bill.shop_name if payment.bill else 'N/A',
                    payment.bill.vehicle.vehicle_number if payment.bill and payment.bill.vehicle else 'N/A',
                    payment.bill.rep.name if payment.bill and payment.bill.rep else 'N/A',
                    payment.payment_method,
                    payment.reference_no or 'N/A',
                    float(payment.amount),
                ])

            for col in ws.columns:
                max_len = 0
                col_letter = col[0].column_letter
                for cell in col:
                    if cell.value:
                        max_len = max(max_len, len(str(cell.value)))
                ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="Online_Payment_Report_{start_date}_to_{end_date}.xlsx"'
            wb.save(response)
            return response

        # Get payment methods for filter
        if hasattr(OnlinePayment, 'PAYMENT_METHODS'):
            payment_methods = OnlinePayment.PAYMENT_METHODS
        else:
            payment_methods = [
                ('Bank Transfer', 'Bank Transfer'),
                ('Mobile Wallet', 'Mobile Wallet'),
                ('Card', 'Card'),
                ('Other', 'Other'),
            ]

        context = {
            'start_date': start_date,
            'end_date': end_date,
            'start_date_obj': start_date_obj,
            'end_date_obj': end_date_obj,
            'selected_method': method_filter,
            'payment_methods': payment_methods,
            'online_payments': online_payments,
            'total_payments': total_payments,
            'total_amount': total_amount,
            'method_breakdown': method_breakdown,
            'today': today,
        }
        return render(request, 'core/online_payment_report.html', context)

    except Exception as e:
        logger.error(f"Online Payment Report error: {e}")
        messages.error(request, f"Error generating report: {e}")
        return redirect('core:reports_dashboard')


@login_required
@permission_required('view_reports')
def inventory_by_location_report(request):
    """Inventory by Location Report (Warehouse, Vehicles, or Both)"""
    
    today = date.today()
    location_filter = request.GET.get('location', 'all')  # all, warehouse, vehicles
    category_id = request.GET.get('category', '')
    
    # Get all active products
    products = Product.objects.filter(is_active=True)
    
    # Filter by category if selected
    if category_id and category_id.isdigit():
        products = products.filter(category_id=int(category_id))
    
    # Prepare stock data
    stock_data = []
    total_warehouse_qty = Decimal('0')
    total_vehicle_qty = Decimal('0')
    total_stock_qty = Decimal('0')
    total_warehouse_value = Decimal('0')
    total_vehicle_value = Decimal('0')
    total_stock_value = Decimal('0')
    
    for product in products:
        warehouse_qty = product.get_warehouse_stock()  # from Product model method
        vehicle_qty = product.get_vehicle_stock()
        
        # Apply location filter
        if location_filter == 'warehouse':
            if warehouse_qty == 0:
                continue
            display_warehouse = warehouse_qty
            display_vehicle = Decimal('0')
            display_total = warehouse_qty
        elif location_filter == 'vehicles':
            if vehicle_qty == 0:
                continue
            display_warehouse = Decimal('0')
            display_vehicle = vehicle_qty
            display_total = vehicle_qty
        else:  # all
            if warehouse_qty == 0 and vehicle_qty == 0:
                continue
            display_warehouse = warehouse_qty
            display_vehicle = vehicle_qty
            display_total = warehouse_qty + vehicle_qty
        
        # Calculate values (using selling price)
        warehouse_value = display_warehouse * product.selling_price
        vehicle_value = display_vehicle * product.selling_price
        total_value = display_total * product.selling_price
        
        # Accumulate totals
        total_warehouse_qty += display_warehouse
        total_vehicle_qty += display_vehicle
        total_stock_qty += display_total
        total_warehouse_value += warehouse_value
        total_vehicle_value += vehicle_value
        total_stock_value += total_value
        
        stock_data.append({
            'product': product,
            'warehouse_qty': display_warehouse,
            'vehicle_qty': display_vehicle,
            'total_qty': display_total,
            'warehouse_value': warehouse_value,
            'vehicle_value': vehicle_value,
            'total_value': total_value,
        })
    
    # Sort by total quantity descending
    stock_data.sort(key=lambda x: x['total_qty'], reverse=True)
    
    # Get categories for filter
    categories = Category.objects.filter(is_active=True)
    
    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Inventory by Location"
        
        headers = ['Product', 'Category', 'Unit', 'Warehouse Qty', 'Vehicle Qty', 'Total Qty', 'Total Value (Rs)']
        ws.append(headers)
        for col in range(1, 8):
            ws.cell(row=1, column=col).font = Font(bold=True)
        
        for row in stock_data:
            ws.append([
                row['product'].name,
                row['product'].category.name if row['product'].category else 'Uncategorized',
                row['product'].unit,
                float(row['warehouse_qty']),
                float(row['vehicle_qty']),
                float(row['total_qty']),
                float(row['total_value']),
            ])
        
        # Add summary row
        ws.append([])
        ws.append(['TOTALS', '', '', float(total_warehouse_qty), float(total_vehicle_qty), float(total_stock_qty), float(total_stock_value)])
        for col in range(1, 8):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                try:
                    if len(str(cell.value)) > max_len:
                        max_len = len(str(cell.value))
                except:
                    pass
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Inventory_by_Location_{today.strftime("%Y-%m-%d")}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'stock_data': stock_data,
        'location_filter': location_filter,
        'categories': categories,
        'selected_category': category_id,
        'total_warehouse_qty': total_warehouse_qty,
        'total_vehicle_qty': total_vehicle_qty,
        'total_stock_qty': total_stock_qty,
        'total_warehouse_value': total_warehouse_value,
        'total_vehicle_value': total_vehicle_value,
        'total_stock_value': total_stock_value,
        'today': today,
    }
    
    return render(request, 'core/inventory_by_location_report.html', context)


@login_required
@permission_required('view_reports')
def vehicle_loading_history_report(request):

    today = date.today()
    start_date_str = request.GET.get('start_date', '')
    end_date_str = request.GET.get('end_date', '')

    try:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date() if start_date_str else today
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date() if end_date_str else today
    except ValueError:
        start_date = end_date = today

    # ✅ Filter on loaded_at date range (inclusive)
    loads = VehicleLoad.objects.select_related('vehicle', 'product').filter(
        loaded_at__date__gte=start_date,
        loaded_at__date__lte=end_date,
    )

    vehicle_id = request.GET.get('vehicle', '')
    if vehicle_id and vehicle_id.isdigit():
        loads = loads.filter(vehicle_id=int(vehicle_id))

    loads = loads.order_by('-loaded_at')

    # ✅ Totals
    total_loads = loads.count()
    total_quantity = loads.aggregate(total=Sum('quantity'))['total'] or Decimal('0')

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Vehicle Loading History"
        headers = ['Date', 'Vehicle', 'Product', 'Quantity', 'Notes']
        ws.append(headers)
        for col in range(1, 6):
            ws.cell(row=1, column=col).font = Font(bold=True)
        for load in loads:
            ws.append([
                load.loaded_at.strftime('%Y-%m-%d %H:%M'),
                load.vehicle.vehicle_number,
                load.product.name,
                float(load.quantity),
                load.notes or '',
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Vehicle_Loading_History_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    vehicles = Vehicle.objects.filter(is_active=True)

    context = {
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
        'start_date_obj': start_date,   # ✅ used by template date badge
        'end_date_obj': end_date,       # ✅ used by template date badge
        'loads': loads,
        'total_loads': total_loads,
        'total_quantity': total_quantity,
        'vehicles': vehicles,
        'selected_vehicle': vehicle_id,
        'today': today,
    }
    return render(request, 'core/vehicle_loading_history_report.html', context)


@login_required
@permission_required('view_reports')
def vehicle_transfer_history_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    source_vehicle_id = request.GET.get('source_vehicle', '')
    dest_vehicle_id = request.GET.get('dest_vehicle', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today
        end_date_obj = today

    transfers = StockTransfer.objects.filter(
        transfer_date__date__gte=start_date_obj,
        transfer_date__date__lte=end_date_obj
    ).select_related('source_vehicle', 'destination_vehicle', 'product', 'transferred_by')

    if source_vehicle_id and source_vehicle_id.isdigit():
        transfers = transfers.filter(source_vehicle_id=int(source_vehicle_id))
    if dest_vehicle_id and dest_vehicle_id.isdigit():
        transfers = transfers.filter(destination_vehicle_id=int(dest_vehicle_id))

    total_transfers = transfers.count()
    total_quantity = transfers.aggregate(total=Sum('quantity'))['total'] or Decimal('0')

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Vehicle Transfer History"
        headers = ['Date', 'From Vehicle', 'To Vehicle', 'Product', 'Quantity', 'Transferred By', 'Reason', 'Notes']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)
        for t in transfers:
            ws.append([
                t.transfer_date.strftime('%Y-%m-%d %H:%M'),
                t.source_vehicle.vehicle_number,
                t.destination_vehicle.vehicle_number,
                t.product.name,
                float(t.quantity),
                t.transferred_by.username if t.transferred_by else '',
                t.get_reason_display(),
                t.notes or '',
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Vehicle_Transfer_History_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    vehicles = Vehicle.objects.filter(is_active=True)
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'transfers': transfers,
        'total_transfers': total_transfers,
        'total_quantity': total_quantity,
        'vehicles': vehicles,
        'selected_source': source_vehicle_id,
        'selected_dest': dest_vehicle_id,
        'today': today,
    }
    return render(request, 'core/vehicle_transfer_history_report.html', context)


@login_required
@permission_required('view_reports')
def purchase_products_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    supplier_id = request.GET.get('supplier', '')
    product_id = request.GET.get('product', '')
    category_id = request.GET.get('category', '')
    bill_type = request.GET.get('bill_type', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today

    # Base queryset
    items = PurchaseItem.objects.filter(
        purchase__purchase_date__gte=start_date_obj,
        purchase__purchase_date__lte=end_date_obj
    ).select_related('purchase', 'purchase__supplier', 'product', 'product__category')

    if supplier_id and supplier_id.isdigit():
        items = items.filter(purchase__supplier_id=int(supplier_id))
    if product_id and product_id.isdigit():
        items = items.filter(product_id=int(product_id))
    if category_id and category_id.isdigit():
        items = items.filter(product__category_id=int(category_id))

    total_qty = items.aggregate(total=Sum('quantity'))['total'] or Decimal('0')
    total_cost = items.aggregate(total=Sum('total'))['total'] or Decimal('0')
    total_invoices = items.values('purchase_id').distinct().count()
    suppliers_used = items.values('purchase__supplier_id').distinct().count()

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Purchase Products History"
        headers = ['Date', 'Invoice No', 'Supplier', 'Product', 'Category', 'Qty', 'Unit Price', 'Total Cost','VAT?', 'FOC?']
        ws.append(headers)
        for col in range(1, 10):
            ws.cell(row=1, column=col).font = Font(bold=True)
        for item in items:
            ws.append([
                item.purchase.purchase_date.strftime('%Y-%m-%d'),
                item.purchase.invoice_no,
                item.purchase.supplier.name,
                item.product.name,
                item.product.category.name if item.product.category else '',
                float(item.quantity),
                float(item.cost_price),
                float(item.total),
                'Yes' if item.purchase.is_vat_bill else 'No', 
                'Yes' if item.is_foc else 'No',
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Purchase_Products_History_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    suppliers = Supplier.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    categories = Category.objects.filter(is_active=True)
    if bill_type == 'VAT':
        items = items.filter(purchase__is_vat_bill=True)
    elif bill_type == 'NON_VAT':
        items = items.filter(purchase__is_vat_bill=False)

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'items': items,
        'total_qty': total_qty,
        'total_cost': total_cost,
        'total_invoices': total_invoices,
        'suppliers_used': suppliers_used,
        'suppliers': suppliers,
        'products': products,
        'categories': categories,
        'selected_supplier': supplier_id,
        'selected_product': product_id,
        'selected_category': category_id,
        'selected_bill_type': bill_type,
    }
    return render(request, 'core/purchase_products_report.html', context)


@login_required
@permission_required('view_reports')
def purchase_foc_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    supplier_id = request.GET.get('supplier', '')
    product_id = request.GET.get('product', '')
    category_id = request.GET.get('category', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today

    # Only FOC items
    items = PurchaseItem.objects.filter(
        is_foc=True,
        purchase__purchase_date__gte=start_date_obj,
        purchase__purchase_date__lte=end_date_obj
    ).select_related('purchase', 'purchase__supplier', 'product', 'product__category')

    if supplier_id and supplier_id.isdigit():
        items = items.filter(purchase__supplier_id=int(supplier_id))
    if product_id and product_id.isdigit():
        items = items.filter(product_id=int(product_id))
    if category_id and category_id.isdigit():
        items = items.filter(product__category_id=int(category_id))

    total_foc_qty = items.aggregate(total=Sum('quantity'))['total'] or Decimal('0')
    total_foc_value = items.aggregate(total=Sum('total'))['total'] or Decimal('0')
    suppliers_with_foc = items.values('purchase__supplier_id').distinct().count()
    unique_foc_products = items.values('product_id').distinct().count()

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "FOC Products Received"
        headers = ['Date', 'Invoice No', 'Supplier', 'Product', 'Category', 'Qty', 'Unit Value', 'Total FOC Value']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)
        for item in items:
            ws.append([
                item.purchase.purchase_date.strftime('%Y-%m-%d'),
                item.purchase.invoice_no,
                item.purchase.supplier.name,
                item.product.name,
                item.product.category.name if item.product.category else '',
                float(item.quantity),
                float(item.cost_price),
                float(item.total),
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="FOC_Products_Received_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    suppliers = Supplier.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    categories = Category.objects.filter(is_active=True)

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'items': items,
        'total_foc_qty': total_foc_qty,
        'total_foc_value': total_foc_value,
        'suppliers_with_foc': suppliers_with_foc,
        'unique_foc_products': unique_foc_products,
        'suppliers': suppliers,
        'products': products,
        'categories': categories,
        'selected_supplier': supplier_id,
        'selected_product': product_id,
        'selected_category': category_id,
    }
    return render(request, 'core/purchase_foc_report.html', context)


@login_required
@permission_required('view_reports')
def monthly_purchase_report(request):
    from datetime import date
    from decimal import Decimal
    from django.db.models import Sum

    today = date.today()
    year = request.GET.get('year', str(today.year))
    supplier_id = request.GET.get('supplier', '')
    category_id = request.GET.get('category', '')

    try:
        year_int = int(year)
    except ValueError:
        year_int = today.year

    purchases = Purchase.objects.filter(
        purchase_date__year=year_int,
        status__in=['RECEIVED', 'COMPLETED']
    ).select_related('supplier')

    if supplier_id and supplier_id.isdigit():
        purchases = purchases.filter(supplier_id=int(supplier_id))
    if category_id and category_id.isdigit():
        purchases = purchases.filter(items__product__category_id=int(category_id)).distinct()

    monthly_data = []
    for month in range(1, 13):
        month_purchases = purchases.filter(purchase_date__month=month)
        if month_purchases.exists():
            total_qty = PurchaseItem.objects.filter(purchase__in=month_purchases).aggregate(total=Sum('quantity'))['total'] or Decimal('0')
            total_cost = PurchaseItem.objects.filter(purchase__in=month_purchases).aggregate(total=Sum('total'))['total'] or Decimal('0')
            foc_qty = PurchaseItem.objects.filter(purchase__in=month_purchases, is_foc=True).aggregate(total=Sum('quantity'))['total'] or Decimal('0')
            foc_value = PurchaseItem.objects.filter(purchase__in=month_purchases, is_foc=True).aggregate(total=Sum('total'))['total'] or Decimal('0')
            invoices = month_purchases.count()
            suppliers = month_purchases.values('supplier_id').distinct().count()
            avg_cost = total_cost / invoices if invoices > 0 else Decimal('0')
        else:
            total_qty = total_cost = foc_qty = foc_value = avg_cost = Decimal('0')
            invoices = suppliers = 0

        monthly_data.append({
            'month': month,
            'invoices': invoices,
            'total_qty': total_qty,
            'total_cost': total_cost,
            'foc_qty': foc_qty,
            'foc_value': foc_value,
            'suppliers': suppliers,
            'avg_cost': avg_cost,
        })

    total_invoices = sum(m['invoices'] for m in monthly_data)
    total_cost_all = sum(m['total_cost'] for m in monthly_data)
    total_foc_value_all = sum(m['foc_value'] for m in monthly_data)

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Monthly Purchase Report"
        headers = ['Month', 'Invoices', 'Total Qty', 'Total Cost', 'FOC Qty', 'FOC Value', 'Suppliers', 'Avg Cost/Invoice']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)
        for data in monthly_data:
            ws.append([
                f"{year_int}-{data['month']:02d}",
                data['invoices'],
                float(data['total_qty']),
                float(data['total_cost']),
                float(data['foc_qty']),
                float(data['foc_value']),
                data['suppliers'],
                float(data['avg_cost']),
            ])
        ws.append([])
        ws.append(['TOTAL', total_invoices, '', float(total_cost_all), '', float(total_foc_value_all), '', ''])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Monthly_Purchase_Report_{year_int}.xlsx"'
        wb.save(response)
        return response

    suppliers = Supplier.objects.filter(is_active=True)
    categories = Category.objects.filter(is_active=True)
    years = Purchase.objects.dates('purchase_date', 'year').values_list('purchase_date__year', flat=True).distinct()
    years = sorted(list(years), reverse=True)

    context = {
        'year': year_int,
        'years': years,
        'suppliers': suppliers,
        'categories': categories,
        'selected_supplier': supplier_id,
        'selected_category': category_id,
        'monthly_data': monthly_data,
        'total_invoices': total_invoices,
        'total_cost_all': total_cost_all,
        'total_foc_value_all': total_foc_value_all,
    }
    return render(request, 'core/monthly_purchase_report.html', context)


@login_required
@permission_required('view_reports')
def sales_credit_report(request):
    try:
        today = date.today()
        
        # ✅ FIX: Default to empty strings instead of current month
        start_date = request.GET.get('start_date', '')
        end_date = request.GET.get('end_date', '')
        vehicle_id = request.GET.get('vehicle', '')

        start_date_obj = None
        end_date_obj = None
        
        if start_date:
            try:
                start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
            except ValueError:
                pass
        if end_date:
            try:
                end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
            except ValueError:
                pass

        # Base queryset
        credit_payments = Payment.objects.filter(type='Credit', bill__status='COMPLETED')
        
        # Apply date filters ONLY if dates were provided
        if start_date_obj:
            credit_payments = credit_payments.filter(bill__date__gte=start_date_obj)
        if end_date_obj:
            credit_payments = credit_payments.filter(bill__date__lte=end_date_obj)

        credit_bill_ids = credit_payments.values_list('bill_id', flat=True).distinct()

        # ✅ FIX: Order by date ascending (oldest first)
        bills = SalesBill.objects.filter(id__in=credit_bill_ids).select_related('vehicle', 'rep').order_by('date', 'created_at')
        
        if vehicle_id and vehicle_id.isdigit():
            bills = bills.filter(vehicle_id=int(vehicle_id))

        # Get selected vehicle object for display
        selected_vehicle_obj = None
        if vehicle_id and vehicle_id.isdigit():
            try:
                selected_vehicle_obj = Vehicle.objects.get(id=vehicle_id)
            except Vehicle.DoesNotExist:
                pass

        # Process bills
        bill_data = []
        total_credit_sales = Decimal('0')
        total_outstanding = Decimal('0')
        total_paid = Decimal('0')
        customers_set = set()

        for bill in bills:
            paid_amount = bill.payments.exclude(type='Credit').aggregate(total=Sum('amount'))['total'] or Decimal('0')
            outstanding = bill.net_total - paid_amount
            
            if outstanding <= Decimal('0.01'):
                continue
                
            total_credit_sales += bill.net_total
            total_outstanding += outstanding
            total_paid += paid_amount
            customers_set.add(bill.shop_name or bill.shop_code or 'N/A')

            # Collection status
            collection = CreditCollection.objects.filter(sales_bill=bill).first()
            collection_status = collection.status if collection else 'PENDING'
            collection_rep = collection.rep.name if collection and collection.rep else None

            age_days = (today - bill.date).days

            bill_data.append({
                'bill': bill,
                'paid': paid_amount,
                'outstanding': outstanding,
                'collection_status': collection_status,
                'collection_rep': collection_rep,
                'age_days': age_days,
            })

        total_customers = len(customers_set)

        # Group by vehicle
        vehicle_summary = {}
        for item in bill_data:
            vehicle = item['bill'].vehicle
            v_key = vehicle.id if vehicle else None
            if v_key not in vehicle_summary:
                vehicle_summary[v_key] = {
                    'vehicle': vehicle,
                    'total_bills': 0,
                    'total_sales': Decimal('0'),
                    'total_paid': Decimal('0'),
                    'total_outstanding': Decimal('0'),
                    'bills': [],
                    'oldest_date': item['bill'].date # ✅ Track oldest date
                }
            vehicle_summary[v_key]['total_bills'] += 1
            vehicle_summary[v_key]['total_sales'] += item['bill'].net_total
            vehicle_summary[v_key]['total_paid'] += item['paid']
            vehicle_summary[v_key]['total_outstanding'] += item['outstanding']
            vehicle_summary[v_key]['bills'].append(item)
            
            # ✅ Update oldest date for this vehicle
            if item['bill'].date < vehicle_summary[v_key]['oldest_date']:
                vehicle_summary[v_key]['oldest_date'] = item['bill'].date

        # ✅ Calculate Rate & Sort summary list by oldest date
        vehicle_summary_list = []
        for key, data in vehicle_summary.items():
            rate = (data['total_paid'] / data['total_sales'] * 100) if data['total_sales'] > 0 else 0
            data['rate'] = rate # ✅ Fix: Add rate to the dictionary
            vehicle_summary_list.append(data)

        vehicle_summary_list = sorted(vehicle_summary_list, key=lambda x: x['oldest_date'])

        # If a specific vehicle is selected, show detailed bills
        show_detail = bool(vehicle_id and vehicle_id.isdigit())

        # Excel export
        if request.GET.get('export') == 'xlsx':
            wb = Workbook()
            ws = wb.active
            ws.title = "Sales Credit Report"

            if show_detail:
                headers = ['Invoice', 'Date', 'Customer', 'Vehicle', 'Total Amount', 'Paid', 'Outstanding', 'Collection Status']
                ws.append(headers)
                for col in range(1, 9):
                    ws.cell(row=1, column=col).font = Font(bold=True)
                for item in bill_data:
                    ws.append([
                        item['bill'].invoice_no,
                        item['bill'].date.strftime('%Y-%m-%d'),
                        item['age_days'],
                        item['bill'].shop_name or 'N/A',
                        item['bill'].vehicle.vehicle_number if item['bill'].vehicle else 'N/A',
                        float(item['bill'].net_total),
                        float(item['paid']),
                        float(item['outstanding']),
                        item['collection_status'],
                    ])
            else:
                headers = ['Vehicle', 'Total Bills', 'Total Sales', 'Total Paid', 'Total Outstanding', 'Collection Rate %']
                ws.append(headers)
                for col in range(1, 7):
                    ws.cell(row=1, column=col).font = Font(bold=True)
                
                for data in vehicle_summary_list:
                    ws.append([
                        data['vehicle'].vehicle_number if data['vehicle'] else 'Unassigned',
                        data['total_bills'],
                        float(data['total_sales']),
                        float(data['total_paid']),
                        float(data['total_outstanding']),
                        f"{data['rate']:.1f}%",
                    ])

            for col in ws.columns:
                max_len = 0
                col_letter = col[0].column_letter
                for cell in col:
                    if cell.value:
                        max_len = max(max_len, len(str(cell.value)))
                ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="Sales_Credit_Report.xlsx"'
            wb.save(response)
            return response

        vehicles = Vehicle.objects.filter(is_active=True)

        context = {
            'start_date': start_date,
            'end_date': end_date,
            'vehicles': vehicles,
            'selected_vehicle': vehicle_id,
            'selected_vehicle_obj': selected_vehicle_obj,
            'show_detail': show_detail,
            'bill_data': bill_data,
            'vehicle_summary_list': vehicle_summary_list,
            'total_credit_sales': total_credit_sales,
            'total_outstanding': total_outstanding,
            'total_paid': total_paid,
            'total_customers': total_customers,
            'total_bills': len(bill_data),
            'today': today,
        }
        return render(request, 'core/sales_credit_report.html', context)
    
    except Exception as e:
        import traceback
        print(f"ERROR in sales_credit_report: {e}")
        print(traceback.format_exc())
        return HttpResponse(f"<h1>Error</h1><p>{e}</p><pre>{traceback.format_exc()}</pre>", status=500)


@login_required
@permission_required('view_reports')
def credit_purchase_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    supplier_id = request.GET.get('supplier', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today

    # Get all purchases with payment status = CREDIT (not fully paid)
    purchases = Purchase.objects.filter(
        purchase_date__gte=start_date_obj,
        purchase_date__lte=end_date_obj,
        payment_status='CREDIT',
        status__in=['RECEIVED', 'COMPLETED']
    ).select_related('supplier', 'rep')

    if supplier_id and supplier_id.isdigit():
        purchases = purchases.filter(supplier_id=int(supplier_id))

    # Calculate outstanding for each purchase
    purchase_data = []
    total_credit_amount = Decimal('0')
    total_paid_amount = Decimal('0')
    total_outstanding = Decimal('0')

    for purchase in purchases:
        outstanding = purchase.total - purchase.paid_amount
        purchase_data.append({
            'purchase': purchase,
            'outstanding': outstanding,
        })
        total_credit_amount += purchase.total
        total_paid_amount += purchase.paid_amount
        total_outstanding += outstanding

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Credit Purchase Report"

        headers = ['Date', 'Invoice No', 'Supplier', 'PO Number', 'Total Amount', 'Paid', 'Outstanding', 'Due Date']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=1, column=col).font = Font(bold=True)

        for item in purchase_data:
            p = item['purchase']
            ws.append([
                p.purchase_date.strftime('%Y-%m-%d'),
                p.invoice_no,
                p.supplier.name,
                p.po_number or '',
                float(p.total),
                float(p.paid_amount),
                float(item['outstanding']),
                p.due_date.strftime('%Y-%m-%d') if p.due_date else '',
            ])

        # Add total row
        ws.append([])
        ws.append(['TOTALS', '', '', '', float(total_credit_amount), float(total_paid_amount), float(total_outstanding), ''])
        for col in range(1, 9):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Credit_Purchase_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    # Suppliers for filter
    suppliers = Supplier.objects.filter(is_active=True)

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'suppliers': suppliers,
        'selected_supplier': supplier_id,
        'purchase_data': purchase_data,
        'total_credit_amount': total_credit_amount,
        'total_paid_amount': total_paid_amount,
        'total_outstanding': total_outstanding,
        'total_purchases': len(purchase_data),
        'today': today,
    }
    return render(request, 'core/credit_purchase_report.html', context)


@login_required
@permission_required('view_reports')
def expense_by_vehicle_summary_report(request):

    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    category_filter = request.GET.get('category', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today

    # Base queryset
    expenses = Expense.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    )

    if category_filter:
        expenses = expenses.filter(category=category_filter)

    # Get all vehicles with expenses
    vehicle_ids = expenses.values_list('vehicle_id', flat=True).distinct()
    vehicles = Vehicle.objects.filter(id__in=vehicle_ids)

    # Build vehicle-wise data
    vehicle_data = []
    total_expenses = Decimal('0')
    expense_categories = set()

    for vehicle in vehicles:
        veh_expenses = expenses.filter(vehicle=vehicle)
        veh_total = veh_expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
        total_expenses += veh_total

        # Category breakdown for this vehicle
        category_breakdown = {}
        for cat in Expense.CATEGORY_CHOICES:
            cat_key = cat[0]
            cat_total = veh_expenses.filter(category=cat_key).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            if cat_total > 0:
                category_breakdown[cat_key] = cat_total
                expense_categories.add(cat_key)

        vehicle_data.append({
            'vehicle': vehicle,
            'total': veh_total,
            'categories': category_breakdown,
        })

    # Include unassigned expenses (vehicle=None)
    unassigned_expenses = expenses.filter(vehicle__isnull=True)
    if unassigned_expenses.exists():
        veh_total = unassigned_expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
        total_expenses += veh_total
        category_breakdown = {}
        for cat in Expense.CATEGORY_CHOICES:
            cat_key = cat[0]
            cat_total = unassigned_expenses.filter(category=cat_key).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            if cat_total > 0:
                category_breakdown[cat_key] = cat_total
                expense_categories.add(cat_key)
        vehicle_data.append({
            'vehicle': None,
            'total': veh_total,
            'categories': category_breakdown,
        })

    # Sort by total descending
    vehicle_data.sort(key=lambda x: x['total'], reverse=True)

    # Build category totals for the footer
    category_totals = {}
    for cat in expense_categories:
        cat_total = expenses.filter(category=cat).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        category_totals[cat] = cat_total

    # Prepare a list of categories for the template header
    sorted_categories = sorted(expense_categories)
    # Build a list of category display names
    category_display_names = {cat[0]: cat[1] for cat in Expense.CATEGORY_CHOICES}

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Expense by Vehicle Summary"

        headers = ['Vehicle', 'Driver']
        for cat in sorted_categories:
            headers.append(category_display_names.get(cat, cat))
        headers.append('Total')

        ws.append(headers)
        for col in range(1, len(headers) + 1):
            ws.cell(row=1, column=col).font = Font(bold=True)

        for item in vehicle_data:
            vehicle_name = item['vehicle'].vehicle_number if item['vehicle'] else 'Unassigned'
            driver_name = item['vehicle'].driver_name if item['vehicle'] else ''
            row = [vehicle_name, driver_name]
            for cat in sorted_categories:
                row.append(float(item['categories'].get(cat, 0)))
            row.append(float(item['total']))
            ws.append(row)

        # Grand total row
        total_row = ['GRAND TOTAL', '']
        for cat in sorted_categories:
            total_row.append(float(category_totals.get(cat, 0)))
        total_row.append(float(total_expenses))
        ws.append(total_row)
        for col in range(1, len(total_row) + 1):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Expense_by_Vehicle_Summary_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    # For the template, we'll pass the data ready to display without custom filters
    # We'll build a list of rows with category values in the same order as sorted_categories
    vehicle_rows = []
    for item in vehicle_data:
        cat_values = []
        for cat in sorted_categories:
            cat_values.append(item['categories'].get(cat, 0))
        vehicle_rows.append({
            'vehicle': item['vehicle'],
            'total': item['total'],
            'cat_values': cat_values,
        })

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'vehicle_rows': vehicle_rows,
        'category_names': [category_display_names.get(cat, cat) for cat in sorted_categories],
        'category_totals_values': [category_totals.get(cat, 0) for cat in sorted_categories],
        'total_expenses': total_expenses,
        'total_vehicles': len(vehicle_data),
        'categories': Expense.CATEGORY_CHOICES,
        'selected_category': category_filter,
        'today': today,
    }
    return render(request, 'core/expense_by_vehicle_summary_report.html', context)


@login_required
@permission_required('view_reports')
def expense_by_employee_summary_report(request):
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    category_filter = request.GET.get('category', '')

    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today

    # Base queryset
    expenses = Expense.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    )

    if category_filter:
        expenses = expenses.filter(category=category_filter)

    # Get all employees with expenses
    employee_ids = expenses.values_list('employee_id', flat=True).distinct()
    employees = Employee.objects.filter(id__in=employee_ids)

    # Build employee-wise data
    employee_data = []
    total_expenses = Decimal('0')
    expense_categories = set()

    for employee in employees:
        emp_expenses = expenses.filter(employee=employee)
        emp_total = emp_expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
        total_expenses += emp_total

        # Category breakdown for this employee
        category_breakdown = {}
        for cat in Expense.CATEGORY_CHOICES:
            cat_key = cat[0]
            cat_total = emp_expenses.filter(category=cat_key).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            if cat_total > 0:
                category_breakdown[cat_key] = cat_total
                expense_categories.add(cat_key)

        employee_data.append({
            'employee': employee,
            'total': emp_total,
            'categories': category_breakdown,
        })

    # Also include expenses with no employee (unassigned)
    unassigned_expenses = expenses.filter(employee__isnull=True)
    if unassigned_expenses.exists():
        emp_total = unassigned_expenses.aggregate(total=Sum('amount'))['total'] or Decimal('0')
        total_expenses += emp_total
        category_breakdown = {}
        for cat in Expense.CATEGORY_CHOICES:
            cat_key = cat[0]
            cat_total = unassigned_expenses.filter(category=cat_key).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            if cat_total > 0:
                category_breakdown[cat_key] = cat_total
                expense_categories.add(cat_key)
        employee_data.append({
            'employee': None,  # Unassigned
            'total': emp_total,
            'categories': category_breakdown,
        })

    # Sort by total descending
    employee_data.sort(key=lambda x: x['total'], reverse=True)

    # Category totals across all employees
    category_totals = {}
    for cat in expense_categories:
        cat_total = expenses.filter(category=cat).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        category_totals[cat] = cat_total

    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Expense by Employee Summary"

        # Headers
        headers = ['Employee', 'Position']
        sorted_categories = sorted(expense_categories)
        for cat in sorted_categories:
            display_name = dict(Expense.CATEGORY_CHOICES).get(cat, cat)
            headers.append(display_name)
        headers.append('Total')

        ws.append(headers)
        for col in range(1, len(headers) + 1):
            ws.cell(row=1, column=col).font = Font(bold=True)

        # Data rows
        for item in employee_data:
            emp_name = item['employee'].name if item['employee'] else 'Unassigned'
            emp_position = item['employee'].get_position_display() if item['employee'] else ''
            row = [emp_name, emp_position]
            for cat in sorted_categories:
                row.append(float(item['categories'].get(cat, 0)))
            row.append(float(item['total']))
            ws.append(row)

        # Grand total row
        total_row = ['GRAND TOTAL', '']
        for cat in sorted_categories:
            total_row.append(float(category_totals.get(cat, 0)))
        total_row.append(float(total_expenses))
        ws.append(total_row)
        for col in range(1, len(total_row) + 1):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Expense_by_Employee_Summary_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    # All categories for filter dropdown
    categories = Expense.CATEGORY_CHOICES

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'employee_data': employee_data,
        'category_totals': category_totals,
        'total_expenses': total_expenses,
        'expense_categories': sorted(expense_categories),
        'categories': categories,
        'selected_category': category_filter,
        'total_employees': len(employee_data),
        'today': today,
    }
    return render(request, 'core/expense_by_employee_summary_report.html', context)


@login_required
@permission_required('load_vehicle')
def unload_vehicle(request):
    vehicles = Vehicle.objects.filter(is_active=True)
    selected_vehicle_id = request.GET.get('vehicle') or request.POST.get('vehicle')
    
    selected_vehicle = None
    product_list = []
    
    if selected_vehicle_id and selected_vehicle_id.isdigit():
        try:
            selected_vehicle = Vehicle.objects.get(id=selected_vehicle_id)
            vehicle_stocks = VehicleStock.objects.filter(vehicle=selected_vehicle).select_related('product')
            vehicle_stock_dict = {vs.product_id: vs for vs in vehicle_stocks}
            
            for product in Product.objects.filter(is_active=True).order_by('name'):
                stock_obj = vehicle_stock_dict.get(product.id)
                product_list.append({
                    'product': product,
                    'vehicle_stock': stock_obj.quantity if stock_obj else 0,
                    'is_on_vehicle': stock_obj is not None and stock_obj.quantity > 0
                })
        except Vehicle.DoesNotExist:
            pass

    if request.method == 'POST':
        vehicle_id = request.POST.get('vehicle')
        if not vehicle_id or not vehicle_id.isdigit():
            messages.error(request, 'Please select a vehicle.')
            return redirect('/unload/')

        vehicle = get_object_or_404(Vehicle, id=vehicle_id)

        # ✅ Parse the date from the POST request
        date_str = request.POST.get('date')
        if date_str:
            try:
                date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                date_obj = date.today()
        else:
            date_obj = date.today()
        
        try:
            with transaction.atomic():
                unloaded_count = 0
                for item in product_list:
                    product = item['product']
                    quantity_key = f'qty_{product.id}'
                    quantity_str = request.POST.get(quantity_key, '0')
                    
                    try:
                        quantity = Decimal(quantity_str)
                    except:
                        quantity = Decimal('0')
                    
                    if quantity > 0:
                        vehicle_stock = VehicleStock.objects.filter(vehicle=vehicle, product=product).first()
                        if not vehicle_stock or vehicle_stock.quantity < quantity:
                            messages.error(request, f'❌ Not enough stock on vehicle for {product.name}. Available: {vehicle_stock.quantity if vehicle_stock else 0}')
                            return render(request, 'core/unload_vehicle.html', {
                                'vehicles': vehicles,
                                'selected_vehicle': vehicle,
                                'product_list': product_list,
                                'today': date.today()
                            })
                        
                        vehicle_stock.quantity -= quantity
                        if vehicle_stock.quantity == 0:
                            vehicle_stock.delete()
                        else:
                            vehicle_stock.save()
                        
                        warehouse_stock, created = WarehouseStock.objects.get_or_create(
                            product=product,
                            defaults={'quantity': 0}
                        )
                        warehouse_stock.quantity += quantity
                        warehouse_stock.save()
                        
                        # ✅ Save the StockMovementLog with the selected date
                        StockMovementLog.objects.create(
                            vehicle=vehicle,
                            product=product,
                            quantity=quantity,
                            movement_type='UNLOAD',
                            date=date_obj,
                            performed_by=request.user,
                            notes="Unloaded to warehouse"
                        )
                        
                        unloaded_count += 1
                
                if unloaded_count == 0:
                    messages.warning(request, 'No products were unloaded. Please enter quantities.')
                else:
                    messages.success(request, f'✅ Successfully unloaded {unloaded_count} product(s) from {vehicle.vehicle_number} on {date_obj}')
                return redirect('/unload/')
        except Exception as e:
            logger.error(f"Unload Vehicle error: {e}")
            messages.error(request, f'❌ Error: {str(e)}')
            return render(request, 'core/unload_vehicle.html', {
                'vehicles': vehicles,
                'selected_vehicle': vehicle,
                'product_list': product_list,
                'today': date.today()
            })

    return render(request, 'core/unload_vehicle.html', {
        'vehicles': vehicles,
        'selected_vehicle': selected_vehicle,
        'product_list': product_list,
        'today': date.today()
    })


@login_required
@permission_required('view_vehicles')
def stock_movement_log(request):
    from datetime import datetime
    
    logs = StockMovementLog.objects.all().select_related('vehicle', 'product', 'performed_by').order_by('-date', '-created_at')
    
    # Get filters
    vehicle_id = request.GET.get('vehicle', '')
    start_date_str = request.GET.get('start_date', '')
    end_date_str = request.GET.get('end_date', '')
    
    # ✅ Apply Vehicle Filter
    if vehicle_id and vehicle_id.isdigit():
        logs = logs.filter(vehicle_id=int(vehicle_id))
        
    # ✅ Apply Date Filters
    if start_date_str:
        try:
            start_date_obj = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            logs = logs.filter(date__gte=start_date_obj) # Changed from created_at__date
        except ValueError:
            pass
            
    if end_date_str:
        try:
            end_date_obj = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            logs = logs.filter(date__lte=end_date_obj) # Changed from created_at__date
        except ValueError:
            pass
    
    context = {
        'logs': logs,
        'vehicles': Vehicle.objects.filter(is_active=True),
        'selected_vehicle': vehicle_id,
        'start_date': start_date_str,
        'end_date': end_date_str,
        'start_date_obj': start_date_obj if start_date_str else None,
        'end_date_obj': end_date_obj if end_date_str else None,
    }
    return render(request, 'core/stock_movement_log.html', context)

@login_required
@permission_required('manage_products')
def add_product_price(request):
    """Add a new price version for a product."""
    
    # Only accept POST requests
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed. Use POST.'}, status=405)
    
    try:
        # Get data from POST
        product_id = request.POST.get('product_id')
        price_type = request.POST.get('price_type')  # 'cost' or 'selling'
        amount_str = request.POST.get('amount')
        effective_date_str = request.POST.get('effective_date')

        # ===== VALIDATE REQUIRED FIELDS =====
        if not product_id:
            return JsonResponse({'error': 'Product ID is required'}, status=400)
        
        if not price_type or price_type not in ['cost', 'selling']:
            return JsonResponse({'error': 'Price type must be "cost" or "selling"'}, status=400)
        
        if not amount_str:
            return JsonResponse({'error': 'Amount is required'}, status=400)

        # ===== VALIDATE AMOUNT =====
        try:
            amount = Decimal(amount_str)
        except:
            return JsonResponse({'error': 'Invalid amount format. Please enter a valid number.'}, status=400)

        if amount <= 0:
            return JsonResponse({'error': 'Amount must be greater than zero'}, status=400)

        # ===== GET PRODUCT =====
        try:
            product = Product.objects.get(id=product_id)
        except Product.DoesNotExist:
            return JsonResponse({'error': 'Product not found'}, status=404)

        # ===== PARSE EFFECTIVE DATE =====
        if effective_date_str:
            try:
                effective_date = datetime.strptime(effective_date_str, '%Y-%m-%d').date()
            except ValueError:
                return JsonResponse({'error': 'Invalid date format. Use YYYY-MM-DD.'}, status=400)
        else:
            effective_date = date.today()

        # ===== CREATE THE PRICE =====
        # Archive the currently active price of this type
        product.prices.filter(price_type=price_type, is_active=True).update(is_active=False)

        # Create the new price
        new_price = ProductPrice.objects.create(
            product=product,
            price_type=price_type,
            amount=amount,
            effective_date=effective_date,
            is_active=True
        )

        # Update the denormalized fields on the product
        if price_type == 'cost':
            product.cost_price = amount
        else:
            product.selling_price = amount
        product.save()

        logger.info(f"Price added: {price_type} = {amount} for product {product.name} (ID: {product.id})")

        # ===== RETURN SUCCESS =====
        return JsonResponse({
            'success': True,
            'price': {
                'id': new_price.id,
                'amount': float(new_price.amount),
                'effective_date': new_price.effective_date.strftime('%Y-%m-%d'),
                'is_active': new_price.is_active
            }
        })

    except Exception as e:
        logger.error(f"Error adding product price: {e}")
        return JsonResponse({'error': f'Server error: {str(e)}'}, status=500)


@login_required
@permission_required('manage_products')
def edit_product_price(request):
    """Edit an existing price version (amount and effective_date only)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed. Use POST.'}, status=405)

    try:
        price_id = request.POST.get('price_id')
        amount_str = request.POST.get('amount')
        effective_date_str = request.POST.get('effective_date', '').strip()

        if not price_id:
            return JsonResponse({'error': 'Price ID is required'}, status=400)
        if not amount_str:
            return JsonResponse({'error': 'Amount is required'}, status=400)

        try:
            amount = Decimal(amount_str)
        except Exception:
            return JsonResponse({'error': 'Invalid amount format.'}, status=400)
        if amount <= 0:
            return JsonResponse({'error': 'Amount must be greater than zero.'}, status=400)

        try:
            price = ProductPrice.objects.select_related('product').get(id=int(price_id))
        except (ValueError, ProductPrice.DoesNotExist):
            return JsonResponse({'error': 'Price not found'}, status=404)

        if effective_date_str:
            try:
                price.effective_date = datetime.strptime(effective_date_str, '%Y-%m-%d').date()
            except ValueError:
                return JsonResponse({'error': 'Invalid date format. Use YYYY-MM-DD.'}, status=400)

        price.amount = amount
        price.save()

        # Sync denormalized product field if this price is currently active
        if price.is_active:
            product = price.product
            if price.price_type == 'cost':
                product.cost_price = amount
            else:
                product.selling_price = amount
            product.save()

        return JsonResponse({
            'success': True,
            'price': {
                'id': price.id,
                'amount': float(price.amount),
                'effective_date': price.effective_date.strftime('%Y-%m-%d'),
                'is_active': price.is_active,
            }
        })
    except Exception as e:
        logger.error(f"edit_product_price error: {e}")
        return JsonResponse({'error': f'Server error: {str(e)}'}, status=500)


@login_required
@permission_required('manage_products')
def delete_product_price(request):
    """Delete a price version."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed. Use POST.'}, status=405)

    try:
        price_id = request.POST.get('price_id')
        if not price_id:
            return JsonResponse({'error': 'Price ID is required'}, status=400)

        try:
            price = ProductPrice.objects.select_related('product').get(id=int(price_id))
        except (ValueError, ProductPrice.DoesNotExist):
            return JsonResponse({'error': 'Price not found'}, status=404)

        product = price.product
        was_active = price.is_active
        price_type = price.price_type

        # Safety: can't delete the only remaining price of this type
        remaining = product.prices.filter(price_type=price_type).exclude(id=price.id).count()
        if remaining == 0:
            return JsonResponse(
                {'error': 'Cannot delete the only remaining price of this type.'},
                status=400
            )

        price.delete()

        # If the deleted price was active, promote the next most recent one
        if was_active:
            replacement = product.prices.filter(price_type=price_type).order_by('-effective_date', '-id').first()
            if replacement:
                replacement.is_active = True
                replacement.save()
                if price_type == 'cost':
                    product.cost_price = replacement.amount
                else:
                    product.selling_price = replacement.amount
                product.save()

        return JsonResponse({'success': True})
    except Exception as e:
        logger.error(f"delete_product_price error: {e}")
        return JsonResponse({'error': f'Server error: {str(e)}'}, status=500)


@login_required
@permission_required('manage_products')
def set_active_price(request):
    """Set a specific price version as active."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    price_id = request.POST.get('price_id')
    if not price_id:
        return JsonResponse({'error': 'Price ID is required'}, status=400)
    
    try:
        price = ProductPrice.objects.get(id=price_id)
    except ProductPrice.DoesNotExist:
        return JsonResponse({'error': 'Price not found'}, status=404)
    
    try:
        # Archive all other prices of the same type for this product
        ProductPrice.objects.filter(
            product=price.product,
            price_type=price.price_type,
            is_active=True
        ).exclude(id=price.id).update(is_active=False)
        
        # Set this one active
        price.is_active = True
        price.save()
        
        # Update denormalized field on product
        product = price.product
        if price.price_type == 'cost':
            product.cost_price = price.amount
        else:
            product.selling_price = price.amount
        product.save()
        
        logger.info(f"Price {price.id} set as active for {price.price_type} of {product.name}")
        
        return JsonResponse({
            'success': True,
            'price': {
                'id': price.id,
                'amount': float(price.amount),
                'effective_date': price.effective_date.strftime('%Y-%m-%d'),
                'is_active': price.is_active
            }
        })
        
    except Exception as e:
        logger.error(f"Error setting active price: {e}")
        return JsonResponse({'error': f'Server error: {str(e)}'}, status=500)



def generate_return_no():
    """Generate a unique return number like RET-2026-00001."""
    year = date.today().year
    last = SalesReturn.objects.filter(return_no__startswith=f'RET-{year}-').order_by('-return_no').first()
    if last:
        try:
            last_num = int(last.return_no.split('-')[-1])
            new_num = last_num + 1
        except:
            new_num = 1
    else:
        new_num = 1
    return f'RET-{year}-{new_num:05d}'


@login_required
@permission_required('create_sales')
def create_sales_return(request):
    """Create a new sales return with exchange and settlement."""
    MAX_ITEMS = 20
    
    selected_vehicle = request.GET.get('vehicle') or request.session.get('last_vehicle_id')
    selected_rep = request.GET.get('rep') or request.session.get('last_rep_id')
    
    if request.method == 'POST':

        bill_date_str = request.POST.get('return_date')
        if bill_date_str:
            try:
                bill_date_obj = datetime.strptime(bill_date_str, '%Y-%m-%d').date()
                if is_date_locked(bill_date_obj):
                    messages.error(request, f'❌ Cannot save! Data entry is locked for {bill_date_obj}.')
                    return redirect('/sales/')
            except ValueError:
                pass
        
        form = SalesBillForm(request.POST)

        try:
            with transaction.atomic():
                # ===== HEADER =====
                vehicle_id = request.POST.get('vehicle')
                rep_id = request.POST.get('rep')
                customer_id = request.POST.get('customer')
                shop_name = request.POST.get('shop_name', '').strip()
                shop_code = request.POST.get('shop_code', '').strip()
                return_date_str = request.POST.get('return_date', '')
                return_type = request.POST.get('return_type', 'GOOD')
                return_reason = request.POST.get('return_reason', '') or None
                original_invoice_id = request.POST.get('original_invoice', '')
                settlement_type = request.POST.get('settlement_type', 'CREDIT')
                notes = request.POST.get('notes', '')
                
                if not vehicle_id:
                    messages.error(request, 'Please select a vehicle.')
                    return redirect('/sales-return/')
                
                vehicle = get_object_or_404(Vehicle, id=vehicle_id)
                
                rep = None
                if rep_id and rep_id.isdigit():
                    try:
                        rep = Employee.objects.get(id=rep_id)
                    except Employee.DoesNotExist:
                        pass
                
                customer = None
                if customer_id and customer_id.isdigit():
                    try:
                        customer = Customer.objects.get(id=customer_id)
                        shop_name = customer.name
                        shop_code = customer.code
                    except Customer.DoesNotExist:
                        pass

                # Parse date
                if return_date_str:
                    try:
                        return_date = datetime.strptime(return_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        return_date = date.today()
                else:
                    return_date = date.today()
                
                # Original invoice
                original_invoice = None
                if original_invoice_id and original_invoice_id.isdigit():
                    try:
                        original_invoice = SalesBill.objects.get(id=original_invoice_id)
                    except SalesBill.DoesNotExist:
                        pass

                # ===== CHECK RETURN WINDOW =====
                if original_invoice:
                    settings_obj = SystemSettings.get_settings()
                    days_diff = (return_date - original_invoice.date).days
                    if days_diff > settings_obj.return_window_days:
                        messages.error(
                            request,
                            f'❌ Return window expired. This invoice is {days_diff} days old. '
                            f'Maximum allowed: {settings_obj.return_window_days} days.'
                        )
                        return redirect('/sales-return/')
                
                # ===== CREATE RETURN DOC =====
                return_doc = SalesReturn.objects.create(
                    return_no=generate_return_no(),
                    date=return_date,
                    vehicle=vehicle,
                    rep=rep,
                    customer=customer,
                    shop_name=shop_name,
                    shop_code=shop_code,
                    return_type=return_type,
                    return_reason=return_reason,
                    original_invoice=original_invoice,
                    settlement_type=settlement_type,
                    notes=notes,
                    created_by=request.user,
                )
                
                # ===== PROCESS RETURNED ITEMS =====
                return_value = Decimal('0')
                for i in range(1, MAX_ITEMS + 1):
                    product_id = request.POST.get(f'return_product_{i}')
                    qty_str = request.POST.get(f'return_qty_{i}', '0')
                    rate_str = request.POST.get(f'return_rate_{i}', '0')
                    
                    if not product_id or not qty_str or qty_str == '0':
                        continue
                    
                    try:
                        product = Product.objects.get(id=product_id)
                        qty = Decimal(qty_str)
                        rate = Decimal(rate_str or '0')
                    except Exception:
                        continue
                    
                    total = qty * rate
                    
                    SalesReturnItem.objects.create(
                        return_doc=return_doc,
                        product=product,
                        quantity=qty,
                        rate=rate,
                        total=total,
                    )
                    
                    # ===== STOCK HANDLING =====
                    if return_type == 'GOOD':
                        vehicle_stock, _ = VehicleStock.objects.get_or_create(
                            vehicle=vehicle, product=product
                        )
                        vehicle_stock.quantity += qty
                        vehicle_stock.save()
                        logger.info(f"GOOD RETURN: +{qty} {product.name} → {vehicle.vehicle_number}")
                    else:
                        BadStockLog.objects.create(
                            return_doc=return_doc,
                            product=product,
                            quantity=qty,
                            cost_value=product.cost_price * qty,
                            reason=return_reason or 'DAMAGED',
                        )
                        logger.info(f"BAD STOCK LOG: {qty} {product.name} = Rs {product.cost_price * qty}")
                    
                    return_value += total
                
                # ===== PROCESS EXCHANGE ITEMS =====
                exchange_value = Decimal('0')
                for i in range(1, MAX_ITEMS + 1):
                    product_id = request.POST.get(f'exchange_product_{i}')
                    qty_str = request.POST.get(f'exchange_qty_{i}', '0')
                    rate_str = request.POST.get(f'exchange_rate_{i}', '0')
                    
                    if not product_id or not qty_str or qty_str == '0':
                        continue
                    
                    try:
                        product = Product.objects.get(id=product_id)
                        qty = Decimal(qty_str)
                        rate = Decimal(rate_str or '0')
                    except Exception:
                        continue
                    
                    total = qty * rate
                    
                    SalesReturnExchangeItem.objects.create(
                        return_doc=return_doc,
                        product=product,
                        quantity=qty,
                        rate=rate,
                        total=total,
                    )
                    
                    # Exchange items ALWAYS deduct from vehicle stock
                    vehicle_stock = VehicleStock.objects.filter(vehicle=vehicle, product=product).first()
                    if not vehicle_stock or vehicle_stock.quantity < qty:
                        messages.error(request, f'❌ Not enough stock on {vehicle.vehicle_number} for {product.name} (exchange)')
                        return redirect('/sales-return/')
                    
                    vehicle_stock.quantity -= qty
                    vehicle_stock.save()
                    logger.info(f"EXCHANGE: -{qty} {product.name} from {vehicle.vehicle_number}")
                    
                    exchange_value += total
                
                # ===== CALCULATE NET CREDIT =====
                net_credit = return_value - exchange_value
                
                return_doc.return_value = return_value
                return_doc.exchange_value = exchange_value
                return_doc.net_credit = net_credit

                # ===== CHECK APPROVAL THRESHOLD =====
                settings_obj = SystemSettings.get_settings()
                net_credit_for_approval = return_value - exchange_value

                if net_credit_for_approval > settings_obj.require_return_approval_above:
                    return_doc.approval_status = 'PENDING'
                    return_doc.save()
                    logger.info(f"Return {return_doc.return_no} requires approval (amount: {net_credit_for_approval})")
                    messages.warning(
                        request,
                        f'⚠️ Return {return_doc.return_no} saved but requires approval. '
                        f'Amount (Rs {net_credit_for_approval}) exceeds Rs {settings_obj.require_return_approval_above}.'
                    )
                else:
                    return_doc.approval_status = 'AUTO'
                    return_doc.save()
                
                # ===== APPLY SETTLEMENT =====
                applied_amount = Decimal('0')
                cash_refunded = Decimal('0')
                
                if net_credit > 0:
                    if settlement_type == 'CREDIT' and customer:
                        # Apply to customer's oldest outstanding bill
                        outstanding_bills = SalesBill.objects.filter(
                            Q(shop_code=customer.code) | Q(shop_name=customer.name),
                            status__in=['PENDING', 'COMPLETED']
                        ).order_by('date')
                        
                        remaining = net_credit
                        for bill in outstanding_bills:
                            if remaining <= 0:
                                break
                            bill_paid = bill.payments.filter(is_reversed=False).exclude(type='Credit').aggregate(
                                t=Sum('amount'))['t'] or Decimal('0')
                            bill_outstanding = (bill.net_total or Decimal('0')) - bill_paid
                            
                            if bill_outstanding > 0:
                                apply_amt = min(remaining, bill_outstanding)
                                Payment.objects.create(
                                    bill=bill,
                                    type='Return Adjustment',
                                    amount=apply_amt,
                                    payment_date=return_date,
                                )
                                remaining -= apply_amt
                                applied_amount += apply_amt
                                if (bill_paid + apply_amt) >= (bill.net_total or Decimal('0')):
                                    bill.status = 'COMPLETED'
                                    bill.save()
                                logger.info(f"Applied Rs {apply_amt} to bill {bill.invoice_no}")
                        
                        if remaining > 0:
                            logger.warning(f"Unapplied credit: Rs {remaining} for customer {customer.name}")
                    
                    elif settlement_type == 'DAY_BILL':
                        # ✅ Apply to the SPECIFIC invoice selected by the user
                        deduct_invoice_id = request.POST.get('deduct_invoice_id', '').strip()
                        if deduct_invoice_id and deduct_invoice_id.isdigit():
                            target_bill = SalesBill.objects.filter(id=int(deduct_invoice_id)).first()
                            if target_bill:
                                paid = target_bill.payments.filter(is_reversed=False).exclude(type='Credit').aggregate(
                                    t=Sum('amount'))['t'] or Decimal('0')
                                bill_outstanding = (target_bill.net_total or Decimal('0')) - paid
                                if bill_outstanding > 0:
                                    apply_amt = min(net_credit, bill_outstanding)
                                    Payment.objects.create(
                                        bill=target_bill,
                                        type='Return Adjustment',
                                        amount=apply_amt,
                                        payment_date=return_date,
                                    )
                                    applied_amount = apply_amt
                                    new_paid = paid + apply_amt
                                    if new_paid >= (target_bill.net_total or Decimal('0')):
                                        target_bill.status = 'COMPLETED'
                                        target_bill.save()
                                    logger.info(f"Applied Rs {apply_amt} to selected invoice {target_bill.invoice_no}")
                                else:
                                    messages.warning(request, f'⚠️ Selected invoice {target_bill.invoice_no} is already fully paid.')
                            else:
                                messages.warning(request, '⚠️ Selected invoice not found. Credit not applied.')
                        else:
                            messages.warning(request, '⚠️ No invoice selected for deduction. Credit not applied.')
                    
                    elif settlement_type == 'CASH':
                        cash_refunded = net_credit
                        try:
                            Expense.objects.create(
                                date=return_date,
                                category='OTHER',
                                amount=net_credit,
                                note=f'Cash refund for return {return_doc.return_no}',
                                status='PAID',
                            )
                        except Exception as e:
                            logger.warning(f"Could not record cash refund expense: {e}")
                
                return_doc.applied_amount = applied_amount
                return_doc.cash_refunded = cash_refunded
                return_doc.save()
                
                # ===== SESSION PERSISTENCE =====
                try:
                    request.session['last_vehicle_id'] = int(vehicle.id)
                    if rep:
                        request.session['last_rep_id'] = int(rep.id)
                    request.session.modified = True
                except Exception:
                    pass
                
                messages.success(
                    request,
                    f'✅ Return {return_doc.return_no} saved! '
                    f'Return: Rs {return_value} | '
                    f'Exchange: Rs {exchange_value} | '
                    f'Net Credit: Rs {net_credit}'
                )
                return redirect('/sales-return-list/')
        
        except Exception as e:
            import traceback
            logger.error(f"create_sales_return error: {e}")
            logger.error(traceback.format_exc())
            messages.error(request, f'❌ Error: {str(e)}')
            return redirect('/sales-return/')
    
    # ===== GET REQUEST =====
    vehicles = Vehicle.objects.filter(is_active=True)
    reps = Employee.objects.filter(position='Rep', is_active=True)
    customers = Customer.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    
    vehicle_stock_dict = {}
    if selected_vehicle:
        try:
            v = Vehicle.objects.get(id=int(selected_vehicle))
            for stock in VehicleStock.objects.filter(vehicle=v):
                vehicle_stock_dict[stock.product_id] = stock.quantity
        except Exception:
            pass
    
    product_list = []
    for p in products:
        product_list.append({
            'id': p.id,
            'name': p.name,
            'code': p.code,
            'selling_price': float(p.selling_price or 0),
            'unit': p.unit,
            'vehicle_stock': vehicle_stock_dict.get(p.id, 0),
        })
    
    next_return_no = generate_return_no()
    
    context = {
        'vehicles': vehicles,
        'reps': reps,
        'customers': customers,
        'products': product_list,
        'selected_vehicle': selected_vehicle,
        'selected_rep': selected_rep,
        'today': date.today(),
        'next_return_no': next_return_no,
    }
    return render(request, 'core/sales_return.html', context)


@login_required
@permission_required('view_sales_list')
def sales_return_list(request):
    """List all sales returns."""
    returns = SalesReturn.objects.all().select_related('vehicle', 'rep', 'customer').order_by('-date', '-created_at')
    
    # Filters
    search = request.GET.get('search', '')
    if search:
        returns = returns.filter(
            Q(return_no__icontains=search) |
            Q(shop_name__icontains=search) |
            Q(shop_code__icontains=search)
        )
    
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    if start_date:
        returns = returns.filter(date__gte=start_date)
    if end_date:
        returns = returns.filter(date__lte=end_date)
    
    return_type = request.GET.get('return_type', '')
    if return_type:
        returns = returns.filter(return_type=return_type)
    
    total_count = returns.count()
    total_return_value = returns.aggregate(t=Sum('return_value'))['t'] or Decimal('0')
    total_net_credit = returns.aggregate(t=Sum('net_credit'))['t'] or Decimal('0')
    
    context = {
        'returns': returns,
        'search': search,
        'start_date': start_date,
        'end_date': end_date,
        'selected_return_type': return_type,
        'total_count': total_count,
        'total_return_value': total_return_value,
        'total_net_credit': total_net_credit,
        'today': date.today(),
    }
    return render(request, 'core/sales_return_list.html', context)


@login_required
@permission_required('view_sales_list')
def sales_return_detail(request, return_id):
    """View a single return document."""
    return_doc = get_object_or_404(SalesReturn, id=return_id)
    returned_items = return_doc.returned_items.select_related('product')
    exchange_items = return_doc.exchange_items.select_related('product')
    
    context = {
        'return_doc': return_doc,
        'returned_items': returned_items,
        'exchange_items': exchange_items,
    }
    return render(request, 'core/sales_return_detail.html', context)     

@login_required
@permission_required('view_reports')
def sales_return_report(request):
    """Detailed Sales Return Report with filters and Excel export."""
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    return_type = request.GET.get('return_type', '')
    vehicle_id = request.GET.get('vehicle', '')
    rep_id = request.GET.get('rep', '')
    settlement = request.GET.get('settlement', '')
    
    try:
        start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_date_obj = today.replace(day=1)
        end_date_obj = today
    
    returns = SalesReturn.objects.filter(
        date__gte=start_date_obj,
        date__lte=end_date_obj
    ).select_related('vehicle', 'rep', 'customer', 'original_invoice').order_by('-date', '-created_at')
    
    if return_type:
        returns = returns.filter(return_type=return_type)
    if vehicle_id and vehicle_id.isdigit():
        returns = returns.filter(vehicle_id=int(vehicle_id))
    if rep_id and rep_id.isdigit():
        returns = returns.filter(rep_id=int(rep_id))
    if settlement:
        returns = returns.filter(settlement_type=settlement)
    
    # Summary
    total_count = returns.count()
    total_return_value = returns.aggregate(t=Sum('return_value'))['t'] or Decimal('0')
    total_exchange_value = returns.aggregate(t=Sum('exchange_value'))['t'] or Decimal('0')
    total_net_credit = returns.aggregate(t=Sum('net_credit'))['t'] or Decimal('0')
    total_cash_refunded = returns.aggregate(t=Sum('cash_refunded'))['t'] or Decimal('0')
    good_count = returns.filter(return_type='GOOD').count()
    bad_count = returns.filter(return_type='BAD').count()
    
    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "Sales Return Report"
        
        # Header info
        ws.append(['Sales Return Report'])
        ws.append([f'From: {start_date}', f'To: {end_date}'])
        ws.append([])
        ws.append(['Return #', 'Date', 'Customer', 'Vehicle', 'Rep', 'Type', 'Reason',
                   'Return Value', 'Exchange Value', 'Net Credit', 'Settlement', 'Applied', 'Cash Refunded'])
        for col in range(1, 14):
            ws.cell(row=4, column=col).font = Font(bold=True)
        
        for r in returns:
            ws.append([
                r.return_no,
                r.date.strftime('%Y-%m-%d'),
                r.shop_name or 'N/A',
                r.vehicle.vehicle_number if r.vehicle else 'N/A',
                r.rep.name if r.rep else 'N/A',
                r.get_return_type_display(),
                r.return_reason or '-',
                float(r.return_value),
                float(r.exchange_value),
                float(r.net_credit),
                r.get_settlement_type_display(),
                float(r.applied_amount),
                float(r.cash_refunded),
            ])
        
        ws.append([])
        ws.append(['TOTALS', '', '', '', '', '', '',
                   float(total_return_value), float(total_exchange_value),
                   float(total_net_credit), '', '', float(total_cash_refunded)])
        for col in range(1, 14):
            ws.cell(row=ws.max_row, column=col).font = Font(bold=True)
        
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="Sales_Return_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_date_obj,
        'end_date_obj': end_date_obj,
        'returns': returns,
        'total_count': total_count,
        'total_return_value': total_return_value,
        'total_exchange_value': total_exchange_value,
        'total_net_credit': total_net_credit,
        'total_cash_refunded': total_cash_refunded,
        'good_count': good_count,
        'bad_count': bad_count,
        'selected_return_type': return_type,
        'selected_vehicle': vehicle_id,
        'selected_rep': rep_id,
        'selected_settlement': settlement,
        'vehicles': Vehicle.objects.filter(is_active=True),
        'reps': Employee.objects.filter(position='Rep', is_active=True),
        'today': today,
    }
    return render(request, 'core/sales_return_report.html', context)

@login_required
@permission_required('view_sales_list')
def sales_return_print(request, return_id):
    """Printable sales return slip."""
    return_doc = get_object_or_404(SalesReturn, id=return_id)
    context = {
        'return_doc': return_doc,
        'returned_items': return_doc.returned_items.select_related('product'),
        'exchange_items': return_doc.exchange_items.select_related('product'),
    }
    return render(request, 'core/sales_return_print.html', context)  


@login_required
def invoice_search_api(request):
    """Search ALL invoices (credit + complete) for DAY_BILL deduction."""
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'invoices': []})

    # ✅ Include all non-cancelled bills (Credit + Complete)
    bills = SalesBill.objects.filter(
        Q(invoice_no__icontains=q) |
        Q(shop_name__icontains=q) |
        Q(shop_code__icontains=q)
    ).exclude(status='CANCELLED').order_by('-date')[:30]

    results = []
    for b in bills:
        paid = b.payments.filter(
            is_reversed=False
        ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
        outstanding = (b.net_total or Decimal('0')) - paid

        # Determine status label for display
        if outstanding <= Decimal('0.01'):
            bill_status = 'COMPLETE'
        else:
            bill_status = 'CREDIT'

        results.append({
            'id': b.id,
            'invoice_no': b.invoice_no,
            'customer': b.shop_name or b.shop_code or 'N/A',
            'date': b.date.strftime('%Y-%m-%d'),
            'outstanding': float(outstanding),
            'bill_status': bill_status,   # ✅ extra info if needed
            'net_total': float(b.net_total or 0),
        })
    return JsonResponse({'invoices': results})


@login_required
@admin_only
def delete_sales_return(request, return_id):
    """Delete a sales return (Admin only) and reverse stock/payment effects."""
    return_doc = get_object_or_404(SalesReturn, id=return_id)

    if request.method == 'POST':
        try:
            with transaction.atomic():
                # Reverse stock for GOOD returns
                for item in SalesReturnItem.objects.filter(return_doc=return_doc):
                    if return_doc.return_type == 'GOOD':
                        vs = VehicleStock.objects.filter(
                            vehicle=return_doc.vehicle, product=item.product
                        ).first()
                        if vs:
                            vs.quantity -= item.quantity
                            if vs.quantity < 0:
                                vs.quantity = 0
                            vs.save()

                # Reverse stock for exchange items (add back)
                for ex in SalesReturnExchangeItem.objects.filter(return_doc=return_doc):
                    vs, created = VehicleStock.objects.get_or_create(
                        vehicle=return_doc.vehicle, product=ex.product
                    )
                    vs.quantity += ex.quantity
                    vs.save()

                # Reverse any applied payments created by this return
                if return_doc.applied_amount and return_doc.applied_amount > 0:
                    payments = Payment.objects.filter(
                        bill__shop_code=return_doc.shop_code,
                        type__in=['Return Adjustment', 'ReturnAdj', 'Cash'],
                        amount=return_doc.applied_amount,
                        payment_date=return_doc.date,
                    ).order_by('-id')[:1]

                    for p in payments:
                        p.is_reversed = True
                        p.save()

                        bill = p.bill
                        if bill:
                            effective_paid = bill.payments.filter(
                                is_reversed=False
                            ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')

                            if effective_paid >= (bill.net_total or Decimal('0')):
                                bill.status = 'COMPLETED'
                            else:
                                bill.status = 'PENDING'
                            bill.save()
                            logger.info(f"Bill {bill.invoice_no} status recalculated after return deletion: {bill.status}")

                return_no = return_doc.return_no
                return_doc.delete()
                messages.success(request, f'✅ Return {return_no} deleted successfully.')
        except Exception as e:
            logger.error(f"delete_sales_return error: {e}")
            messages.error(request, f'❌ Error deleting return: {str(e)}')
        return redirect('/sales-return-list/')

    return render(request, 'core/sales_return_confirm_delete.html', {'return_doc': return_doc})


@login_required
@permission_required('approve_expense')
def approve_return(request, return_id):
    """Approve a pending return."""
    return_doc = get_object_or_404(SalesReturn, id=return_id)
    if return_doc.approval_status != 'PENDING':
        messages.error(request, 'This return is not pending approval.')
        return redirect('pending_returns_list')
    
    if request.method == 'POST':
        return_doc.approval_status = 'APPROVED'
        return_doc.approved_by = request.user
        return_doc.approved_at = timezone.now()
        return_doc.save()
        messages.success(request, f'✅ Return {return_doc.return_no} approved.')
        return redirect('pending_returns_list')
    return redirect('pending_returns_list')


@login_required
@permission_required('approve_expense')
def reject_return(request, return_id):
    """Reject a pending return."""
    return_doc = get_object_or_404(SalesReturn, id=return_id)
    if return_doc.approval_status != 'PENDING':
        messages.error(request, 'This return is not pending approval.')
        return redirect('pending_returns_list')
    
    if request.method == 'POST':
        reason = request.POST.get('rejection_reason', '')
        return_doc.approval_status = 'REJECTED'
        return_doc.approved_by = request.user
        return_doc.approved_at = timezone.now()
        return_doc.rejection_reason = reason
        return_doc.save()
        messages.warning(request, f'Return {return_doc.return_no} rejected.')
        return redirect('pending_returns_list')
    return redirect('pending_returns_list')


@login_required
@permission_required('view_sales_list')
def pending_returns_list(request):
    """List all returns pending approval."""
    returns = SalesReturn.objects.filter(
        approval_status='PENDING'
    ).select_related('vehicle', 'rep', 'customer').order_by('-created_at')
    
    context = {
        'returns': returns,
        'total_count': returns.count(),
    }
    return render(request, 'core/pending_returns_list.html', context)


def generate_supplier_return_no():
    year = date.today().year
    last = SupplierReturn.objects.filter(return_no__startswith=f'SRET-{year}-').order_by('-return_no').first()
    if last:
        try:
            new_num = int(last.return_no.split('-')[-1]) + 1
        except:
            new_num = 1
    else:
        new_num = 1
    return f'SRET-{year}-{new_num:05d}'


@login_required
@permission_required('add_purchase')
def create_supplier_return(request):
    """Return stock back to supplier from warehouse."""
    MAX_ITEMS = 20
    
    if request.method == 'POST':
        try:
            with transaction.atomic():
                supplier_id = request.POST.get('supplier')
                date_str = request.POST.get('return_date', '')
                reason = request.POST.get('reason', '')
                notes = request.POST.get('notes', '')
                original_purchase_id = request.POST.get('original_purchase', '')
                
                if not supplier_id:
                    messages.error(request, 'Supplier is required.')
                    return redirect('/supplier-return/')
                
                supplier = get_object_or_404(Supplier, id=supplier_id)
                
                return_date = date.today()
                if date_str:
                    try:
                        return_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                    except ValueError:
                        pass
                
                original_purchase = None
                if original_purchase_id and original_purchase_id.isdigit():
                    try:
                        original_purchase = Purchase.objects.get(id=original_purchase_id)
                    except Purchase.DoesNotExist:
                        pass
                
                return_doc = SupplierReturn.objects.create(
                    return_no=generate_supplier_return_no(),
                    date=return_date,
                    supplier=supplier,
                    reason=reason,
                    notes=notes,
                    original_purchase=original_purchase,
                    created_by=request.user,
                )
                
                total_value = Decimal('0')
                for i in range(1, MAX_ITEMS + 1):
                    product_id = request.POST.get(f'product_{i}')
                    qty_str = request.POST.get(f'qty_{i}', '0')
                    rate_str = request.POST.get(f'rate_{i}', '0')
                    
                    if not product_id or not qty_str or qty_str == '0':
                        continue
                    
                    try:
                        product = Product.objects.get(id=product_id)
                        qty = Decimal(qty_str)
                        rate = Decimal(rate_str or '0')
                    except Exception:
                        continue
                    
                    total = qty * rate
                    
                    SupplierReturnItem.objects.create(
                        return_doc=return_doc,
                        product=product,
                        quantity=qty,
                        rate=rate,
                        total=total,
                    )
                    
                    # Deduct from warehouse stock
                    warehouse_stock = WarehouseStock.objects.filter(product=product).first()
                    if warehouse_stock:
                        warehouse_stock.quantity -= qty
                        warehouse_stock.save()
                        logger.info(f"Supplier Return: -{qty} {product.name} from warehouse")
                    
                    total_value += total
                
                return_doc.total_value = total_value
                return_doc.save()
                
                messages.success(request, f'✅ Supplier Return {return_doc.return_no} saved. Total: Rs {total_value}')
                return redirect('/supplier-return-list/')
        
        except Exception as e:
            import traceback
            logger.error(f"Supplier return error: {e}")
            logger.error(traceback.format_exc())
            messages.error(request, f'Error: {str(e)}')
            return redirect('/supplier-return/')
    
    suppliers = Supplier.objects.filter(is_active=True)
    products = Product.objects.filter(is_active=True)
    
    stock_dict = {s.product_id: s.quantity for s in WarehouseStock.objects.all()}
    product_list = [{
        'id': p.id, 'name': p.name, 'code': p.code,
        'cost_price': float(p.cost_price or 0),
        'stock': float(stock_dict.get(p.id, 0)),
    } for p in products]
    
    context = {
        'suppliers': suppliers,
        'products': product_list,
        'today': date.today(),
        'next_return_no': generate_supplier_return_no(),
    }
    return render(request, 'core/supplier_return.html', context)


@login_required
@permission_required('view_purchases')
def supplier_return_list(request):
    """List all supplier returns."""
    returns = SupplierReturn.objects.all().select_related('supplier').order_by('-date', '-created_at')
    
    search = request.GET.get('search', '')
    if search:
        returns = returns.filter(Q(return_no__icontains=search) | Q(supplier__name__icontains=search))
    
    total_count = returns.count()
    total_value = returns.aggregate(t=Sum('total_value'))['t'] or Decimal('0')
    
    context = {
        'returns': returns,
        'search': search,
        'total_count': total_count,
        'total_value': total_value,
        'today': date.today(),
    }
    return render(request, 'core/supplier_return_list.html', context)

@login_required
@permission_required('view_reports')
def return_analytics_report(request):
    """Analytics on return reasons and trends."""
    today = date.today()
    start_date = request.GET.get('start_date', (today - timedelta(days=90)).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    
    try:
        start_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_obj = today - timedelta(days=90)
        end_obj = today
    
    returns = SalesReturn.objects.filter(date__gte=start_obj, date__lte=end_obj)
    
    # Reason breakdown
    reason_data = returns.values('return_reason').annotate(
        count=Count('id'),
        value=Sum('return_value')
    ).order_by('-count')
    
    # Monthly trend
    monthly_data = {}
    for r in returns:
        key = r.date.strftime('%Y-%m')
        if key not in monthly_data:
            monthly_data[key] = {'good': 0, 'bad': 0, 'value': Decimal('0')}
        if r.return_type == 'GOOD':
            monthly_data[key]['good'] += 1
        else:
            monthly_data[key]['bad'] += 1
        monthly_data[key]['value'] += r.return_value
    
    # Product-wise top returns
    product_returns = SalesReturnItem.objects.filter(
        return_doc__date__gte=start_obj,
        return_doc__date__lte=end_obj
    ).values('product__name').annotate(
        total_qty=Sum('quantity'),
        total_value=Sum('total')
    ).order_by('-total_value')[:10]
    
    # Bad stock loss total
    total_bad_loss = BadStockLog.objects.filter(
        return_doc__date__gte=start_obj,
        return_doc__date__lte=end_obj
    ).aggregate(t=Sum('cost_value'))['t'] or Decimal('0')
    
    # Good vs Bad counts
    total_returns = returns.count()
    good_count = returns.filter(return_type='GOOD').count()
    bad_count = returns.filter(return_type='BAD').count()
    total_value = returns.aggregate(t=Sum('return_value'))['t'] or Decimal('0')
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'reason_data': reason_data,
        'monthly_data': sorted(monthly_data.items()),
        'product_returns': product_returns,
        'total_bad_loss': total_bad_loss,
        'total_returns': total_returns,
        'good_count': good_count,
        'bad_count': bad_count,
        'total_value': total_value,
        'today': today,
    }
    return render(request, 'core/return_analytics_report.html', context)

@login_required
def today_collections(request):
    """
    Show today's collection session — ONLY bills with status=TAKEN.
    Once actioned (COLLECTED or NOT_COLLECTED), they disappear automatically.
    """
    

    
    try:
        today = date.today()
        selected_date = request.GET.get('date', today.strftime('%Y-%m-%d'))
        selected_rep = request.GET.get('rep', '')
        
        try:
            filter_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
        except ValueError:
            filter_date = today
        
        # ============================================================
        # BASE QUERY (for summary counts — includes all statuses)
        # ============================================================
        all_collections = CreditCollection.objects.filter(
            date_taken=filter_date
        ).select_related('sales_bill', 'rep', 'collected_by')
        
        if selected_rep and selected_rep.isdigit():
            all_collections = all_collections.filter(rep_id=int(selected_rep))
        
        # ============================================================
        # MAIN LIST — ONLY TAKEN (still pending collection)
        # ============================================================
        collections = list(all_collections.filter(status='TAKEN').order_by('-created_at'))

        for c in collections:
            bill = c.sales_bill
            paid_total = bill.payments.filter(
                is_reversed=False
            ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
            c.outstanding = (bill.net_total or Decimal('0')) - paid_total
        
        # ============================================================
        # SUMMARY COUNTS (all statuses for the day)
        # ============================================================
        taken_qs = all_collections.filter(status='TAKEN')
        collected_qs = all_collections.filter(status='COLLECTED')
        not_collected_qs = all_collections.filter(status='NOT_COLLECTED')
        
        def safe_outstanding_sum(qs):
            total = Decimal('0')
            for c in qs:
                bill = c.sales_bill
                paid = bill.payments.filter(is_reversed=False).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
                total += (bill.net_total or Decimal('0')) - paid
            return total

        # If you prefer stored amount when collected, use `collection_amount` for collected_qs
        taken_amount = safe_outstanding_sum(taken_qs)
        collected_amount = collected_qs.aggregate(t=Sum('collection_amount'))['t'] or Decimal('0')
        total_amount = taken_amount + collected_amount + (not_collected_qs.aggregate(t=Sum('collection_amount'))['t'] or Decimal('0'))
        
        # ============================================================
        # REPS AND VEHICLES
        # ============================================================
        try:
            reps = Employee.objects.filter(position='Rep', is_active=True)
        except Exception:
            try:
                reps = Employee.objects.filter(is_active=True)
            except Exception:
                reps = Employee.objects.all()
        
        try:
            vehicles = Vehicle.objects.filter(is_active=True)
        except Exception:
            vehicles = Vehicle.objects.all()
        
        try:
            banks = Bank.objects.all()
        except Exception:
            banks = []
        
        context = {
            'collections': collections,           # ✅ ONLY TAKEN
            'total_count': all_collections.count(),
            'taken_count': taken_qs.count(),
            'collected_count': collected_qs.count(),
            'not_collected_count': not_collected_qs.count(),
            'taken_amount': safe_outstanding_sum(taken_qs),
            'collected_amount': safe_outstanding_sum(collected_qs),
            'total_amount': safe_outstanding_sum(all_collections),
            'filter_date': filter_date,
            'selected_date': selected_date,
            'selected_rep': selected_rep,
            'reps': reps,
            'vehicles': vehicles,
            'banks': banks,
            'today': today,
        }
        return render(request, 'core/today_collections.html', context)
    
    except Exception as e:
        error_msg = traceback.format_exc()
        return HttpResponse(
            f"<html><body style='font-family:monospace;padding:20px;'>"
            f"<h1 style='color:red;'>Today Collections Error</h1>"
            f"<h2>{type(e).__name__}: {e}</h2>"
            f"<pre style='background:#f5f5f5;padding:15px;'>{error_msg}</pre>"
            f"</body></html>",
            status=500
        )

@login_required
@permission_required('view_reports')
def vat_bills_report(request):
    """Combined VAT Bills Report - Sales + Purchases."""
    today = date.today()
    start_date = request.GET.get('start_date', today.replace(day=1).strftime('%Y-%m-%d'))
    end_date = request.GET.get('end_date', today.strftime('%Y-%m-%d'))
    bill_type = request.GET.get('bill_type', 'ALL')  # ALL / SALES / PURCHASE
    
    try:
        start_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        start_obj = today.replace(day=1)
        end_obj = today
    
    # Sales VAT bills
    sales_vat = []
    if bill_type in ['ALL', 'SALES']:
        sales_bills = SalesBill.objects.filter(
            is_vat_bill=True,
            date__gte=start_obj,
            date__lte=end_obj
        ).select_related('vehicle', 'rep').order_by('-date')
        for b in sales_bills:
            sales_vat.append({
                'type': 'SALES',
                'type_label': '🟦 Sales',
                'date': b.date,
                'invoice': b.invoice_no,
                'party': b.shop_name or b.shop_code or 'N/A',
                'vehicle': b.vehicle.vehicle_number if b.vehicle else '-',
                'subtotal': b.subtotal,
                'tax': b.tax_amount if hasattr(b, 'tax_amount') else Decimal('0'),
                'total': b.net_total,
                'bill_id': b.id,
                'detail_url': f'/sales-detail/{b.id}/',
            })
    
    # Purchase VAT bills
    purchase_vat = []
    if bill_type in ['ALL', 'PURCHASE']:
        purchase_bills = Purchase.objects.filter(
            is_vat_bill=True,
            purchase_date__gte=start_obj,
            purchase_date__lte=end_obj
        ).select_related('supplier').order_by('-purchase_date')
        for p in purchase_bills:
            purchase_vat.append({
                'type': 'PURCHASE',
                'type_label': '🟧 Purchase',
                'date': p.purchase_date,
                'invoice': p.invoice_no,
                'party': p.supplier.name,
                'vehicle': '-',
                'subtotal': p.subtotal,
                'tax': p.tax_amount,
                'total': p.total,
                'bill_id': p.id,
                'detail_url': f'/purchase/detail/{p.id}/',
            })
    
    # Combine and sort by date
    all_bills = sales_vat + purchase_vat
    all_bills.sort(key=lambda x: x['date'], reverse=True)
    
    # Summary
    sales_count = len(sales_vat)
    purchase_count = len(purchase_vat)
    sales_total = sum(b['total'] for b in sales_vat) if sales_vat else Decimal('0')
    purchase_total = sum(b['total'] for b in purchase_vat) if purchase_vat else Decimal('0')
    sales_tax = sum(b['tax'] for b in sales_vat) if sales_vat else Decimal('0')
    purchase_tax = sum(b['tax'] for b in purchase_vat) if purchase_vat else Decimal('0')
    
    # Excel export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "VAT Bills Report"
        ws.append(['VAT Bills Report'])
        ws.append([f'From: {start_date}', f'To: {end_date}', f'Type: {bill_type}'])
        ws.append([])
        headers = ['Date', 'Type', 'Invoice #', 'Party', 'Vehicle', 'Subtotal', 'Tax', 'Total']
        ws.append(headers)
        for col in range(1, 9):
            ws.cell(row=4, column=col).font = Font(bold=True)
        for b in all_bills:
            ws.append([
                b['date'].strftime('%Y-%m-%d'),
                b['type'],
                b['invoice'],
                b['party'],
                b['vehicle'],
                float(b['subtotal']),
                float(b['tax']),
                float(b['total']),
            ])
        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="VAT_Bills_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response
    
    context = {
        'start_date': start_date,
        'end_date': end_date,
        'start_date_obj': start_obj,
        'end_date_obj': end_obj,
        'bill_type': bill_type,
        'all_bills': all_bills,
        'sales_count': sales_count,
        'purchase_count': purchase_count,
        'sales_total': sales_total,
        'purchase_total': purchase_total,
        'sales_tax': sales_tax,
        'purchase_tax': purchase_tax,
        'today': today,
    }
    return render(request, 'core/vat_bills_report.html', context)


@login_required
def api_credit_bills_search(request):
    from django.http import JsonResponse
    
    q = (request.GET.get('q') or '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    
    # Match ANY bill (any status) — outstanding check will filter later
    matching_bills = SalesBill.objects.filter(
        Q(invoice_no__icontains=q) |
        Q(shop_name__icontains=q) |
        Q(shop_code__icontains=q)
    ).order_by('-date')[:500]  # cap to avoid scanning everything
    
    shops = {}
    for bill in matching_bills:
        try:
            paid = bill.payments.exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
        except Exception:
            paid = Decimal('0')
        
        net_total = bill.net_total or Decimal('0')
        outstanding = net_total - paid
        
        # Only include bills that still owe money
        if outstanding <= Decimal('0.01'):
            continue
        
        key = (bill.shop_code or '').strip() or (bill.shop_name or '').strip() or f"bill_{bill.id}"
        
        if key not in shops:
            shops[key] = {
                'shop_name': bill.shop_name or '',
                'shop_code': bill.shop_code or '',
                'outstanding': Decimal('0'),
                'bill_count': 0,
                'last_date': None,
            }
        
        shops[key]['outstanding'] += outstanding
        shops[key]['bill_count'] += 1
        if bill.date and (shops[key]['last_date'] is None or bill.date > shops[key]['last_date']):
            shops[key]['last_date'] = bill.date
    
    results = []
    for key, s in shops.items():
        results.append({
            'shop_name': s['shop_name'],
            'shop_code': s['shop_code'],
            'outstanding': float(s['outstanding']),
            'bill_count': s['bill_count'],
            'last_date': s['last_date'].strftime('%Y-%m-%d') if s['last_date'] else '',
        })
    
    results.sort(key=lambda x: x['outstanding'], reverse=True)
    return JsonResponse({'results': results[:20]})

@login_required
def api_bills_by_shop(request):
    """Return all outstanding bills for a given shop name/code."""
    
    shop = (request.GET.get('shop') or '').strip()
    shop_code = (request.GET.get('shop_code') or '').strip()
    
    if not shop and not shop_code:
        return JsonResponse({'bills': [], 'totals': {}})
    
    
    qs = SalesBill.objects.exclude(status='COMPLETED')
    if shop_code:
        qs = qs.filter(shop_code=shop_code)
    elif shop:
        qs = qs.filter(Q(shop_name=shop) | Q(shop_code=shop))
    
    qs = qs.order_by('date')
    
    bills = []
    total_outstanding = Decimal('0')
    for bill in qs:
        paid = bill.payments.exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
        outstanding = (bill.net_total or Decimal('0')) - paid
        if outstanding <= Decimal('0.01'):
            continue
        total_outstanding += outstanding
        bills.append({
            'id': bill.id,
            'invoice_no': bill.invoice_no,
            'date': bill.date.strftime('%Y-%m-%d') if bill.date else '',
            'net_total': float(bill.net_total or 0),
            'paid': float(paid),
            'outstanding': float(outstanding),
        })
    
    return JsonResponse({
        'bills': bills,
        'totals': {
            'count': len(bills),
            'outstanding': float(total_outstanding),
        }
    })


@login_required
def pay_multiple_bills(request):
    if request.method != 'POST':
        return redirect('/credit-list/')
    
    bill_ids = request.POST.getlist('bill_ids')
    amount_str = (request.POST.get('amount', '0') or '0').strip() or '0'
    payment_method = (request.POST.get('payment_method') or 'Cash').strip()
    vehicle_id = (request.POST.get('collected_by_vehicle') or '').strip()
    payment_date_s = (request.POST.get('payment_date') or '').strip()
    
    if not bill_ids:
        messages.error(request, '❌ No bills selected.')
        return redirect('/credit-list/')
    
    try:
        # This is the total cash the customer handed over
        total_amount_paid = Decimal(amount_str)
    except Exception:
        messages.error(request, '❌ Invalid amount.')
        return redirect('/credit-list/')
    
    if total_amount_paid <= 0:
        messages.error(request, '❌ Amount must be greater than zero.')
        return redirect('/credit-list/')
    
    # Payment date
    pay_date = date.today()
    if payment_date_s:
        try:
            pay_date = datetime.strptime(payment_date_s, '%Y-%m-%d').date()
        except ValueError:
            pass
    
    # Vehicle
    vehicle = None
    if vehicle_id.isdigit():
        try:
            vehicle = Vehicle.objects.get(id=int(vehicle_id))
        except Vehicle.DoesNotExist:
            pass
    
    # Cheque
    cheque_no = (request.POST.get('cheque_no') or '').strip()
    cheque_date_s = (request.POST.get('cheque_date') or '').strip()
    cheque_bank_id = (request.POST.get('cheque_bank') or '').strip()
    
    # ✅ FIX: Fetch bills ordered from OLDEST to NEWEST
    bills = SalesBill.objects.filter(id__in=bill_ids).order_by('date', 'created_at')
    
    remaining_amount = total_amount_paid
    processed_count = 0
    fully_paid_count = 0
    
    with transaction.atomic():
        for bill in bills:
            if remaining_amount <= Decimal('0.01'):
                break # Money ran out
            
            # Calculate this bill's current outstanding
            current_paid = bill.payments.filter(
                is_reversed=False
            ).exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
            bill_outstanding = bill.net_total - current_paid
            
            if bill_outstanding <= Decimal('0.01'):
                continue # Skip already paid bills
                
            # Determine how much to apply to THIS bill
            # It's either the full outstanding, or whatever money is left
            apply_amount = min(remaining_amount, bill_outstanding)
            
            # Create the payment for this specific bill
            Payment.objects.create(
                bill=bill,
                type=payment_method,
                amount=apply_amount,
                collected_by_vehicle=vehicle,
                payment_date=pay_date,
            )
            
            # Deduct from the remaining cash
            remaining_amount -= apply_amount
            processed_count += 1
            
            # Check if this bill is now fully paid
            new_paid_total = current_paid + apply_amount
            if (bill.net_total or Decimal('0')) - new_paid_total <= Decimal('0.01'):
                bill.status = 'COMPLETED'
                bill.save()
                fully_paid_count += 1
            else:
                # It's a partial payment, so it stays PENDING
                bill.status = 'PENDING'
                bill.save()
            
            # If Cheque, create Cheque record for this specific applied amount
            if payment_method == 'Cheque' and cheque_no and cheque_date_s and cheque_bank_id.isdigit():
                try:
                    cd = datetime.strptime(cheque_date_s, '%Y-%m-%d').date()
                    bank = Bank.objects.get(id=int(cheque_bank_id))
                    Cheque.objects.create(
                        cheque_no=cheque_no,
                        bank=bank,
                        cheque_date=cd,
                        date=pay_date,
                        amount=apply_amount,
                        sales_bill=bill,
                        customer_name=(bill.shop_name or bill.shop_code or 'N/A')[:200],
                        status='PENDING',
                    )
                except Exception as e:
                    logger.warning(f"Multi-pay cheque failed for {bill.invoice_no}: {e}")
    
    if processed_count > 0:
        msg = f'✅ Payment Rs {total_amount_paid:.2f} applied across {processed_count} bill(s). {fully_paid_count} fully cleared.'
        if remaining_amount > Decimal('0.01'):
            msg += f' (Rs {remaining_amount:.2f} leftover could not be applied)'
        messages.success(request, msg)
    else:
        messages.warning(request, '⚠️ No bills were processed (they may already be fully paid).')
    
    return redirect('/credit-list/')


@login_required
def take_for_collection(request):
    """
    Take selected bills for collection today.
    - Warns if a bill is already TAKEN from a previous day.
    - Creates a NEW CreditCollection record for today.
    """
    if request.method != 'POST':
        return redirect('/credit-list/')
    
    bill_ids = request.POST.getlist('bill_ids')
    rep_id = request.POST.get('rep', '').strip()
    take_date_s = request.POST.get('date', '').strip()
    
    if not bill_ids:
        messages.error(request, '❌ Please select at least one bill.')
        return redirect('/credit-list/')
    
    # Resolve date
    target_date = date.today()
    if take_date_s:
        try:
            target_date = datetime.strptime(take_date_s, '%Y-%m-%d').date()
        except ValueError:
            pass
    
    # Resolve rep
    rep = None
    if rep_id and rep_id.isdigit():
        try:
            rep = Employee.objects.get(id=int(rep_id))
        except Employee.DoesNotExist:
            pass
    
    taken_count = 0
    already_taken = []
    
    for bid in bill_ids:
        if not bid.isdigit():
            continue
        try:
            bill = SalesBill.objects.get(id=int(bid))
        except SalesBill.DoesNotExist:
            continue
        
        # ⚠️ Check if there's an OPEN TAKEN record from a previous day
        open_taken = CreditCollection.objects.filter(
            sales_bill=bill,
            status='TAKEN'
        ).exclude(date_taken=target_date).first()
        
        if open_taken:
            already_taken.append(
                f"{bill.invoice_no} (taken on {open_taken.date_taken})"
            )
            continue
        
        # Check if a record already exists for TODAY
        existing_today = CreditCollection.objects.filter(
            sales_bill=bill,
            date_taken=target_date
        ).first()
        
        # Compute outstanding
        paid = bill.payments.exclude(type='Credit').aggregate(t=Sum('amount'))['t'] or Decimal('0')
        outstanding = (bill.net_total or Decimal('0')) - paid
        
        if existing_today:
            existing_today.status = 'TAKEN'
            existing_today.rep = rep
            existing_today.collection_amount = outstanding
            existing_today.date_collected = None
            existing_today.not_collected_reason = ''
            existing_today.save()
        else:
            CreditCollection.objects.create(
                sales_bill=bill,
                rep=rep,
                date_taken=target_date,
                status='TAKEN',
                collection_amount=outstanding,
            )
        taken_count += 1
    
    if taken_count:
        messages.success(request, f'✅ {taken_count} bill(s) taken for collection on {target_date}.')
    
    if already_taken:
        for info in already_taken:
            messages.warning(
                request,
                f'⚠️ {info} — bill is already taken and NOT returned. '
                f'Please complete it (mark collected or not-collected) before taking again.'
            )
    
    return redirect('/credit-list/')

@login_required
@admin_only
def edit_sales_bill(request, bill_id):
    bill = get_object_or_404(SalesBill, id=bill_id)

    if request.method == 'POST':
        bill_date_str = request.POST.get('bill_date')
        if bill_date_str:
            try:
                bill_date_obj = datetime.strptime(bill_date_str, '%Y-%m-%d').date()
                if is_date_locked(bill_date_obj):
                    messages.error(request, f'❌ Cannot save! Data entry is locked for {bill_date_obj}.')
                    return redirect('/sales/')
            except ValueError:
                pass

        try:
            with transaction.atomic():
                # ============================================================
                # 1. SNAPSHOT OLD ITEMS AND REVERT OLD STOCK
                # ============================================================
                old_items = list(bill.items.all())
                if bill.vehicle:
                    for item in old_items:
                        vs, created = VehicleStock.objects.get_or_create(
                            vehicle=bill.vehicle, product=item.product
                        )
                        if item.quantity > 0:
                            vs.quantity += item.quantity
                        elif item.quantity < 0:
                            vs.quantity -= abs(item.quantity)
                        vs.save()

                # ============================================================
                # 2. PARSE ALL NEW ITEMS FIRST (Validation before stock changes)
                # ============================================================
                parsed_items = []
                validation_errors = []
                i = 1
                while f'product_{i}' in request.POST:
                    product_id = request.POST.get(f'product_{i}')
                    qty_str = request.POST.get(f'qty_{i}', '0')
                    rate_str = request.POST.get(f'rate_{i}', '0')
                    # ✅ FIX: HTML checkbox sends 'on' when checked, not 'true'
                    is_foc_raw = request.POST.get(f'is_foc_{i}', '')
                    is_foc = is_foc_raw in ('on', 'true', 'True', '1')

                    if not product_id or not qty_str or Decimal(qty_str or '0') == 0:
                        i += 1
                        continue

                    try:
                        product = Product.objects.get(id=product_id)
                    except Product.DoesNotExist:
                        validation_errors.append(f"❌ Product ID {product_id} not found.")
                        i += 1
                        continue

                    qty = Decimal(qty_str)
                    rate = Decimal(rate_str or '0')

                    if qty != qty.to_integral_value():
                        validation_errors.append(f"❌ Quantity cannot contain decimals for {product.name}.")
                        i += 1
                        continue

                    if is_foc:
                        rate = Decimal('0')
                        total = Decimal('0')
                    else:
                        total = qty * rate

                    # Validate stock availability (considering reverted stock)
                    if bill.vehicle and qty > 0:
                        vs = VehicleStock.objects.filter(
                            vehicle=bill.vehicle, product=product
                        ).first()
                        if not vs:
                            validation_errors.append(
                                f"❌ {product.name} is not loaded on {bill.vehicle.vehicle_number}."
                            )
                            i += 1
                            continue
                        if vs.quantity < qty:
                            validation_errors.append(
                                f"❌ Not enough stock on {bill.vehicle.vehicle_number} for {product.name}. Available: {vs.quantity}"
                            )
                            i += 1
                            continue

                    parsed_items.append({
                        'product': product,
                        'quantity': qty,
                        'rate': rate,
                        'total': total,
                        'is_foc': is_foc,
                    })
                    i += 1

                if validation_errors:
                    # Roll back everything (reverted stock will be rolled back by transaction.atomic)
                    raise Exception(' | '.join(validation_errors))

                if not parsed_items:
                    raise Exception('❌ No valid items in the bill.')

                # ============================================================
                # 3. DELETE OLD ITEMS & PAYMENTS, CREATE NEW ITEMS
                # ============================================================
                bill.items.all().delete()
                bill.payments.all().delete()

                subtotal = Decimal('0')
                for item in parsed_items:
                    product = item['product']
                    qty = item['quantity']
                    rate = item['rate']
                    total = item['total']

                    # Deduct new stock
                    if bill.vehicle and qty > 0:
                        vs = VehicleStock.objects.filter(
                            vehicle=bill.vehicle, product=product
                        ).first()
                        vs.quantity -= qty
                        vs.save()

                    SalesItem.objects.create(
                        bill=bill,
                        product=product,
                        quantity=qty,
                        rate=rate,
                        discounted_rate=rate,
                        total=total,
                        is_foc=item['is_foc'],
                    )

                    if not item['is_foc']:
                        subtotal += total

                # ============================================================
                # 4. CALCULATE DISCOUNT & NET TOTAL
                # ============================================================
                disc_type = request.POST.get('bill_discount_type', '')
                disc_val = Decimal(request.POST.get('bill_discount_value', '0') or '0')
                disc_amount = Decimal('0')

                if disc_type == 'PERCENTAGE' and disc_val > 0:
                    disc_amount = (subtotal * disc_val) / 100
                elif disc_type == 'FIXED' and disc_val > 0:
                    disc_amount = min(disc_val, subtotal)

                bill.subtotal = subtotal
                bill.bill_discount_type = disc_type if disc_val > 0 else None
                bill.bill_discount_value = disc_val if disc_val > 0 else Decimal('0')
                bill.bill_discount_amount = disc_amount
                bill.net_total = subtotal - disc_amount

                # ============================================================
                # 5. HANDLE PAYMENTS (Respect type: Cash/Credit/Cheque/Online/Multi)
                # ============================================================
                payment_method = request.POST.get('payment_method', 'Cash')

                if payment_method == 'Multi':
                    type1 = request.POST.get('multi_type1', 'Cash')
                    amt1 = Decimal(request.POST.get('multi_amount1', '0') or '0')
                    type2 = request.POST.get('multi_type2', 'Cash')
                    amt2 = Decimal(request.POST.get('multi_amount2', '0') or '0')

                    if amt1 > 0:
                        Payment.objects.create(bill=bill, type=type1, amount=amt1, payment_date=bill.date)
                        if type1 == 'Cheque':
                            cno1 = request.POST.get('multi_cheque_no_1', '').strip()
                            cdate1 = request.POST.get('multi_cheque_date_1', '').strip()
                            bank1 = request.POST.get('multi_cheque_bank_1', '').strip()
                            if cno1 and cdate1 and bank1.isdigit():
                                try:
                                    b1 = Bank.objects.get(id=int(bank1))
                                    Cheque.objects.create(
                                        cheque_no=cno1,
                                        bank=b1,
                                        cheque_date=cdate1,
                                        date=bill.date,
                                        amount=amt1,
                                        customer_name=(bill.shop_name or bill.shop_code or 'N/A'),
                                        sales_bill=bill,
                                        status='PENDING',
                                    )
                                except Bank.DoesNotExist:
                                    pass

                    if amt2 > 0:
                        Payment.objects.create(bill=bill, type=type2, amount=amt2, payment_date=bill.date)
                        if type2 == 'Cheque':
                            cno2 = request.POST.get('multi_cheque_no_2', '').strip()
                            cdate2 = request.POST.get('multi_cheque_date_2', '').strip()
                            bank2 = request.POST.get('multi_cheque_bank_2', '').strip()
                            if cno2 and cdate2 and bank2.isdigit():
                                try:
                                    b2 = Bank.objects.get(id=int(bank2))
                                    Cheque.objects.create(
                                        cheque_no=cno2,
                                        bank=b2,
                                        cheque_date=cdate2,
                                        date=bill.date,
                                        amount=amt2,
                                        customer_name=(bill.shop_name or bill.shop_code or 'N/A'),
                                        sales_bill=bill,
                                        status='PENDING',
                                    )
                                except Bank.DoesNotExist:
                                    pass

                    bill.status = 'PENDING' if 'Credit' in (type1, type2) else 'COMPLETED'

                else:
                    # Cash / Online
                    pay_amount = Decimal(request.POST.get('payment_amount', str(bill.net_total)) or str(bill.net_total))
                    Payment.objects.create(bill=bill, type=payment_method, amount=pay_amount, payment_date=bill.date)
                    bill.status = 'COMPLETED'

                bill.save()

            messages.success(request, f'✅ Bill {bill.invoice_no} updated successfully!')
            return redirect('/sales-list/')

        except Exception as e:
            messages.error(request, f'❌ Error updating bill: {str(e)}')
            return redirect(f'/sales/edit/{bill.id}/')

    # GET Request
    items = bill.items.all().select_related('product')
    payments = bill.payments.all()

    context = {
        'bill': bill,
        'items': items,
        'payments': payments,
        'products': Product.objects.filter(is_active=True),
        'vehicles': Vehicle.objects.filter(is_active=True),
        'reps': Employee.objects.filter(position='Rep', is_active=True),
        'banks': Bank.objects.all(),
    }
    return render(request, 'core/sales_edit.html', context)


@login_required
@permission_required('view_reports')
def daily_sales_summary(request):
    today = date.today()
    selected_date = request.GET.get('date', today.strftime('%Y-%m-%d'))
    vehicle_id = request.GET.get('vehicle', '')

    try:
        target_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
    except ValueError:
        target_date = today
        selected_date = target_date.strftime('%Y-%m-%d')

    # Base queryset: payments that either have payment_date=target_date OR bill.date=target_date
    payments = Payment.objects.filter(
        Q(payment_date=target_date) | Q(bill__date=target_date),
        is_reversed=False,
    ).select_related('bill', 'bill__vehicle').distinct()

    returns = SalesReturn.objects.filter(date=target_date).select_related('original_invoice', 'vehicle')
    expenses = Expense.objects.filter(date=target_date)
    cheques = Cheque.objects.filter(date=target_date).select_related('sales_bill', 'bank')

    # Vehicle filter
    if vehicle_id and vehicle_id.isdigit():
        payments = payments.filter(
            Q(collected_by_vehicle_id=int(vehicle_id)) |
            Q(collected_by_vehicle__isnull=True, bill__vehicle_id=int(vehicle_id))
        )
        returns = returns.filter(vehicle_id=int(vehicle_id))
        expenses = expenses.filter(vehicle_id=int(vehicle_id))
        cheques = cheques.filter(sales_bill__vehicle_id=int(vehicle_id))

    complete_sales_list = []
    credit_sales_list = []
    online_payments_list = []
    credit_collections_list = []
    cheques_list = []

    for c in cheques:
        is_new_sale = c.sales_bill and c.sales_bill.date == target_date
        cheques_list.append({
            'cheque_no': c.cheque_no,
            'cheque_date': c.cheque_date,
            'bank': c.bank,
            'customer': c.customer_name,
            'amount': c.amount,
            'type': 'New Sale' if is_new_sale else 'Credit Collection',
            'invoice_no': c.sales_bill.invoice_no if c.sales_bill else '-'
        })

    total_complete_sales = Decimal('0')
    total_credit_sales = Decimal('0')
    total_online_payments = Decimal('0')
    total_cash_collections = Decimal('0')
    total_cheque_collections = Decimal('0')
    total_credit_collections = Decimal('0')

    for p in payments:
        if p.type in ('Return Adjustment', 'ReturnAdj'):
            continue

        bill = p.bill
        bill_date = bill.date if bill else None
        payment_date = p.payment_date or (p.created_at.date() if p.created_at else bill_date)

        has_credit_marker = bool(
            bill and bill.payments.filter(type='Credit', is_reversed=False).exists()
        )

        # A Credit Collection = Credit bill, non-Credit payment, collected after bill date
        is_collection = bool(
            has_credit_marker
            and p.type != 'Credit'
            and bill_date and payment_date
            and payment_date > bill_date
        )

        if is_collection:
            if payment_date == target_date:
                credit_collections_list.append(p)
                total_credit_collections += p.amount
                if p.type == 'Cash':
                    total_cash_collections += p.amount
                elif p.type == 'Cheque':
                    total_cheque_collections += p.amount
        else:
            if bill_date == target_date:
                if p.type == 'Cash':
                    complete_sales_list.append(p)
                    total_complete_sales += p.amount
                elif p.type == 'Credit':
                    credit_sales_list.append(p)
                    total_credit_sales += p.amount
                elif p.type == 'Online':
                    online_payments_list.append(p)
                    total_online_payments += p.amount

    expenses_list = list(expenses)
    total_expenses = sum(e.amount for e in expenses_list)

    returns_list = list(returns)
    total_returns = sum(r.return_value for r in returns_list)
    returns_applied = returns.aggregate(t=Sum('applied_amount'))['t'] or Decimal('0')
    returns_cash_refunded = returns.aggregate(t=Sum('cash_refunded'))['t'] or Decimal('0')

    try:
        stock_losses = StockAdjustment.objects.filter(date=target_date, difference__lt=0)
        if vehicle_id and vehicle_id.isdigit():
            stock_losses = stock_losses.filter(vehicle_id=int(vehicle_id))
        total_stock_loss = abs(stock_losses.aggregate(t=Sum('cost_value'))['t'] or Decimal('0'))
    except Exception:
        total_stock_loss = Decimal('0')

    today_net_cash = total_complete_sales + total_cash_collections

    settings = SystemSettings.get_settings()
    is_locked = False
    if settings.locked_until_date and target_date <= settings.locked_until_date:
        is_locked = True

    context = {
        'selected_date': selected_date,
        'selected_vehicle': vehicle_id,
        'vehicles': Vehicle.objects.filter(is_active=True),
        'complete_sales_list': complete_sales_list,
        'credit_sales_list': credit_sales_list,
        'credit_collections_list': credit_collections_list,
        'online_payments_list': online_payments_list,
        'cheques_list': cheques_list,
        'expenses_list': expenses_list,
        'returns_list': returns_list,
        'total_complete_sales': total_complete_sales,
        'total_credit_sales': total_credit_sales,
        'total_online_payments': total_online_payments,
        'total_credit_collections': total_credit_collections,
        'total_cash_collections': total_cash_collections,
        'total_cheque_collections': total_cheque_collections,
        'total_expenses': total_expenses,
        'total_returns': total_returns,
        'total_stock_loss': total_stock_loss,
        'today_net_cash': today_net_cash,
        'locked_until_date': settings.locked_until_date,
        'is_locked': is_locked,
        'returns_applied': returns_applied,
        'returns_cash_refunded': returns_cash_refunded,
    }
    return render(request, 'core/daily_sales_summary.html', context)


@login_required
@permission_required('view_reports')
def item_sales_report(request):
    from django.db.models import Sum
    from collections import defaultdict
    
    # Get Filters
    product_id = request.GET.get('product', '')
    vehicle_id = request.GET.get('vehicle', '')
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    
    # Base Query
    items = SalesItem.objects.select_related('bill', 'product', 'bill__vehicle').filter(is_return=False).order_by('-bill__date', '-bill__created_at')
    
    # Apply Filters
    if product_id and product_id.isdigit():
        items = items.filter(product_id=int(product_id))
    if vehicle_id and vehicle_id.isdigit():
        items = items.filter(bill__vehicle_id=int(vehicle_id))
    if start_date:
        items = items.filter(bill__date__gte=start_date)
    if end_date:
        items = items.filter(bill__date__lte=end_date)
        
    # Calculate Totals
    total_qty_sold = items.filter(is_foc=False).aggregate(t=Sum('quantity'))['t'] or 0
    total_revenue = items.filter(is_foc=False).aggregate(t=Sum('total'))['t'] or 0
    total_foc_qty = items.filter(is_foc=True).aggregate(t=Sum('quantity'))['t'] or 0
    
    # ✅ GROUPING LOGIC: Group items by Bill
    grouped_items = defaultdict(list)
    for item in items:
        grouped_items[item.bill].append(item)
        
    # Convert to a list of dictionaries for easier template looping
    bill_groups = []
    for bill, bill_items in grouped_items.items():
        # Separate FOC and Regular for this bill
        regular_items = [i for i in bill_items if not i.is_foc]
        foc_items = [i for i in bill_items if i.is_foc]
        
        bill_groups.append({
            'bill': bill,
            'regular_items': regular_items,
            'foc_items': foc_items,
            'bill_total': sum(i.total for i in regular_items),
        })
    
    context = {
        'bill_groups': bill_groups,
        'products': Product.objects.filter(is_active=True).order_by('name'),
        'vehicles': Vehicle.objects.filter(is_active=True),
        'selected_product': product_id,
        'selected_vehicle': vehicle_id,
        'start_date': start_date,
        'end_date': end_date,
        'total_qty_sold': total_qty_sold,
        'total_revenue': total_revenue,
        'total_foc_qty': total_foc_qty,
    }
    
    return render(request, 'core/item_sales_report.html', context)


@login_required
@admin_only
def stock_adjustment(request):
    
    if request.method == 'POST':
        bill_date_str = request.POST.get('adjustment_date')
        if bill_date_str:
            try:
                bill_date_obj = datetime.strptime(bill_date_str, '%Y-%m-%d').date()
                if is_date_locked(bill_date_obj):
                    messages.error(request, f'❌ Cannot save! Data entry is locked for {bill_date_obj}.')
                    return redirect('/stock-adjustment/')
            except ValueError:
                pass
        
        try:
            with transaction.atomic():
                location_type = request.POST.get('location_type')
                vehicle_id = request.POST.get('vehicle')
                adj_date_str = request.POST.get('adjustment_date')
                
                # Parse date
                try:
                    adj_date = datetime.strptime(adj_date_str, '%Y-%m-%d').date()
                except:
                    adj_date = date.today()
                
                vehicle = None
                if location_type == 'Vehicle' and vehicle_id and vehicle_id.isdigit():
                    vehicle = Vehicle.objects.get(id=int(vehicle_id))

                # Process adjustments
                i = 1
                adjustments_made = 0
                
                while f'product_id_{i}' in request.POST:
                    product_id = request.POST.get(f'product_id_{i}')
                    physical_qty_str = request.POST.get(f'physical_qty_{i}', '')
                    reason = request.POST.get(f'reason_{i}', '')
                    
                    if product_id and physical_qty_str and reason:
                        product = Product.objects.get(id=product_id)
                        physical_qty = Decimal(physical_qty_str)
                        
                        # Get current system qty
                        system_qty = Decimal('0')
                        if location_type == 'Vehicle' and vehicle:
                            stock, _ = VehicleStock.objects.get_or_create(vehicle=vehicle, product=product)
                            system_qty = stock.quantity
                            stock.quantity = physical_qty
                            stock.save()
                        else:
                            stock, _ = WarehouseStock.objects.get_or_create(product=product)
                            system_qty = stock.quantity
                            stock.quantity = physical_qty
                            stock.save()
                            
                        difference = physical_qty - system_qty
                        
                        # Only log if there is an actual difference
                        if difference != 0:
                            cost_val = difference * (product.cost_price or Decimal('0'))
                            StockAdjustment.objects.create(
                                date=adj_date,
                                location_type=location_type,
                                vehicle=vehicle,
                                product=product,
                                system_qty=system_qty,
                                physical_qty=physical_qty,
                                difference=difference,
                                cost_value=cost_val,
                                reason=reason,
                                adjusted_by=request.user
                            )
                            adjustments_made += 1
                    i += 1
                
                if adjustments_made > 0:
                    messages.success(request, '✅ Stock adjustments saved successfully!')
                else:
                    messages.warning(request, '⚠️ No adjustments were made (quantities matched system stock).')
                    
                return redirect('/stock-adjustment/')
                
        except Exception as e:
            messages.error(request, f'❌ Error saving adjustments: {str(e)}')
            return redirect('/stock-adjustment/')

    # GET Request
    context = {
        'vehicles': Vehicle.objects.filter(is_active=True),
        'products': Product.objects.filter(is_active=True).order_by('name'),
        'today': date.today(),
    }
    return render(request, 'core/stock_adjustment.html', context)


@login_required
def api_get_stock(request):
    """API to get current stock for a product based on location"""
    
    loc_type = request.GET.get('loc_type')
    vehicle_id = request.GET.get('vehicle')
    product_id = request.GET.get('product')
    
    if not product_id:
        return JsonResponse({'qty': 0})
        
    qty = 0
    if loc_type == 'Vehicle' and vehicle_id:
        vs = VehicleStock.objects.filter(vehicle_id=vehicle_id, product_id=product_id).first()
        qty = float(vs.quantity) if vs else 0
    elif loc_type == 'Warehouse':
        ws = WarehouseStock.objects.filter(product_id=product_id).first()
        qty = float(ws.quantity) if ws else 0
        
    return JsonResponse({'qty': qty})


@login_required
@admin_only
def stock_adjustment_report(request):
    from django.db.models import Sum
    
    # Get Filters
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    loc_type = request.GET.get('location_type', '')
    vehicle_id = request.GET.get('vehicle', '')
    product_id = request.GET.get('product', '')
    
    # Base Query
    adjustments = StockAdjustment.objects.select_related('product', 'vehicle', 'adjusted_by').order_by('-date', '-created_at')
    
    # Apply Filters
    if start_date:
        adjustments = adjustments.filter(date__gte=start_date)
    if end_date:
        adjustments = adjustments.filter(date__lte=end_date)
    if loc_type:
        adjustments = adjustments.filter(location_type=loc_type)
    if vehicle_id and vehicle_id.isdigit():
        adjustments = adjustments.filter(vehicle_id=int(vehicle_id))
    if product_id and product_id.isdigit():
        adjustments = adjustments.filter(product_id=int(product_id))
        
    # Calculate Totals
    total_diff = adjustments.aggregate(t=Sum('difference'))['t'] or 0
    total_value = adjustments.aggregate(t=Sum('cost_value'))['t'] or 0
    
    context = {
        'adjustments': adjustments,
        'vehicles': Vehicle.objects.filter(is_active=True),
        'products': Product.objects.filter(is_active=True).order_by('name'),
        'start_date': start_date,
        'end_date': end_date,
        'selected_loc_type': loc_type,
        'selected_vehicle': vehicle_id,
        'selected_product': product_id,
        'total_diff': total_diff,
        'total_value': total_value,
    }
    
    return render(request, 'core/stock_adjustment_report.html', context)

# Helper function to use in other views
def is_date_locked(target_date):
    if not target_date:
        return False
    settings = SystemSettings.get_settings()
    if settings.locked_until_date and target_date <= settings.locked_until_date:
        return True
    return False

@login_required
@admin_only
def lock_day_data(request):
    if request.method == 'POST':
        target_date_str = request.POST.get('date')
        vehicle_id = request.POST.get('vehicle')
        
        # 🛡️ Safety: Only lock if "All Vehicles" is selected
        if vehicle_id:
            messages.error(request, '❌ You can only lock data when "All Vehicles" is selected.')
            return redirect(f'/reports/daily-sales-summary/?date={target_date_str}')
            
        try:
            target_date = datetime.strptime(target_date_str, '%Y-%m-%d').date()
            settings = SystemSettings.get_settings()
            settings.locked_until_date = target_date
            settings.save()
            messages.success(request, f'🔒 System successfully locked for all entries up to {target_date}.')
        except Exception as e:
            messages.error(request, f'❌ Error locking system: {str(e)}')
            
    return redirect(f'/reports/daily-sales-summary/?date={target_date_str}')


@login_required
def service_list(request):
    """Add and view services (income)"""
    
    if request.method == 'POST':
        date_str = request.POST.get('date')
        description = request.POST.get('description', '').strip()
        price_str = request.POST.get('price', '').strip()

        if not description or not price_str:
            messages.error(request, '❌ Please fill in both the description and price.')
            return redirect('/services/')

        try:
            price = Decimal(price_str)
            date_obj = date.today()
            if date_str:
                try:
                    date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
                except ValueError:
                    pass

            Service.objects.create(
                date=date_obj,
                description=description,
                price=price,
                created_by=request.user
            )
            messages.success(request, f'✅ Service "{description}" added successfully!')
            return redirect('/services/')
            
        except Exception as e:
            messages.error(request, f'❌ Error saving service: {str(e)}')
            return redirect('/services/')

    # GET Request
    services = Service.objects.all().order_by('-date', '-created_at')
    total_income = services.aggregate(total=Sum('price'))['total'] or Decimal('0')

    context = {
        'services': services,
        'total_income': total_income,
        'today': date.today()
    }
    return render(request, 'core/service_list.html', context)


@login_required
def api_sales_search(request):
    
    q = (request.GET.get('q') or '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    
    # Search by invoice or customer name/code
    bills = SalesBill.objects.filter(
        Q(invoice_no__icontains=q) |
        Q(shop_name__icontains=q) |
        Q(shop_code__icontains=q)
    ).order_by('-date')[:20]  # Limit to 20 results
    
    results = []
    for bill in bills:
        results.append({
            'id': bill.id,
            'invoice_no': bill.invoice_no,
            'customer': bill.shop_name or bill.shop_code or 'N/A',
            'amount': float(bill.net_total),
            'date': bill.date.strftime('%Y-%m-%d'),
        })
    
    return JsonResponse({'results': results})


@login_required
@permission_required('view_reports')
def profit_loss_report(request):

    today = date.today()
    
    # ===== 1. HANDLE DATE PRESETS =====
    preset = request.GET.get('preset', '')
    
    if preset == 'this_month':
        start_date = today.replace(day=1)
        end_date = today
    elif preset == 'last_month':
        first_day_this_month = today.replace(day=1)
        last_day_last_month = first_day_this_month - timedelta(days=1)
        start_date = last_day_last_month.replace(day=1)
        end_date = last_day_last_month
    elif preset == 'this_year':
        start_date = today.replace(month=1, day=1)
        end_date = today
    else:
        # Default to this month if no preset
        start_date = today.replace(day=1)
        end_date = today
        preset = 'this_month'

    # Handle custom date selection
    start_date_str = request.GET.get('start_date')
    end_date_str = request.GET.get('end_date')
    
    if start_date_str and end_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            preset = 'custom'
        except ValueError:
            pass

    # ===== 2. CORE CALCULATION FUNCTION =====
    def calculate_pnl(s_date, e_date):
        # --- REVENUE ---
        # Sales (Include BOTH Cash/Completed AND Credit/Pending bills)
        sales_bills = SalesBill.objects.filter(
            date__gte=s_date, 
            date__lte=e_date
        ).exclude(status='DRAFT') 
        
        gross_sales = sales_bills.aggregate(total=Sum('net_total'))['total'] or Decimal('0')
        
        # Service Income
        service_income = Service.objects.filter(date__gte=s_date, date__lte=e_date).aggregate(total=Sum('price'))['total'] or Decimal('0')
        
        # Returns (Money lost to returns)
        returns = SalesReturn.objects.filter(date__gte=s_date, date__lte=e_date)
        return_value = returns.aggregate(total=Sum('return_value'))['total'] or Decimal('0')
        
        # Net Revenue
        net_revenue = (gross_sales + service_income) - return_value

        # --- COGS (Cost of Goods Sold) ---
        # Calculate cost of items sold (excluding FOC)
        sold_items = SalesItem.objects.filter(bill__in=sales_bills, is_foc=False, quantity__gt=0)
        cogs = Decimal('0')
        for item in sold_items:
            if item.product.cost_price:
                cogs += (item.quantity * item.product.cost_price)
                
        # Subtract COGS of returned items (since they are back in stock)
        returned_items = SalesReturnItem.objects.filter(return_doc__in=returns)
        for item in returned_items:
            if item.product.cost_price:
                cogs -= (item.quantity * item.product.cost_price)

        gross_profit = net_revenue - cogs

        # --- EXPENSES ---
        expenses = Expense.objects.filter(date__gte=s_date, date__lte=e_date).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        
        # Stock Loss (From Adjustments)
        stock_loss = StockAdjustment.objects.filter(date__gte=s_date, date__lte=e_date, difference__lt=0)
        stock_loss_value = abs(stock_loss.aggregate(total=Sum('cost_value'))['total'] or Decimal('0'))
        
        total_expenses = expenses + stock_loss_value
        
        # --- NET PROFIT ---
        net_profit = gross_profit - total_expenses

        return {
            'gross_sales': gross_sales,
            'service_income': service_income,
            'return_value': return_value,
            'net_revenue': net_revenue,
            'cogs': cogs,
            'gross_profit': gross_profit,
            'expenses': expenses,
            'stock_loss': stock_loss_value,
            'total_expenses': total_expenses,
            'net_profit': net_profit,
        }

    # ===== 3. CALCULATE CURRENT PERIOD =====
    current_pnl = calculate_pnl(start_date, end_date)

    # ===== 4. COMPARISON MODE LOGIC =====
    comparison_mode = request.GET.get('compare') == 'on'
    previous_pnl = None
    prev_start_date = None
    prev_end_date = None

    if comparison_mode:
        # Calculate previous period (e.g., Last Month)
        if preset == 'this_month':
            prev_start_date = (start_date - timedelta(days=1)).replace(day=1)
            prev_end_date = start_date - timedelta(days=1)
        elif preset == 'last_month':
            prev_end_date = (start_date - timedelta(days=1))
            prev_start_date = prev_end_date.replace(day=1)
        elif preset == 'this_year':
            prev_start_date = start_date.replace(year=start_date.year - 1)
            prev_end_date = end_date.replace(year=end_date.year - 1)
        else:
            # For custom dates, just calculate the exact same number of days prior
            delta = (end_date - start_date).days + 1
            prev_start_date = start_date - timedelta(days=delta)
            prev_end_date = start_date - timedelta(days=1)

        previous_pnl = calculate_pnl(prev_start_date, prev_end_date)

    # Excel Export
    if request.GET.get('export') == 'xlsx':
        wb = Workbook()
        ws = wb.active
        ws.title = "P&L Report"
        
        ws.append(['PROFIT & LOSS STATEMENT'])
        ws.append([f'Period: {start_date} to {end_date}'])
        if comparison_mode:
            ws.append([f'Compared to: {prev_start_date} to {prev_end_date}'])
        ws.append([])
        
        headers = ['Description', 'Current Period']
        if comparison_mode:
            headers.append('Previous Period')
            headers.append('Difference')
            
        ws.append(headers)
        for col in range(1, len(headers) + 1):
            ws.cell(row=4, column=col).font = Font(bold=True)

        def add_row(label, curr_val, prev_val=None):
            row = [label, float(curr_val)]
            if comparison_mode:
                row.append(float(prev_val))
                row.append(float(curr_val - prev_val))
            ws.append(row)

        add_row('REVENUE', current_pnl['net_revenue'], previous_pnl['net_revenue'] if comparison_mode else None)
        add_row('  Sales', current_pnl['gross_sales'], previous_pnl['gross_sales'] if comparison_mode else None)
        add_row('  Services', current_pnl['service_income'], previous_pnl['service_income'] if comparison_mode else None)
        add_row('  Less: Returns', -current_pnl['return_value'], -previous_pnl['return_value'] if comparison_mode else None)
        
        add_row('COST OF GOODS SOLD', current_pnl['cogs'], previous_pnl['cogs'] if comparison_mode else None)
        add_row('GROSS PROFIT', current_pnl['gross_profit'], previous_pnl['gross_profit'] if comparison_mode else None)
        
        add_row('EXPENSES', current_pnl['total_expenses'], previous_pnl['total_expenses'] if comparison_mode else None)
        add_row('  Operating Expenses', current_pnl['expenses'], previous_pnl['expenses'] if comparison_mode else None)
        add_row('  Stock Loss', current_pnl['stock_loss'], previous_pnl['stock_loss'] if comparison_mode else None)
        
        add_row('NET PROFIT', current_pnl['net_profit'], previous_pnl['net_profit'] if comparison_mode else None)

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="PL_Report_{start_date}_to_{end_date}.xlsx"'
        wb.save(response)
        return response

    is_profit = current_pnl['net_profit'] >= 0
    
    context = {
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
        'preset': preset,
        'comparison_mode': comparison_mode,
        'current': current_pnl,
        'previous': previous_pnl,
        'prev_start_date': prev_start_date,
        'prev_end_date': prev_end_date,
        'today': today,
    }
    return render(request, 'core/profit_loss_report.html', context)


