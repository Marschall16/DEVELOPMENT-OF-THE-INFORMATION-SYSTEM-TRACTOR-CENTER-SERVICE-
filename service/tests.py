from datetime import timedelta
from django.test import TestCase, Client
from django.contrib.auth.models import User, Group
from django.core.exceptions import ValidationError
from django.utils import timezone
from .models import Customer, Equipment, Ticket, Line, Audit
from .services import transition, privacy_action
from .forms import CustomerForm

class ServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.users={}
        for name,group in [('d','dispatcher'),('m','mechanic'),('other','mechanic'),('p','privacy')]:
            u=User.objects.create_user(name,password='Strong-test-password-123!')
            g,_=Group.objects.get_or_create(name=group)
            u.groups.add(g)
            cls.users[name]=u
        cls.customer=Customer.objects.create(name='Demo',contact='Hidden Person',phone='+79991234567',basis='contract',evidence='TEST-1',retention_until=timezone.localdate()+timedelta(days=30))
        cls.equipment=Equipment.objects.create(customer=cls.customer,model='Test tractor',serial='TEST-1')
        cls.ticket=Ticket.objects.create(equipment=cls.equipment,title='Repair',due=timezone.localdate(),mechanic=cls.users['m'])
    def log(self,name): self.client.force_login(self.users[name])
    def test_anonymous_redirect(self):
        self.assertEqual(self.client.get('/tickets/').status_code,302)
    def test_mechanic_scope_and_pii(self):
        self.log('m')
        response=self.client.get(f'/tickets/{self.ticket.pk}/')
        self.assertEqual(response.status_code,200)
        self.assertNotContains(response,'Hidden Person')
        self.assertNotContains(response,'+79991234567')
        self.assertEqual(self.client.get('/customers/').status_code,403)
        self.assertEqual(self.client.get('/privacy/').status_code,403)
        self.assertEqual(self.client.get(f'/tickets/{self.ticket.pk}/print/').status_code,403)
        self.log('other')
        self.assertEqual(self.client.get(f'/tickets/{self.ticket.pk}/').status_code,404)
        self.assertEqual(self.client.post(f'/tickets/{self.ticket.pk}/status/',{'status':'diagnosis'}).status_code,404)
    def test_mechanic_cannot_change_cost(self):
        self.log('m')
        self.assertEqual(self.client.post(f'/tickets/{self.ticket.pk}/lines/',{'kind':'work','name':'Fake','quantity':1,'price':1}).status_code,403)
        self.assertEqual(Line.objects.count(),0)
    def test_valid_workflow_and_decimal_total(self):
        u=self.users['d'];pk=self.ticket.pk
        transition(u,pk,{'status':'diagnosis'})
        transition(u,pk,{'status':'approval'})
        with self.assertRaises(ValidationError): transition(u,pk,{'status':'repair'})
        Line.objects.create(ticket=self.ticket,kind='work',name='Test',quantity='1.50',price='100.20')
        transition(u,pk,{'status':'repair','approval_ref':'Approved TEST'})
        with self.assertRaises(ValidationError): transition(u,pk,{'status':'done'})
        transition(self.users['m'],pk,{'status':'done','resolution':'Checked'})
        self.ticket.refresh_from_db()
        self.assertEqual(str(self.ticket.total),'150.3000')
        self.assertEqual(self.ticket.status,'done')
    def test_invalid_transition_and_role(self):
        with self.assertRaises(ValidationError): transition(self.users['m'],self.ticket.pk,{'status':'done','resolution':'x'})
        self.ticket.status='approval';self.ticket.save()
        with self.assertRaises(ValidationError): transition(self.users['m'],self.ticket.pk,{'status':'repair','approval_ref':'x'})
    def test_agreed_cost_is_immutable(self):
        self.ticket.status='repair';self.ticket.save()
        self.log('d')
        self.assertEqual(self.client.post(f'/tickets/{self.ticket.pk}/lines/',{'kind':'work','name':'Fake','quantity':1,'price':1}).status_code,403)
    def test_negative_price_rejected(self):
        self.log('d')
        self.client.post(f'/tickets/{self.ticket.pk}/lines/',{'kind':'work','name':'Fake','quantity':1,'price':-1})
        self.assertEqual(Line.objects.count(),0)
    def test_csrf_required(self):
        c=Client(enforce_csrf_checks=True);c.force_login(self.users['d'])
        self.assertEqual(c.post(f'/tickets/{self.ticket.pk}/status/',{'status':'diagnosis'}).status_code,403)
    def test_blocked_customer_stops_processing(self):
        privacy_action(self.users['p'],self.customer.pk,'block','TEST')
        self.log('m')
        self.assertEqual(self.client.get(f'/tickets/{self.ticket.pk}/').status_code,404)
        with self.assertRaises(ValidationError): transition(self.users['d'],self.ticket.pk,{'status':'diagnosis'})
        self.log('d')
        self.assertEqual(self.client.get(f'/tickets/{self.ticket.pk}/print/').status_code,403)
    def test_erasure_guard_and_fields(self):
        with self.assertRaises(ValidationError): privacy_action(self.users['p'],self.customer.pk,'erase','TEST')
        self.ticket.status='cancelled';self.ticket.save()
        privacy_action(self.users['p'],self.customer.pk,'erase','TEST')
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.phone,'')
        self.assertEqual(self.customer.contact,'')
        self.assertTrue(self.customer.erased_at)
    def test_consent_not_automatic(self):
        data={'name':'Test','purpose':'Repair','basis':'consent','evidence':'TEST','retention_until':timezone.localdate()+timedelta(days=30)}
        form=CustomerForm(data)
        self.assertFalse(form.is_valid())
        self.assertIn('consent_date',form.errors)
    def test_login_throttle(self):
        for _ in range(5): self.client.post('/login/',{'username':'d','password':'wrong'})
        response=self.client.post('/login/',{'username':'d','password':'Strong-test-password-123!'})
        self.assertEqual(response.status_code,200)
        self.assertNotIn('_auth_user_id',self.client.session)
    def test_headers_and_xss(self):
        self.ticket.title='<script>alert(1)</script>';self.ticket.save()
        self.log('d')
        response=self.client.get(f'/tickets/{self.ticket.pk}/')
        self.assertContains(response,'&lt;script&gt;')
        self.assertNotContains(response,'<script>alert(1)</script>')
        self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(response['X-Frame-Options'],'DENY')
        self.assertIn("default-src 'self'",response['Content-Security-Policy'])
    def test_pages_and_audit(self):
        self.log('d')
        for path in ['/','/tickets/','/customers/','/equipment/','/reports/','/tickets/new/','/equipment/new/','/customers/new/','/password/','/policy/',f'/tickets/{self.ticket.pk}/print/']:
            self.assertEqual(self.client.get(path).status_code,200,path)
        self.assertTrue(Audit.objects.filter(action='ticket.print').exists())
        self.log('p')
        for path in ['/privacy/','/privacy/new/','/audit/']: self.assertEqual(self.client.get(path).status_code,200,path)
    def test_privacy_role_cannot_service(self):
        self.log('p')
        self.assertEqual(self.client.get('/tickets/new/').status_code,403)
        self.assertEqual(self.client.get(f'/tickets/{self.ticket.pk}/').status_code,404)
