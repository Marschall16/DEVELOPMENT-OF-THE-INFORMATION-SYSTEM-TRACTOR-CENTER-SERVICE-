from decimal import Decimal
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator
from django.utils import timezone

class Customer(models.Model):
    name = models.CharField('Клиент / организация', max_length=160)
    contact = models.CharField('Контактное лицо', max_length=100, blank=True)
    phone = models.CharField('Телефон', max_length=24, blank=True)
    email = models.EmailField('Электронная почта', blank=True)
    purpose = models.CharField('Цель обработки', max_length=250, default='Организация технического обслуживания и ремонта')
    basis = models.CharField('Правовое основание', max_length=20, choices=[('contract','Исполнение договора с субъектом'),('consent','Отдельное согласие'),('law','Обязанность по закону')])
    evidence = models.CharField('Реквизиты основания (без паспортных данных)', max_length=200)
    consent_date = models.DateField('Дата получения отдельного согласия', null=True, blank=True)
    retention_until = models.DateField('Дата пересмотра / окончания хранения')
    blocked = models.BooleanField(default=False)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    erased_at = models.DateTimeField(null=True, blank=True)
    def __str__(self): return self.name
    @property
    def usable(self):
        return not self.blocked and not self.erased_at and self.retention_until >= timezone.localdate() and not (self.basis == 'consent' and self.withdrawn_at)

class Equipment(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, verbose_name='Владелец')
    model = models.CharField('Модель техники', max_length=120)
    serial = models.CharField('Заводской номер', max_length=80, unique=True)
    hours = models.PositiveIntegerField('Наработка, моточасы', default=0)
    def __str__(self): return f'{self.model} · {self.serial}'

class Ticket(models.Model):
    STATUS = [('new','Новая'),('diagnosis','Диагностика'),('approval','Согласование'),('repair','В работе'),('done','Завершена'),('cancelled','Отменена')]
    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, verbose_name='Техника')
    title = models.CharField('Неисправность', max_length=160)
    description = models.TextField('Описание (без персональных данных)', max_length=2000, blank=True)
    priority = models.CharField('Приоритет', max_length=10, choices=[('normal','Обычный'),('high','Высокий'),('urgent','Критический')], default='normal')
    status = models.CharField(max_length=12, choices=STATUS, default='new')
    mechanic = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Механик')
    due = models.DateField('Плановая дата')
    onsite = models.BooleanField('Выездное обслуживание', default=False)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    approved = models.BooleanField(default=False)
    approval_ref = models.CharField(max_length=160, blank=True)
    resolution = models.TextField(max_length=2000, blank=True)
    @property
    def total(self): return sum((x.total for x in self.lines.all()), Decimal('0'))
    @property
    def overdue(self): return self.due < timezone.localdate() and self.status not in ('done','cancelled')

class Line(models.Model):
    ticket = models.ForeignKey(Ticket, related_name='lines', on_delete=models.CASCADE)
    kind = models.CharField('Тип', max_length=10, choices=[('work','Работа'),('part','Запчасть')])
    name = models.CharField('Наименование', max_length=160)
    quantity = models.DecimalField('Количество', max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    price = models.DecimalField('Цена, ₽', max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    @property
    def total(self): return self.quantity * self.price
    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name='positive_quantity'), models.CheckConstraint(condition=models.Q(price__gte=0), name='nonnegative_price')]

class History(models.Model):
    ticket = models.ForeignKey(Ticket, related_name='history', on_delete=models.CASCADE)
    at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    event = models.CharField(max_length=200)
    class Meta: ordering = ['-at']

class Audit(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=80)
    target = models.CharField(max_length=100)
    class Meta: ordering = ['-at']

class LoginAttempt(models.Model):
    key = models.CharField(max_length=64, unique=True)
    failures = models.PositiveIntegerField(default=0)
    updated = models.DateTimeField(default=timezone.now)

class PrivacyRequest(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, verbose_name='Субъект / клиент')
    kind = models.CharField('Запрос', max_length=20, choices=[('access','Доступ к данным'),('rectify','Уточнение'),('withdraw','Отзыв согласия'),('erase','Прекращение / уничтожение')])
    reference = models.CharField('Регистрационный номер обращения', max_length=100)
    received = models.DateField('Получено')
    due = models.DateField('Срок ответа, установленный ответственным')
    closed = models.BooleanField(default=False)
    decision = models.CharField('Реквизиты решения / ответа', max_length=200, blank=True)
