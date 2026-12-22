import hashlib
import hmac
from datetime import timedelta
from functools import wraps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Count, F
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST
from .models import Customer, Equipment, Ticket, Line, History, Audit, LoginAttempt, PrivacyRequest
from .forms import CustomerForm, EquipmentForm, TicketForm, LineForm, TransitionForm, PrivacyRequestForm
from .services import role, audit, visible_tickets, transition, privacy_action, TRANSITIONS

def context(request):
    return {'can_dispatch':role(request.user,'dispatcher'),'can_privacy':role(request.user,'privacy'),'demo':not settings.PRODUCTION}

def allow(*roles):
    def decorator(fn):
        @login_required
        @wraps(fn)
        def wrapped(request,*args,**kwargs):
            if not role(request.user,*roles): raise PermissionDenied
            return fn(request,*args,**kwargs)
        return wrapped
    return decorator

def sign_in(request):
    if request.user.is_authenticated: return redirect('dashboard')
    form=AuthenticationForm(request,data=request.POST or None)
    if request.method=='POST':
        # Rate limiting by both account and peer, without storing their raw values.
        values=['user:'+request.POST.get('username','').strip().casefold(),'ip:'+request.META.get('REMOTE_ADDR','')]
        keys=[hmac.new(settings.SECRET_KEY.encode(),v.encode(),hashlib.sha256).hexdigest() for v in values]
        locked=LoginAttempt.objects.filter(key__in=keys,failures__gte=5,updated__gt=timezone.now()-timedelta(minutes=15)).exists()
        if locked:
            form.add_error(None,'Вход временно ограничен. Повторите через 15 минут.')
        elif form.is_valid():
            login(request,form.get_user())
            LoginAttempt.objects.filter(key__in=keys).delete()
            audit(request.user,'auth.login','session')
            return redirect('dashboard')
        else:
            for key in keys:
                attempt,_=LoginAttempt.objects.get_or_create(key=key)
                if attempt.updated < timezone.now()-timedelta(minutes=15):
                    attempt.failures=0
                    attempt.save(update_fields=['failures'])
                LoginAttempt.objects.filter(pk=attempt.pk).update(failures=F('failures')+1,updated=timezone.now())
            audit(request.user,'auth.failed','session')
    return render(request,'login.html',{'form':form})

@login_required
@require_POST
def sign_out(request):
    audit(request.user,'auth.logout','session')
    logout(request)
    return redirect('login')

@login_required
def password(request):
    form=PasswordChangeForm(request.user,request.POST or None)
    if request.method=='POST' and form.is_valid():
        user=form.save()
        update_session_auth_hash(request,user)
        audit(user,'auth.password','self')
        messages.success(request,'Пароль изменён.')
        return redirect('dashboard')
    return render(request,'form.html',{'form':form,'title':'Смена пароля'})

@login_required
def dashboard(request):
    qs=visible_tickets(request.user)
    active=qs.exclude(status__in=['done','cancelled'])
    return render(request,'dashboard.html',{'tickets':active.order_by('due')[:8],'active':active.count(),'urgent':active.filter(priority='urgent').count(),'overdue':active.filter(due__lt=timezone.localdate()).count(),'done':qs.filter(status='done').count(),'today':timezone.localdate()})

@login_required
def tickets(request):
    qs=visible_tickets(request.user)
    q=request.GET.get('q','').strip()[:100]
    status=request.GET.get('status','')
    if q: qs=qs.filter(Q(title__icontains=q)|Q(equipment__model__icontains=q)|Q(equipment__serial__icontains=q))
    if status in dict(Ticket.STATUS): qs=qs.filter(status=status)
    return render(request,'tickets.html',{'tickets':qs.order_by('-created')[:200],'q':q,'selected_status':status,'statuses':Ticket.STATUS})

@allow('dispatcher')
def ticket_create(request):
    form=TicketForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            obj=form.save()
            History.objects.create(ticket=obj,actor=request.user,event='Заявка зарегистрирована')
            audit(request.user,'ticket.create',obj.pk)
        return redirect('ticket',pk=obj.pk)
    return render(request,'form.html',{'form':form,'title':'Новая заявка','hint':'Опишите техническую неисправность. Не включайте контакты, паспортные или медицинские сведения в свободный текст.'})

@login_required
def ticket(request,pk):
    obj=get_object_or_404(visible_tickets(request.user),pk=pk)
    form=TransitionForm()
    form.fields['status'].choices=[(x,dict(Ticket.STATUS)[x]) for x in TRANSITIONS[obj.status] if role(request.user,'dispatcher') or x not in ['repair','cancelled']]
    audit(request.user,'ticket.read',pk)
    return render(request,'ticket.html',{'ticket':obj,'transition_form':form,'line_form':LineForm(),'editable':role(request.user,'dispatcher') and obj.status in ['new','diagnosis','approval'] and obj.equipment.customer.usable})

@login_required
@require_POST
def ticket_transition(request,pk):
    get_object_or_404(visible_tickets(request.user),pk=pk)
    form=TransitionForm(request.POST)
    if form.is_valid():
        try:
            transition(request.user,pk,form.cleaned_data)
            messages.success(request,'Статус обновлён.')
        except ValidationError as exc: messages.error(request,' '.join(exc.messages))
    else: messages.error(request,'Проверьте статус и длину введённых данных.')
    return redirect('ticket',pk=pk)

@allow('dispatcher')
def ticket_edit(request,pk):
    obj=get_object_or_404(Ticket,pk=pk)
    if obj.status not in ['new','diagnosis','approval'] or not obj.equipment.customer.usable: raise PermissionDenied
    form=TicketForm(request.POST or None,instance=obj)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            locked=Ticket.objects.select_for_update().get(pk=pk)
            if locked.status not in ['new','diagnosis','approval']: raise PermissionDenied
            for field in form.Meta.fields:
                setattr(locked,field,form.cleaned_data[field])
            locked.save(update_fields=form.Meta.fields+['updated'])
            audit(request.user,'ticket.edit',pk)
        return redirect('ticket',pk=pk)
    return render(request,'form.html',{'form':form,'title':f'Изменить заявку №{pk}'})

@allow('dispatcher')
@require_POST
def line_add(request,pk):
    form=LineForm(request.POST)
    with transaction.atomic():
        obj=get_object_or_404(Ticket.objects.select_for_update(),pk=pk)
        if obj.status not in ['new','diagnosis','approval'] or not obj.equipment.customer.usable: raise PermissionDenied
        if form.is_valid():
            line=form.save(commit=False)
            line.ticket=obj
            line.save()
            audit(request.user,'line.create',obj.pk)
        else: messages.error(request,'Проверьте позицию: количество должно быть положительным, цена — неотрицательной.')
    return redirect('ticket',pk=pk)

@allow('dispatcher')
@require_POST
def line_delete(request,pk,line_id):
    with transaction.atomic():
        obj=get_object_or_404(Ticket.objects.select_for_update(),pk=pk)
        if obj.status not in ['new','diagnosis','approval'] or not obj.equipment.customer.usable: raise PermissionDenied
        get_object_or_404(Line,pk=line_id,ticket=obj).delete()
        audit(request.user,'line.delete',obj.pk)
    return redirect('ticket',pk=pk)

@allow('dispatcher')
def print_order(request,pk):
    obj=get_object_or_404(Ticket,pk=pk)
    if not obj.equipment.customer.usable: raise PermissionDenied
    audit(request.user,'ticket.print',pk)
    return render(request,'print.html',{'ticket':obj})

@allow('dispatcher','privacy')
def customers(request):
    audit(request.user,'customer.list','registry')
    return render(request,'customers.html',{'customers':Customer.objects.order_by('name')[:200]})

@allow('dispatcher','privacy')
def customer_edit(request,pk=None):
    obj=get_object_or_404(Customer,pk=pk) if pk else None
    if obj and (obj.blocked or obj.erased_at): raise PermissionDenied
    form=CustomerForm(request.POST or None,instance=obj)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            obj=form.save()
            audit(request.user,'customer.edit' if pk else 'customer.create',obj.pk)
        return redirect('customers')
    if pk: audit(request.user,'customer.read',pk)
    return render(request,'form.html',{'form':form,'title':'Карточка клиента','hint':'Собирайте только необходимые контакты. Основание «договор» применимо к субъекту — стороне / выгодоприобретателю договора; для представителя организации основание оценивается отдельно. Срок хранения определяет ответственный по цели и обязательным требованиям.'})

@allow('dispatcher')
def equipment(request):
    audit(request.user,'equipment.list','registry')
    return render(request,'equipment.html',{'equipment':Equipment.objects.select_related('customer').order_by('model')[:200]})

@allow('dispatcher')
def equipment_create(request):
    form=EquipmentForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            obj=form.save()
            audit(request.user,'equipment.create',obj.pk)
        return redirect('equipment')
    return render(request,'form.html',{'form':form,'title':'Добавить технику'})

@allow('dispatcher')
def reports(request):
    qs=visible_tickets(request.user)
    return render(request,'reports.html',{'statuses':[{'name':name,'count':qs.filter(status=code).count()} for code,name in Ticket.STATUS],'total':sum((t.total for t in qs.filter(status='done')),0),'mechanics':qs.exclude(status__in=['done','cancelled']).values('mechanic__username').annotate(count=Count('id'))})

@allow('privacy')
def privacy(request):
    audit(request.user,'privacy.read','registry')
    return render(request,'privacy.html',{'customers':Customer.objects.filter(erased_at__isnull=True).order_by('retention_until')[:100],'requests':PrivacyRequest.objects.select_related('customer').order_by('closed','due')[:100],'today':timezone.localdate()})

@allow('privacy')
def privacy_request(request):
    form=PrivacyRequestForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            obj=form.save()
            audit(request.user,'privacy.request',obj.pk)
        return redirect('privacy')
    return render(request,'form.html',{'form':form,'title':'Зарегистрировать обращение','hint':'Проверьте личность заявителя вне системы, без загрузки копий паспорта. Срок зависит от вида обращения и законного основания.'})

@allow('privacy')
@require_POST
def privacy_close(request,pk):
    obj=get_object_or_404(PrivacyRequest,pk=pk)
    decision=request.POST.get('decision','').strip()
    if not decision or len(decision)>200:
        messages.error(request,'Укажите реквизиты ответа (до 200 символов).')
    else:
        with transaction.atomic():
            obj.closed=True
            obj.decision=decision
            obj.save()
            audit(request.user,'privacy.close',obj.pk)
    return redirect('privacy')

@allow('privacy')
@require_POST
def customer_privacy(request,pk):
    reference=request.POST.get('reference','').strip()
    action=request.POST.get('action','')
    try:
        with transaction.atomic():
            privacy_action(request.user,pk,action,reference)
            PrivacyRequest.objects.create(customer_id=pk,kind='withdraw' if action=='withdraw' else 'erase' if action=='erase' else 'rectify',reference='Внутреннее решение',received=timezone.localdate(),due=timezone.localdate(),closed=True,decision=reference[:200])
        messages.success(request,'Операция выполнена и зарегистрирована. Проверьте связанные документы и резервные копии по регламенту.')
    except ValidationError as exc: messages.error(request,' '.join(exc.messages))
    return redirect('privacy')

@allow('privacy')
def audit_log(request):
    return render(request,'audit.html',{'events':Audit.objects.select_related('actor')[:200]})

def policy(request): return render(request,'policy.html')
