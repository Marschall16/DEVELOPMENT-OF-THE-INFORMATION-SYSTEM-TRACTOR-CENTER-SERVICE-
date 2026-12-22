from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import Ticket, History, Audit, Customer

def role(user, *names):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name__in=names).exists())

def audit(user,action,target):
    Audit.objects.create(actor=user if user.is_authenticated else None,action=action,target=str(target))

def visible_tickets(user):
    qs=Ticket.objects.select_related('equipment__customer','mechanic').prefetch_related('lines')
    if role(user,'dispatcher'): return qs
    if role(user,'mechanic'):
        return qs.filter(mechanic=user,equipment__customer__blocked=False,equipment__customer__erased_at__isnull=True,equipment__customer__retention_until__gte=timezone.localdate()).exclude(equipment__customer__basis='consent',equipment__customer__withdrawn_at__isnull=False)
    return qs.none()

TRANSITIONS={'new':['diagnosis','cancelled'],'diagnosis':['approval','cancelled'],'approval':['repair','cancelled'],'repair':['done','cancelled'],'done':[],'cancelled':[]}

@transaction.atomic
def transition(user,pk,data):
    # Lock the ticket before validating the current state (PostgreSQL in production).
    ticket=Ticket.objects.select_for_update().get(pk=pk)
    if not visible_tickets(user).filter(pk=pk).exists(): raise ValidationError('Нет доступа к заявке.')
    target=data['status']
    if target not in TRANSITIONS[ticket.status]: raise ValidationError('Недопустимый переход состояния.')
    if not ticket.equipment.customer.usable: raise ValidationError('Обработка данных клиента приостановлена.')
    if not role(user,'dispatcher') and target in ['repair','cancelled']:
        raise ValidationError('Согласование работ и отмена доступны диспетчеру.')
    if target in ['diagnosis','repair'] and not ticket.mechanic_id:
        raise ValidationError('Сначала назначьте механика.')
    if target=='repair':
        if not data.get('approval_ref'): raise ValidationError('Укажите реквизиты подтверждения клиентом состава и стоимости работ.')
        if not ticket.lines.exists(): raise ValidationError('Добавьте работы или запчасти в заказ-наряд.')
        ticket.approved=True
        ticket.approval_ref=data['approval_ref']
    if target=='done':
        if not data.get('resolution'): raise ValidationError('Заполните результат ремонта.')
        ticket.resolution=data['resolution']
    ticket.status=target
    ticket.save()
    History.objects.create(ticket=ticket,actor=user,event=f'Статус: {ticket.get_status_display()}')
    audit(user,'ticket.status',ticket.pk)
    return ticket

@transaction.atomic
def privacy_action(user,pk,action,reference):
    customer=Customer.objects.select_for_update().get(pk=pk)
    if not role(user,'privacy'): raise ValidationError('Требуется роль ответственного за ПДн.')
    if not reference.strip(): raise ValidationError('Укажите реквизиты решения ответственного.')
    if customer.erased_at: raise ValidationError('Контактные данные уже удалены.')
    if action=='withdraw':
        if customer.basis!='consent': raise ValidationError('Основание этой записи — не согласие. Рассмотрите обращение отдельно.')
        customer.withdrawn_at=timezone.now()
        customer.blocked=True
    elif action=='block': customer.blocked=True
    elif action=='erase':
        if Ticket.objects.filter(equipment__customer=customer).exclude(status__in=['done','cancelled']).exists():
            raise ValidationError('Есть незавершённые заявки. Сначала урегулируйте обязательства и основания хранения.')
        customer.name=f'Удалённая запись #{customer.pk}'
        customer.contact=customer.phone=customer.email=customer.evidence=''
        customer.consent_date=None
        customer.blocked=True
        customer.erased_at=timezone.now()
    else: raise ValidationError('Неизвестная операция.')
    customer.save()
    # The registration reference is stored separately in PrivacyRequest; no raw PII in audit.
    audit(user,'privacy.'+action,customer.pk)
