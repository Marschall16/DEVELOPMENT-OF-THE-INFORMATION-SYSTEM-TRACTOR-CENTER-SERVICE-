from django import forms
from django.contrib.auth.models import User
from django.utils import timezone
from .models import Customer, Equipment, Ticket, Line, PrivacyRequest

class DateInput(forms.DateInput):
    input_type = 'date'
    def __init__(self, **kwargs): super().__init__(format='%Y-%m-%d', **kwargs)

class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ['name','contact','phone','email','purpose','basis','evidence','consent_date','retention_until']
        widgets = {'consent_date':DateInput(), 'retention_until':DateInput()}
    def clean(self):
        data = super().clean()
        if data.get('basis') == 'consent' and not data.get('consent_date'):
            self.add_error('consent_date','Укажите дату отдельного согласия. Отметка сотрудника не заменяет документ субъекта.')
        if data.get('consent_date') and data['consent_date'] > timezone.localdate():
            self.add_error('consent_date','Дата получения не может быть в будущем.')
        if data.get('retention_until') and data['retention_until'] < timezone.localdate():
            self.add_error('retention_until','Срок уже истёк. Установите обоснованную дату пересмотра.')
        return data

def usable_customers():
    return Customer.objects.filter(blocked=False,erased_at__isnull=True,retention_until__gte=timezone.localdate()).exclude(basis='consent',withdrawn_at__isnull=False)

class EquipmentForm(forms.ModelForm):
    class Meta:
        model = Equipment
        fields = ['customer','model','serial','hours']
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['customer'].queryset = usable_customers()

class TicketForm(forms.ModelForm):
    class Meta:
        model = Ticket
        fields = ['equipment','title','description','priority','mechanic','due','onsite']
        widgets = {'due':DateInput(), 'description':forms.Textarea(attrs={'rows':4})}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['equipment'].queryset = Equipment.objects.filter(customer__in=usable_customers())
        self.fields['mechanic'].queryset = User.objects.filter(is_active=True,groups__name='mechanic')

class LineForm(forms.ModelForm):
    class Meta:
        model = Line
        fields = ['kind','name','quantity','price']

class TransitionForm(forms.Form):
    status = forms.ChoiceField(label='Следующий статус',choices=Ticket.STATUS)
    approval_ref = forms.CharField(label='Реквизиты согласования клиентом (для начала работ)',max_length=160,required=False)
    resolution = forms.CharField(label='Результат ремонта (для завершения)',max_length=2000,required=False,widget=forms.Textarea(attrs={'rows':3}))

class PrivacyRequestForm(forms.ModelForm):
    class Meta:
        model = PrivacyRequest
        fields = ['customer','kind','reference','received','due']
        widgets = {'received':DateInput(),'due':DateInput()}
    def clean(self):
        data=super().clean()
        if data.get('due') and data.get('received') and data['due'] < data['received']:
            self.add_error('due','Срок ответа не может быть раньше обращения.')
        return data
